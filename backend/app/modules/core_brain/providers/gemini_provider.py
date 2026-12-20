"""Google Gemini server-side provider adapter using the Interactions REST API (pure stdlib)."""

from __future__ import annotations

import json
import os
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

DEFAULT_GEMINI_MODEL = "gemini-helium"
DEFAULT_GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"


def _extract_interaction_text(data: dict[str, object]) -> str:
    """Extract trailing model_output text from an Interactions API JSON payload."""
    direct = data.get("output_text")
    if isinstance(direct, str) and direct:
        return direct

    parts: list[str] = []
    steps = data.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            if step.get("type") != "model_output":
                continue
            content = step.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text = block.get("text")
                        if isinstance(text, str):
                            parts.append(text)
    return "".join(parts)


class GeminiProvider(AIProvider):
    """Server-side Gemini adapter calling v1beta/interactions with store=False."""

    provider_id = "gemini"
    display_name = "Google Gemini"
    tier = "free-tier"
    is_paid = False
    credential_ref = "env:GEMINI_API_KEY"
    capabilities = ProviderCapabilities(
        streaming=True,
        system_instruction=True,
        max_context_tokens=32000,
        supports_local_offline=False,
        supports_vision=True,
    )

    def __init__(
        self,
        *,
        credential_store: CredentialStore,
        default_model: str = "",
        endpoint: str = DEFAULT_GEMINI_ENDPOINT,
        timeout_seconds: float = 90.0,
    ) -> None:
        self.credential_store = credential_store
        self.default_model = (
            default_model or os.getenv("GEMINI_MODEL", "") or DEFAULT_GEMINI_MODEL
        ).strip()
        self.endpoint = endpoint.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return self.credential_store.is_configured(self.credential_ref)

    def _get_api_key(self) -> str:
        secret = self.credential_store.get_secret(self.credential_ref)
        if not secret or not secret.strip():
            raise MissingConfigError(
                "Google Gemini API key is not configured on the backend (GEMINI_API_KEY).",
                provider_id=self.provider_id,
            )
        return secret.strip()

    def _build_payload(self, request: AIRequest, *, stream: bool) -> dict[str, object]:
        input_steps: list[dict[str, object]] = []
        for turn in request.messages:
            step_type = "user_input" if turn.role == "user" else "model_output"
            input_steps.append(
                {
                    "type": step_type,
                    "content": [{"type": "text", "text": turn.content}],
                }
            )

        model = (request.model or self.default_model or DEFAULT_GEMINI_MODEL).strip()
        payload: dict[str, object] = {
            "model": model,
            "input": input_steps,
            "store": False,
        }
        if request.system_instruction.strip():
            payload["system_instruction"] = request.system_instruction.strip()

        # Pass thinking_level only when explicitly requested (never temperature/top_p/top_k/thinking_budget).
        if request.thinking_level in {"minimal", "low", "medium", "high"}:
            payload["generation_config"] = {"thinking_level": request.thinking_level}

        if stream:
            payload["stream"] = True
        return payload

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
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            self._raise_http_error(exc, api_key)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise NetworkError(
                redact_secret(f"Network error contacting Google Gemini: {exc}", api_key),
                provider_id=self.provider_id,
            ) from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "Google Gemini returned malformed JSON.", provider_id=self.provider_id
            ) from exc

        text = _extract_interaction_text(data)
        if not text:
            raise ProviderError(
                "Google Gemini returned an empty response.", provider_id=self.provider_id
            )

        input_tokens = sum(estimate_tokens(t.content) for t in request.messages)
        return AIResponse(
            text=text,
            provider_id=self.provider_id,
            model=model,
            finish_reason="stop",
            estimated_input_tokens=input_tokens,
            estimated_output_tokens=estimate_tokens(text),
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
        stream_url = f"{self.endpoint}?alt=sse"
        http_req = urllib.request.Request(
            stream_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            resp = urllib.request.urlopen(http_req, timeout=self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            self._raise_http_error(exc, api_key)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise NetworkError(
                redact_secret(f"Network error contacting Google Gemini: {exc}", api_key),
                provider_id=self.provider_id,
            ) from exc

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
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                if event.get("error"):
                    err_obj = event["error"]
                    msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise ProviderError(
                        redact_secret(str(msg or "Gemini streaming error."), api_key),
                        provider_id=self.provider_id,
                    )

                event_type = event.get("event_type")
                if event_type == "step.delta":
                    delta = event.get("delta")
                    if isinstance(delta, dict) and delta.get("type") == "text":
                        text = delta.get("text")
                        if isinstance(text, str) and text:
                            yield StreamChunk(
                                kind="delta",
                                text=text,
                                provider_id=self.provider_id,
                                model=model,
                            )
                elif event_type == "interaction.completed":
                    yield StreamChunk(
                        kind="done",
                        provider_id=self.provider_id,
                        model=model,
                        finish_reason="stop",
                    )
                    return

        yield StreamChunk(
            kind="done",
            provider_id=self.provider_id,
            model=model,
            finish_reason="stop",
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

        if exc.code in {401, 403} or "api_key_invalid" in lowered or "api key not valid" in lowered:
            raise AuthError(
                "Google Gemini rejected the configured API key. Please check GEMINI_API_KEY in backend/.env.",
                provider_id=self.provider_id,
            ) from exc
        if exc.code == 429:
            raise RateLimitError(
                "Google Gemini quota or rate limit reached (HTTP 429). Try again shortly or switch to a local model.",
                provider_id=self.provider_id,
            ) from exc
        if exc.code == 400 and ("token" in lowered or "context" in lowered or "too large" in lowered):
            raise ContextLengthError(
                f"Conversation exceeded Gemini's context limit: {safe_detail}",
                provider_id=self.provider_id,
            ) from exc
        if exc.code == 404:
            raise ProviderError(
                f"Google Gemini model '{self.default_model}' was not found (HTTP 404).",
                provider_id=self.provider_id,
            ) from exc
        raise ProviderError(
            f"Google Gemini returned HTTP {exc.code}: {safe_detail}",
            provider_id=self.provider_id,
        ) from exc
