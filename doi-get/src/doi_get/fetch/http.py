"""바깥 요청을 내는 얇은 HTTP 부품: User-Agent, 시간 제한, 호스트별 요청 간격, 가린 로그."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from .. import __version__
from ..config import Config
from ..redact import redact
from .ratelimit import RateLimiter

log = logging.getLogger(__name__)

USER_AGENT = f"doi-get/{__version__}"  # 개인 정보를 넣지 않는다
DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=10.0)


class HttpClient:
    """httpx.Client를 감싼다. 요청마다 그 호스트의 간격을 지킨다."""

    def __init__(
        self,
        *,
        limiter: RateLimiter,
        transport: httpx.BaseTransport | None = None,
        timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    ) -> None:
        self.limiter = limiter
        self._client = httpx.Client(
            transport=transport,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
        )

    @property
    def cookies(self) -> httpx.Cookies:
        return self._client.cookies

    def request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        """요청 하나. 연결 오류·시간 초과는 httpx.HTTPError로 그대로 낸다."""
        with self.limiter.slot(url):
            log.debug("요청 %s %s", method, redact(url))
            try:
                resp = self._client.request(method, url, **kw)
            except httpx.HTTPError as e:
                log.debug("요청 실패 %s %s: %s", method, redact(url), type(e).__name__)
                raise
        log.debug("응답 %s %s", resp.status_code, redact(str(resp.request.url)))
        return resp

    def get(self, url: str, **kw: Any) -> httpx.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw: Any) -> httpx.Response:
        return self.request("POST", url, **kw)

    @contextmanager
    def stream(self, method: str, url: str, **kw: Any) -> Iterator[httpx.Response]:
        """본문을 다 받지 않고 앞부분만 볼 때(예: PDF 머리 확인)."""
        with self.limiter.slot(url):
            log.debug("요청(스트림) %s %s", method, redact(url))
            with self._client.stream(method, url, **kw) as resp:
                log.debug("응답 %s %s", resp.status_code, redact(str(resp.request.url)))
                yield resp

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def make_client(
    config: Config,
    *,
    transport: httpx.BaseTransport | None = None,
    limiter: RateLimiter | None = None,
) -> HttpClient:
    """설정의 요청 간격으로 HttpClient를 만든다. 시험은 transport를 넣는다."""
    return HttpClient(
        limiter=limiter or RateLimiter(config.request_interval),
        transport=transport,
    )
