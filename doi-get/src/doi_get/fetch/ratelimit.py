"""호스트별 요청 간격: 직전 요청 뒤 설정 범위의 무작위 간격을 기다린다."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit


def host_of(target: str) -> str:
    """주소나 호스트 이름에서 호스트(소문자, 포트 없음)를 꺼낸다."""
    host = urlsplit(target if "://" in target else f"//{target}").hostname
    if not host:
        raise ValueError(f"호스트를 알 수 없는 주소: {target!r}")
    return host


class RateLimiter:
    def __init__(
        self,
        interval: tuple[float, float] = (3.0, 5.0),
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        lo, hi = interval
        if lo < 0 or lo > hi:
            raise ValueError(f"요청 간격이 틀렸습니다: {interval!r}")
        self.interval = (float(lo), float(hi))
        self._clock = clock
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, target: str) -> float:
        """그 호스트의 직전 요청 뒤 간격이 지날 때까지 기다리고, 기다린 초를 돌려준다."""
        host = host_of(target)
        with self._lock:
            waited = 0.0
            last = self._last.get(host)
            if last is not None:
                gap = self._rng.uniform(*self.interval)
                remaining = last + gap - self._clock()
                if remaining > 0:
                    self._sleep(remaining)
                    waited = remaining
            self._last[host] = self._clock()
            return waited

    def mark(self, target: str) -> None:
        """요청이 끝난 때를 기록한다(다음 간격은 여기서부터 잰다)."""
        host = host_of(target)
        with self._lock:
            self._last[host] = self._clock()

    @contextmanager
    def slot(self, target: str) -> Iterator[None]:
        """with limiter.slot(url): 요청 — 앞에서 기다리고 끝난 때를 기록한다."""
        self.wait(target)
        try:
            yield
        finally:
            self.mark(target)
