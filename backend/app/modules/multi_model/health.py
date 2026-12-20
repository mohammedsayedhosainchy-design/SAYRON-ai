"""Provider connectivity & health checks using pure Python stdlib urllib."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from app.core.security import validate_base_url
from app.modules.core_brain.providers.base import redact_secret
from app.modules.core_brain.providers.gemini_provider import DEFAULT_GEMINI_ENDPOINT

DEFAULT_BASE_URLS: dict[str, str] = {
    "ollama": "http://127.0.0.1:11434",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
}



@dataclass(frozen=True)
class ProviderHealthResult:
    provider_id: str
    ok: bool
    status: str  # "connected" | "not_configured" | "auth_error" | "rate_limited" | "timeout" | "unreachable" | "error" | "blocked_paid" | "blocked_privacy"
    message: str
    checked_at: str
    discovered_models: list[str]
    model_found: bool | None  # None if provider didn't return a list

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "ok": self.ok,
            "status": self.status,
            "message": self.message,
            "checked_at": self.checked_at,
            "discovered_models": self.discovered_models,
            "model_found": self.model_found,
        }


def _http_get_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout_seconds: float,
    secret_to_redact: str | None = None,
) -> tuple[int | None, Any, str, str]:
    """Perform a GET request returning (http_status, parsed_json, error_kind, safe_message)."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=max(2.0, min(timeout_seconds, 30.0))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw), "", ""
            except json.JSONDecodeError:
                return resp.status, None, "error", "Endpoint responded with non-JSON data."
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        detail = raw
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict) and err.get("message"):
                    detail = str(err["message"])
                elif err:
                    detail = str(err)
        except Exception:
            pass
        safe_detail = redact_secret(detail[:220] or str(exc.reason), secret_to_redact)
        lowered = safe_detail.lower()
        if exc.code in {401, 403} or "api_key_invalid" in lowered or "api key not valid" in lowered:
            return exc.code, None, "auth_error", safe_detail
        if exc.code == 429:
            return exc.code, None, "rate_limited", safe_detail
        return exc.code, None, "error", safe_detail
    except (socket.timeout, TimeoutError) as exc:
        return None, None, "timeout", redact_secret(str(exc) or "Connection timed out.", secret_to_redact)
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return None, None, "timeout", "Connection timed out."
        return None, None, "unreachable", redact_secret(str(reason), secret_to_redact)
    except OSError as exc:
        return None, None, "unreachable", redact_secret(str(exc), secret_to_redact)


def test_provider_connection(
    *,
    provider: dict[str, Any],
    api_key: str | None,
    checked_at: str,
    allow_paid_apis: bool,
    local_only_privacy_mode: bool,
    require_approval_for_paid: bool = True,
) -> ProviderHealthResult:
    """Test connectivity & model visibility without spending generation tokens or leaking secrets."""
    pid = str(provider["id"])
    name = str(provider.get("name") or pid)
    ptype = str(provider.get("provider_type") or "openai_compat")
    tier = str(provider.get("tier") or "free-tier")
    is_paid = tier == "optional-paid"
    default_model = str(provider.get("default_model") or "").strip()
    timeout_seconds = float(provider.get("timeout_seconds") or 12.0)
    raw_base_url = str(provider.get("base_url") or "").strip()
    base_url = (raw_base_url or DEFAULT_BASE_URLS.get(pid, "")).rstrip("/")

    # Safeguard 1: Local-only privacy mode blocks cloud checks.
    is_local = ptype == "ollama" or tier == "free-local"
    if local_only_privacy_mode and not is_local:
        return ProviderHealthResult(
            provider_id=pid,
            ok=False,
            status="blocked_privacy",
            message=f"{name} is blocked while Local-only privacy mode is enabled.",
            checked_at=checked_at,
            discovered_models=[],
            model_found=None,
        )

    # Safeguard 2: Paid providers stay blocked unless explicitly approved.
    if is_paid and (not allow_paid_apis or require_approval_for_paid):
        return ProviderHealthResult(
            provider_id=pid,
            ok=False,
            status="blocked_paid",
            message=f"{name} is a paid API and remains blocked until explicitly approved.",
            checked_at=checked_at,
            discovered_models=[],
            model_found=None,
        )

    if not base_url:
        return ProviderHealthResult(
            provider_id=pid,
            ok=False,
            status="not_configured",
            message=f"{name} is missing a valid base URL.",
            checked_at=checked_at,
            discovered_models=[],
            model_found=None,
        )

    try:
        base_url = validate_base_url(base_url)
    except ValueError as exc:
        return ProviderHealthResult(
            provider_id=pid,
            ok=False,
            status="error",
            message=str(exc),
            checked_at=checked_at,
            discovered_models=[],
            model_found=None,
        )

    # 1. Local Ollama check via /api/tags
    if ptype == "ollama":
        http_code, data, err_kind, err_msg = _http_get_json(
            f"{base_url}/api/tags",
            headers={"Accept": "application/json"},
            timeout_seconds=min(timeout_seconds, 10.0),
        )
        if err_kind:
            friendly = {
                "timeout": f"Timed out connecting to local Ollama at {base_url}.",
                "unreachable": f"Could not reach local Ollama at {base_url}. Start Ollama and try again.",
            }.get(err_kind, f"Ollama check failed (HTTP {http_code}): {err_msg}")
            return ProviderHealthResult(
                provider_id=pid,
                ok=False,
                status=err_kind,
                message=friendly,
                checked_at=checked_at,
                discovered_models=[],
                model_found=None,
            )

        models_raw = data.get("models") if isinstance(data, dict) else []
        discovered = [
            str(item.get("name")).strip()
            for item in (models_raw or [])
            if isinstance(item, dict) and item.get("name")
        ]
        if default_model:
            found = any(
                m == default_model or m.startswith(f"{default_model}:")
                for m in discovered
            )
        else:
            found = bool(discovered)

        if discovered and default_model and not found:
            return ProviderHealthResult(
                provider_id=pid,
                ok=True,
                status="connected",
                message=(
                    f"Connected to Ollama ({len(discovered)} local model(s) installed), "
                    f"but '{default_model}' was not found. Run `ollama pull {default_model}`."
                ),
                checked_at=checked_at,
                discovered_models=discovered[:50],
                model_found=False,
            )
        return ProviderHealthResult(
            provider_id=pid,
            ok=True,
            status="connected",
            message=(
                f"Connected to local Ollama ({len(discovered)} model(s) available)."
                if discovered
                else "Connected to local Ollama, but no models are pulled yet."
            ),
            checked_at=checked_at,
            discovered_models=discovered[:50],
            model_found=found if discovered else False,
        )

    # Cloud & custom OpenAI-compatible checks
    clean_key = (api_key or "").strip()
    cred_ref = str(provider.get("credential_ref") or "").strip()
    if ptype == "gemini":
        if not clean_key:
            return ProviderHealthResult(
                provider_id=pid,
                ok=False,
                status="not_configured",
                message="Google Gemini API key is not configured.",
                checked_at=checked_at,
                discovered_models=[],
                model_found=None,
            )
        # Accept either /v1beta or full /v1beta/interactions custom override in tests.
        models_url = (
            base_url.removesuffix("/interactions") + "/models"
            if base_url.endswith("/interactions")
            else f"{base_url}/models"
        )
        if not raw_base_url:
            models_url = DEFAULT_GEMINI_ENDPOINT.removesuffix("/interactions") + "/models"
        http_code, data, err_kind, err_msg = _http_get_json(
            models_url,
            headers={"Accept": "application/json", "x-goog-api-key": clean_key},
            timeout_seconds=min(timeout_seconds, 15.0),
            secret_to_redact=clean_key,
        )
        if err_kind:
            return _build_cloud_error(pid, name, checked_at, http_code, err_kind, err_msg)

        discovered = []
        if isinstance(data, dict) and isinstance(data.get("models"), list):
            for item in data["models"]:
                if isinstance(item, dict) and item.get("name"):
                    discovered.append(str(item["name"]).removeprefix("models/"))
        model_found = (
            default_model in discovered
            if (discovered and default_model)
            else None
        )
        msg = f"Connected to {name}."
        if model_found is False:
            msg = f"Connected to {name}, though '{default_model}' was not listed in /models."
        return ProviderHealthResult(
            provider_id=pid,
            ok=True,
            status="connected",
            message=msg,
            checked_at=checked_at,
            discovered_models=discovered[:50],
            model_found=model_found,
        )

    # OpenAI-compatible (Groq, OpenRouter, DeepSeek, Qwen, custom Llama/vLLM/LM Studio)
    if cred_ref and not clean_key and ptype != "custom_openai_compat":
        return ProviderHealthResult(
            provider_id=pid,
            ok=False,
            status="not_configured",
            message=f"{name} is missing its API key ({cred_ref}).",
            checked_at=checked_at,
            discovered_models=[],
            model_found=None,
        )

    headers = {"Accept": "application/json"}
    if clean_key:
        headers["Authorization"] = f"Bearer {clean_key}"
    models_url = (
        base_url.removesuffix("/chat/completions") + "/models"
        if base_url.endswith("/chat/completions")
        else f"{base_url}/models"
    )
    http_code, data, err_kind, err_msg = _http_get_json(
        models_url,
        headers=headers,
        timeout_seconds=min(timeout_seconds, 15.0),
        secret_to_redact=clean_key or None,
    )
    if err_kind:
        return _build_cloud_error(pid, name, checked_at, http_code, err_kind, err_msg)

    discovered = []
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        for item in data["data"]:
            if isinstance(item, dict) and item.get("id"):
                discovered.append(str(item["id"]).strip())
    model_found = (
        default_model in discovered
        if (discovered and default_model)
        else None
    )
    msg = (
        f"Connected to {name} ({len(discovered)} model(s) listed)."
        if discovered
        else f"Connected to {name}."
    )
    if model_found is False:
        msg = f"Connected to {name}, though configured model '{default_model}' was not found in /models."

    return ProviderHealthResult(
        provider_id=pid,
        ok=True,
        status="connected",
        message=msg,
        checked_at=checked_at,
        discovered_models=discovered[:50],
        model_found=model_found,
    )


def _build_cloud_error(
    provider_id: str,
    name: str,
    checked_at: str,
    http_code: int | None,
    err_kind: str,
    err_msg: str,
) -> ProviderHealthResult:
    if err_kind == "auth_error":
        message = f"{name} rejected the API key (HTTP {http_code}). Check your credential and try again."
    elif err_kind == "rate_limited":
        message = f"{name} rate limit or quota reached (HTTP 429). Try again later."
    elif err_kind == "timeout":
        message = f"Connection to {name} timed out."
    elif err_kind == "unreachable":
        message = f"Could not reach {name}. Check your internet connection or base URL."
    else:
        message = f"{name} returned an error (HTTP {http_code}): {err_msg}"
    return ProviderHealthResult(
        provider_id=provider_id,
        ok=False,
        status=err_kind,
        message=message,
        checked_at=checked_at,
        discovered_models=[],
        model_found=None,
    )
