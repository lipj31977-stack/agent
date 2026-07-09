from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FaultProfile:
    timeout_probability: float = 0.0
    invalid_json_probability: float = 0.0
    rate_limit_probability: float = 0.0
    latency_ms: int = 0


class FaultInjector:
    def __init__(self, profile: FaultProfile, *, seed: int = 0) -> None:
        self.profile = profile
        self.random = random.Random(seed)

    def wrap(self, handler):
        def injected(*args: Any, **kwargs: Any):
            if self.profile.latency_ms:
                time.sleep(self.profile.latency_ms / 1000)
            draw = self.random.random()
            if draw < self.profile.timeout_probability:
                raise TimeoutError("故障注入：API 超时")
            draw = self.random.random()
            if draw < self.profile.rate_limit_probability:
                raise RuntimeError("故障注入：429 rate limit")
            result = handler(*args, **kwargs)
            draw = self.random.random()
            if draw < self.profile.invalid_json_probability:
                return "INVALID_JSON"
            return result

        return injected
