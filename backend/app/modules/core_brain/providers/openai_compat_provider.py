"""Reusable OpenAI-compatible provider adapter (Groq, OpenRouter, DeepSeek, Qwen, Llama endpoints)."""

from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator

from app.core.credentials import CredentialStore
from app.modules.core_brain.context import estimate_tokens
from app.modules.core_brain.providers.base import AIProvider, redact_secret
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    AuthError,
    ContextLengthError,
    GenerationCancelledError,
    MissingConfigError,
    NetworkError,
    ProviderCapabilities,
    ProviderError,
    RateLimitError,
    StreamChunk,
)


class OpenAICompatibleProvider(AIProvider):
    """Calls any /chat/completions endpoint with SSE streaming and CredentialStore auth."""

    def __init__(
        self,
        *,
        provider_id: str,
        display_name: str,
        base_url: str,
        default_model: str,
        credential_ref: str,
        credential_store: CredentialStore,
        tier: str = "free-tier",
        is_paid: bool = False,
        max_context_tokens: int = 16000,
        timeout_seconds: float = 90.0,
        extra_headers: dict[str, str] | None = None,
        require_api_key: bool = True,
        supports_local_offline: bool = False,
    ) -> None:
        self.provider_id = provider_id
        self.display_name = display_name
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model.strip()
        self.credential_ref = credential_ref
        self.credential_store = credential_store
        self.tier = tier
        self.is_paid = is_paid
        self.timeout_seconds = timeout_seconds
        self.extra_headers = dict(extra_headers or {})
        self.require_api_key = require_api_key
        self.capabilities = ProviderCapabilities(
            streaming=True,
            system_instruction=True,
            max_context_tokens=max_context_tokens,
            supports_local_offline=supports_local_offline,
        )

    def is_configured(self) -> bool:
        if not self.base_url or not self.default_model:
            return False
        if not self.credential_ref or not self.require_api_key:
            return True
        return self.credential_store.is_configured(self.credential_ref)

    def _get_api_key(self) -> str:
        if not self.credential_ref:
            return ""
        secret = self.credential_store.get_secret(self.credential_ref)
        if not secret or not secret.strip():
            if not self.require_api_key:
                return ""
            raise MissingConfigError(
                f"{self.display_name} is missing its API key ({self.credential_ref}).",
                provider_id=self.provider_id,
            )
        return secret.strip()

    def _build_url(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _build_headers(self, api_key: str, *, accept: str) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": accept,
            **self.extra_headers,
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def _build_payload(self, request: AIRequest, *, stream: bool) -> dict[str, object]:
        messages: list[dict[str, str]] = []
        if request.system_instruction.strip():
            messages.append({"role": "system", "content": request.system_instruction.strip()})
        for turn in request.messages:
            messages.append({"role": turn.role, "content": turn.content})

        model = (request.model or self.default_model).strip()
        return {
            "model": model,
            "messages": messages,
            "stream": stream,
        }

    def generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> AIResponse:
        if cancel_event and cancel_event.is_set():
            raise GenerationCancelledError("Generation stopped by user.", provider_id=self.provider_id)

        api_key = self._get_api_key()
        payload = self._build_payload(request, stream=False)
        model = str(payload["model"])
        http_req = urllib.request.Request(
            self._build_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers=self._build_headers(api_key, accept="application/json"),
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            self._raise_http_error(exc, api_key)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise NetworkError(
                redact_secret(f"Network error contacting {self.display_name}: {exc}", api_key),
                provider_id=self.provider_id,
            ) from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                f"{self.display_name} returned malformed JSON.", provider_id=self.provider_id
            ) from exc

        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(
                f"{self.display_name} returned no response choices.", provider_id=self.provider_id
            )
        choice = choices[0] or {}
        content = str((choice.get("message") or {}).get("content") or "")
        if not content:
            raise ProviderError(
                f"{self.display_name} returned an empty message.", provider_id=self.provider_id
            )

        input_tokens = sum(estimate_tokens(t.content) for t in request.messages)
        return AIResponse(
            text=content,
            provider_id=self.provider_id,
            model=str(data.get("model") or model),
            finish_reason=str(choice.get("finish_reason") or "stop"),
            estimated_input_tokens=input_tokens,
            estimated_output_tokens=estimate_tokens(content),
        )

    def stream_generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        if cancel_event and cancel_event.is_set():
            raise GenerationCancelledError("Generation stopped by user.", provider_id=self.provider_id)

        api_key = self._get_api_key()
        payload = self._build_payload(request, stream=True)
        model = str(payload["model"])
        http_req = urllib.request.Request(
            self._build_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers=self._build_headers(api_key, accept="text/event-stream"),
            method="POST",
        )
        try:
            resp = urllib.request.urlopen(http_req, timeout=self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            self._raise_http_error(exc, api_key)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise NetworkError(
                redact_secret(f"Network error contacting {self.display_name}: {exc}", api_key),
                provider_id=self.provider_id,
            ) from exc

        finish_reason = "stop"
        with resp:
            for raw_line in resp:
                if cancel_event and cancel_event.is_set():
                    raise GenerationCancelledError(
                        "Generation stopped by user.", provider_id=self.provider_id
                    )
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                if event.get("error"):
                    err_obj = event["error"]
                    msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise ProviderError(
                        redact_secret(str(msg or "Provider streaming error."), api_key),
                        provider_id=self.provider_id,
                    )

                choices = event.get("choices") or []
                if not choices:
                    continue
                choice = choices[0] or {}
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
                delta_text = str((choice.get("delta") or {}).get("content") or "")
                if delta_text:
                    yield StreamChunk(
                        kind="delta",
                        text=delta_text,
                        provider_id=self.provider_id,
                        model=str(event.get("model") or model),
                    )

        yield StreamChunk(
            kind="done",
            provider_id=self.provider_id,
            model=model,
            finish_reason=finish_reason,
        )

    def _raise_http_error(self, exc: urllib.error.HTTPError, api_key: str) -> None:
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

        safe_detail = redact_secret(detail[:260] or str(exc.reason), api_key)
        lowered = safe_detail.lower()

        if exc.code in {401, 403}:
            raise AuthError(
                f"{self.display_name} rejected the configured API key (HTTP {exc.code}).",
                provider_id=self.provider_id,
            ) from exc
        if exc.code == 429:
            raise RateLimitError(
                f"{self.display_name} rate limit or quota reached (HTTP 429). Try again shortly.",
                provider_id=self.provider_id,
            ) from exc
        if exc.code == 400 and ("context" in lowered or "token" in lowered or "too long" in lowered):
            raise ContextLengthError(
                f"{self.display_name} rejected the request as too long: {safe_detail}",
                provider_id=self.provider_id,
            ) from exc
        raise ProviderError(
            f"{self.display_name} returned HTTP {exc.code}: {safe_detail}",
            provider_id=self.provider_id,
        ) from exc
