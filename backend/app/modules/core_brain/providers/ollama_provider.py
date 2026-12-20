"""Local Ollama provider adapter using pure Python stdlib urllib."""

from __future__ import annotations

import json
import os
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator

from app.modules.core_brain.context import estimate_tokens
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    ContextLengthError,
    GenerationCancelledError,
    NetworkError,
    ProviderCapabilities,
    ProviderError,
    StreamChunk,
)


class OllamaProvider(AIProvider):
    """Connects to a local Ollama server (/api/chat) with zero external dependencies."""

    provider_id = "ollama"
    display_name = "Ollama (Local Offline)"
    tier = "free-local"
    is_paid = False
    credential_ref = ""
    capabilities = ProviderCapabilities(
        streaming=True,
        system_instruction=True,
        max_context_tokens=16000,
        supports_local_offline=True,
    )

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        default_model: str = "",
        timeout_seconds: float = 120.0,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.default_model = (default_model or os.getenv("OLLAMA_MODEL", "") or "llama3.2").strip()
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return bool(self.base_url)

    def check_reachable(self, timeout_seconds: float = 0.4) -> bool:
        """Fast probe for local Ollama tags endpoint without raising."""
        req = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                return resp.status == 200
        except Exception:
            return False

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

        payload = self._build_payload(request, stream=False)
        model = str(payload["model"])
        body = json.dumps(payload).encode("utf-8")
        http_req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            self._raise_http_error(exc, model)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise NetworkError(
                f"Could not connect to local Ollama at {self.base_url}. Make sure Ollama is running. ({exc})",
                provider_id=self.provider_id,
            ) from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "Ollama returned malformed JSON.", provider_id=self.provider_id
            ) from exc

        text = str((data.get("message") or {}).get("content") or "")
        if not text:
            raise ProviderError("Ollama returned an empty response.", provider_id=self.provider_id)

        input_tokens = sum(estimate_tokens(t.content) for t in request.messages)
        return AIResponse(
            text=text,
            provider_id=self.provider_id,
            model=model,
            finish_reason=str(data.get("done_reason") or "stop"),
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

        payload = self._build_payload(request, stream=True)
        model = str(payload["model"])
        body = json.dumps(payload).encode("utf-8")
        http_req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
            method="POST",
        )
        try:
            resp = urllib.request.urlopen(http_req, timeout=self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            self._raise_http_error(exc, model)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise NetworkError(
                f"Could not connect to local Ollama at {self.base_url}. Make sure Ollama is running. ({exc})",
                provider_id=self.provider_id,
            ) from exc

        with resp:
            for raw_line in resp:
                if cancel_event and cancel_event.is_set():
                    raise GenerationCancelledError(
                        "Generation stopped by user.", provider_id=self.provider_id
                    )
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if event.get("error"):
                    raise ProviderError(str(event["error"]), provider_id=self.provider_id)

                delta = str((event.get("message") or {}).get("content") or "")
                if delta:
                    yield StreamChunk(
                        kind="delta",
                        text=delta,
                        provider_id=self.provider_id,
                        model=model,
                    )

                if event.get("done"):
                    yield StreamChunk(
                        kind="done",
                        provider_id=self.provider_id,
                        model=model,
                        finish_reason=str(event.get("done_reason") or "stop"),
                    )
                    return

        yield StreamChunk(
            kind="done",
            provider_id=self.provider_id,
            model=model,
            finish_reason="stop",
        )

    def _raise_http_error(self, exc: urllib.error.HTTPError, model: str) -> None:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        detail = raw
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("error"):
                detail = str(parsed["error"])
        except Exception:
            pass

        if exc.code == 404:
            raise ProviderError(
                f"Ollama model '{model}' was not found locally. Run `ollama pull {model}` first.",
                provider_id=self.provider_id,
            ) from exc
        if "context" in detail.lower() and "length" in detail.lower():
            raise ContextLengthError(detail, provider_id=self.provider_id) from exc
        raise ProviderError(
            f"Ollama returned HTTP {exc.code}: {detail[:240] or exc.reason}",
            provider_id=self.provider_id,
        ) from exc
