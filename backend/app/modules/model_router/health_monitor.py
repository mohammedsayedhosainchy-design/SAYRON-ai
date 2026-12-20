"""Passive provider health, latency, and rate-limit cooldown monitor (zero unnecessary API calls)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.db.migrations import utc_now_iso


@dataclass
class _ProviderRuntimeStats:
    consecutive_failures: int = 0
    total_successes: int = 0
    total_failures: int = 0
    rate_limit_hits: int = 0
    last_error_code: str = ""
    last_error_message: str = ""
    last_success_at: str | None = None
    last_failure_at: str | None = None
    cooldown_until_monotonic: float = 0.0
    rate_limited_until_monotonic: float = 0.0
    avg_latency_ms: float | None = None


class ProviderHealthMonitor:
    """Tracks live failure/rate-limit cooldowns and passive latency EMA per provider.

    Reuses Stage 5 persisted health metadata (`provider_configs.last_status`) without
    sending unsolicited network probes.
    """

    def __init__(
        self,
        *,
        rate_limit_cooldown_seconds: float = 60.0,
        failure_cooldown_seconds: float = 20.0,
        auth_cooldown_seconds: float = 120.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._stats: dict[str, _ProviderRuntimeStats] = {}
        self.rate_limit_cooldown_seconds = rate_limit_cooldown_seconds
        self.failure_cooldown_seconds = failure_cooldown_seconds
        self.auth_cooldown_seconds = auth_cooldown_seconds
        self._clock = clock or time.monotonic

    def _get_or_create(self, provider_id: str) -> _ProviderRuntimeStats:
        stats = self._stats.get(provider_id)
        if stats is None:
            stats = _ProviderRuntimeStats()
            self._stats[provider_id] = stats
        return stats

    def record_success(self, provider_id: str, *, latency_ms: float) -> None:
        with self._lock:
            stats = self._get_or_create(provider_id)
            stats.consecutive_failures = 0
            stats.total_successes += 1
            stats.last_error_code = ""
            stats.last_error_message = ""
            stats.last_success_at = utc_now_iso()
            stats.cooldown_until_monotonic = 0.0
            stats.rate_limited_until_monotonic = 0.0
            bounded = max(1.0, float(latency_ms))
            if stats.avg_latency_ms is None:
                stats.avg_latency_ms = bounded
            else:
                stats.avg_latency_ms = (stats.avg_latency_ms * 0.65) + (bounded * 0.35)

    def record_failure(
        self,
        provider_id: str,
        *,
        error_code: str,
        message: str = "",
        latency_ms: float | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        now = self._clock()
        with self._lock:
            stats = self._get_or_create(provider_id)
            stats.consecutive_failures += 1
            stats.total_failures += 1
            stats.last_error_code = error_code
            stats.last_error_message = message[:200]
            stats.last_failure_at = utc_now_iso()
            if latency_ms is not None and latency_ms >= 0:
                bounded = max(1.0, float(latency_ms))
                if stats.avg_latency_ms is None:
                    stats.avg_latency_ms = bounded
                else:
                    stats.avg_latency_ms = (stats.avg_latency_ms * 0.75) + (bounded * 0.25)

            lower = (error_code or "").lower()
            if "rate_limit" in lower or "429" in lower:
                stats.rate_limit_hits += 1
                backoff = (
                    max(5.0, float(retry_after_seconds))
                    if retry_after_seconds is not None
                    else min(self.rate_limit_cooldown_seconds * (2 ** min(stats.rate_limit_hits - 1, 3)), 300.0)
                )
                stats.rate_limited_until_monotonic = max(stats.rate_limited_until_monotonic, now + backoff)
                stats.cooldown_until_monotonic = max(stats.cooldown_until_monotonic, stats.rate_limited_until_monotonic)
            elif "auth" in lower:
                stats.cooldown_until_monotonic = max(stats.cooldown_until_monotonic, now + self.auth_cooldown_seconds)
            else:
                backoff = min(self.failure_cooldown_seconds * min(stats.consecutive_failures, 3), 120.0)
                stats.cooldown_until_monotonic = max(stats.cooldown_until_monotonic, now + backoff)

    def clear_provider(self, provider_id: str) -> None:
        """Reset cooldown state (e.g., after a user updates credentials or passes a manual health test)."""
        with self._lock:
            self._stats.pop(provider_id, None)

    def availability_check(self, provider_id: str, *, persisted_status: str = "") -> tuple[bool, str, str]:
        """Return (is_available, state_label, human_reason) without making network requests."""
        now = self._clock()
        with self._lock:
            stats = self._stats.get(provider_id)
            if stats is not None:
                if stats.rate_limited_until_monotonic > now:
                    wait_s = int(max(1, round(stats.rate_limited_until_monotonic - now)))
                    return (
                        False,
                        "rate_limited",
                        f"Rate limit cooldown active (~{wait_s}s remaining).",
                    )
                if stats.cooldown_until_monotonic > now:
                    wait_s = int(max(1, round(stats.cooldown_until_monotonic - now)))
                    state = "auth_error" if "auth" in stats.last_error_code.lower() else "cooldown"
                    return (
                        False,
                        state,
                        f"Temporarily unhealthy after {stats.last_error_code or 'error'} (~{wait_s}s cooldown).",
                    )
                if stats.total_successes > 0:
                    return True, "healthy", "Recent requests succeeded."

        st = (persisted_status or "").strip().lower()
        if st == "connected":
            return True, "healthy", "Last health check connected."
        if st in {"auth_error", "rate_limited", "timeout", "unreachable"}:
            # Persisted check failure is advisory; let fallback deprioritize rather than permanently lock out
            # if the user fixed the issue externally without re-clicking Test.
            return True, f"degraded_{st}", f"Last manual health check reported {st}."
        return True, "unknown", "Not yet health-checked."

    def average_latency_ms(self, provider_id: str) -> float | None:
        with self._lock:
            stats = self._stats.get(provider_id)
            return stats.avg_latency_ms if stats is not None else None

    def snapshot(self, provider_id: str, *, persisted_status: str = "") -> dict[str, Any]:
        available, state, reason = self.availability_check(provider_id, persisted_status=persisted_status)
        now = self._clock()
        with self._lock:
            stats = self._stats.get(provider_id)
            if stats is None:
                return {
                    "provider_id": provider_id,
                    "available": available,
                    "state": state,
                    "reason": reason,
                    "consecutive_failures": 0,
                    "total_successes": 0,
                    "total_failures": 0,
                    "rate_limit_hits": 0,
                    "cooldown_seconds_remaining": 0,
                    "avg_latency_ms": None,
                    "last_success_at": None,
                    "last_failure_at": None,
                }
            remaining = max(
                stats.cooldown_until_monotonic - now,
                stats.rate_limited_until_monotonic - now,
                0.0,
            )
            return {
                "provider_id": provider_id,
                "available": available,
                "state": state,
                "reason": reason,
                "consecutive_failures": stats.consecutive_failures,
                "total_successes": stats.total_successes,
                "total_failures": stats.total_failures,
                "rate_limit_hits": stats.rate_limit_hits,
                "cooldown_seconds_remaining": int(round(remaining)) if remaining > 0 else 0,
                "avg_latency_ms": round(stats.avg_latency_ms, 1) if stats.avg_latency_ms is not None else None,
                "last_success_at": stats.last_success_at,
                "last_failure_at": stats.last_failure_at,
            }
