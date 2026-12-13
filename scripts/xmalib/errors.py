"""错误类型：可读的业务错误与 429 退避。
@module xmalib.errors"""

from __future__ import annotations

import time
import random


class XmaError(RuntimeError):
    pass


class RateLimited(RuntimeError):
    def __init__(self, reset):
        super().__init__("429")
        self.reset = reset

    def wait_seconds(self, base: int = 20, jitter: int = 40) -> float:
        wait = 0
        if self.reset and str(self.reset).isdigit():
            wait = max(0, int(self.reset) - int(time.time()))
        return wait + random.uniform(base, base + jitter)
