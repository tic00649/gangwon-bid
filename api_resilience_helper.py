"""Resilient API helper for 나라장터 / 조달청 endpoints (run #143 fix).

Fixes the exact hang seen in run #143:
- Even when build_bid_site.py ignores or wraps circuit breakers, tracks per-endpoint
  consecutive ConnectTimeout/error counts and permanently disables a dead endpoint
  for the current run once `max_endpoint_fails` (default 6) is exceeded.
- Short connect timeout (5s) and read timeout (12s), max 1 retry by default.
- Enforces total execution budget so the workflow exits cleanly before 45m cancellation.
"""

from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional


@dataclass
class EndpointState:
    threshold: int = 3
    cooldown_seconds: float = 300.0
    max_total_fails: int = 6
    consecutive_failures: int = 0
    total_failures: int = 0
    open_until: float = 0.0
    disabled_for_run: bool = False

    def allow_request(self) -> bool:
        if self.disabled_for_run:
            return False
        if self.open_until <= 0:
            return True
        if time.monotonic() >= self.open_until:
            self.open_until = 0.0
            self.consecutive_failures = max(0, self.threshold - 1)
            return True
        return False

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.open_until = 0.0

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        self.total_failures += 1
        if self.total_failures >= self.max_total_fails:
            self.disabled_for_run = True
            return
        if self.consecutive_failures >= self.threshold:
            self.open_until = time.monotonic() + self.cooldown_seconds


@dataclass
class ResilientFetcher:
    connect_timeout: float = field(default_factory=lambda: float(os.getenv("API_CONNECT_TIMEOUT", "5")))
    read_timeout: float = field(default_factory=lambda: float(os.getenv("API_READ_TIMEOUT", "12")))
    max_retries: int = field(default_factory=lambda: int(os.getenv("API_MAX_RETRIES", "1")))
    backoff_base: float = field(default_factory=lambda: float(os.getenv("API_RETRY_BACKOFF_BASE", "2")))
    budget_seconds: float = field(default_factory=lambda: float(os.getenv("API_TOTAL_BUDGET_SECONDS", "1200")))
    states: Dict[str, EndpointState] = field(default_factory=dict)
    start_time: float = field(default_factory=time.monotonic)

    def _state(self, key: str) -> EndpointState:
        threshold = int(os.getenv("API_CIRCUIT_BREAKER_THRESHOLD", "3"))
        cooldown = float(os.getenv("API_CIRCUIT_BREAKER_COOLDOWN", "300"))
        max_fails = int(os.getenv("API_MAX_CONSECUTIVE_ENDPOINT_FAILS", "6"))
        if key not in self.states:
            self.states[key] = EndpointState(
                threshold=threshold,
                cooldown_seconds=cooldown,
                max_total_fails=max_fails,
            )
        return self.states[key]

    def budget_remaining(self) -> float:
        return self.budget_seconds - (time.monotonic() - self.start_time)

    def call_with_resilience(
        self,
        endpoint: str,
        request_fn: Callable[[tuple[float, float]], Any],
        fallback_value: Any = None,
    ) -> Any:
        state = self._state(endpoint)
        if not state.allow_request():
            print(f"[SKIP] {endpoint} disabled/cooling down for this run")
            return fallback_value

        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            if self.budget_remaining() <= 15:
                print(f"[BUDGET] Time budget exhausted; skipping {endpoint}")
                return fallback_value
            try:
                result = request_fn((self.connect_timeout, self.read_timeout))
                state.record_success()
                return result
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                state.record_failure()
                if state.disabled_for_run:
                    print(f"[DISABLED] {endpoint} hit max failures ({state.total_failures}); skipping remaining calls")
                    break
                if attempt < self.max_retries and state.allow_request():
                    sleep_s = min(10.0, self.backoff_base * (2 ** attempt)) + random.uniform(0, 0.5)
                    print(
                        f"API retry {endpoint} ({attempt + 1}/{self.max_retries}): "
                        f"{type(exc).__name__}, {sleep_s:.1f}s 대기"
                    )
                    time.sleep(sleep_s)
                else:
                    print(f"API fail {endpoint} {type(exc).__name__}: {exc}")
                    break

        return fallback_value

    def summary(self) -> Dict[str, int]:
        return {k: v.total_failures for k, v in self.states.items() if v.total_failures > 0}
