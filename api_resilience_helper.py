"""Resilient API helper for 나라장터 / 조달청 endpoints (run #140 fix).

Root-level helper module for build_bid_site.py:
- Separates connect timeout (default 6s) from read timeout (default 15s)
- Caps retries per call (default 2) with jittered backoff
- Trips per-endpoint CircuitBreaker on repeated ConnectTimeout / errors
- Enforces a total execution time budget so GitHub Actions exits cleanly
- Tracks endpoint failure counts for run summaries
"""

from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional


@dataclass
class CircuitBreaker:
    threshold: int = 4
    cooldown_seconds: float = 180.0
    failures: int = 0
    consecutive_failures: int = 0
    total_failures: int = 0
    open_until: float = 0.0

    def allow_request(self) -> bool:
        if self.open_until <= 0:
            return True
        if time.monotonic() >= self.open_until:
            self.open_until = 0.0
            self.consecutive_failures = max(0, self.threshold - 1)
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self.consecutive_failures = 0
        self.open_until = 0.0

    def record_failure(self) -> None:
        self.failures += 1
        self.consecutive_failures += 1
        self.total_failures += 1
        if self.consecutive_failures >= self.threshold:
            self.open_until = time.monotonic() + self.cooldown_seconds


@dataclass
class ResilientFetcher:
    connect_timeout: float = field(default_factory=lambda: float(os.getenv("API_CONNECT_TIMEOUT", "6")))
    read_timeout: float = field(default_factory=lambda: float(os.getenv("API_READ_TIMEOUT", "15")))
    max_retries: int = field(default_factory=lambda: int(os.getenv("API_MAX_RETRIES", "2")))
    backoff_base: float = field(default_factory=lambda: float(os.getenv("API_RETRY_BACKOFF_BASE", "2")))
    budget_seconds: float = field(default_factory=lambda: float(os.getenv("API_TOTAL_BUDGET_SECONDS", "1080")))
    breakers: Dict[str, CircuitBreaker] = field(default_factory=dict)
    start_time: float = field(default_factory=time.monotonic)

    def _breaker(self, key: str) -> CircuitBreaker:
        threshold = int(os.getenv("API_CIRCUIT_BREAKER_THRESHOLD", "4"))
        cooldown = float(os.getenv("API_CIRCUIT_BREAKER_COOLDOWN", "180"))
        if key not in self.breakers:
            self.breakers[key] = CircuitBreaker(threshold=threshold, cooldown_seconds=cooldown)
        return self.breakers[key]

    def budget_remaining(self) -> float:
        return self.budget_seconds - (time.monotonic() - self.start_time)

    def call_with_resilience(
        self,
        endpoint: str,
        request_fn: Callable[[tuple[float, float]], Any],
        fallback_value: Any = None,
    ) -> Any:
        breaker = self._breaker(endpoint)
        if not breaker.allow_request():
            print(f"[CB OPEN] Skipping {endpoint} during cooldown")
            return fallback_value

        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            if self.budget_remaining() <= 15:
                print(f"[BUDGET] Time budget exhausted; skipping {endpoint}")
                return fallback_value
            try:
                result = request_fn((self.connect_timeout, self.read_timeout))
                breaker.record_success()
                return result
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                breaker.record_failure()
                if attempt < self.max_retries and breaker.allow_request():
                    sleep_s = min(20.0, self.backoff_base * (2 ** attempt)) + random.uniform(0, 0.8)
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
        return {k: v.total_failures for k, v in self.breakers.items() if v.total_failures > 0}
