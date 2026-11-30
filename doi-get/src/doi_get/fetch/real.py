"""차단 대체 경로의 실제 브라우저 고르기.

BUILDERS는 설정 이름(fallback_browser 값) → 부품을 만드는 함수다. 만드는 함수는 그 브라우저가
이 컴퓨터에 없으면 None을 준다. auto는 이 표의 순서대로 처음 되는 것을 쓴다.
다른 실제 브라우저는 fetch/에 부품 파일을 두고 이 표에 한 줄 더한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from . import aside
from .browser import BrowserFactory
from .ratelimit import RateLimiter

log = logging.getLogger(__name__)

Notify = Callable[[str], None]
# (요청 간격, 알림, 사람 확인 때 창을 옮길지) → 부품
BUILDERS: dict[str, Callable[[RateLimiter, Notify | None, bool], BrowserFactory | None]] = {
    "aside": lambda limiter, notify, popup: aside.build(limiter, notify, popup=popup),
}


def pick(
    setting: str,
    limiter: RateLimiter,
    *,
    notify: Notify | None = None,
    popup: bool = True,
) -> BrowserFactory | None:
    """설정(fallback_browser, challenge_popup)에 맞는 실제 브라우저. 끄거나 없으면 None."""
    if setting == "none":
        return None
    names = list(BUILDERS) if setting == "auto" else [setting]
    for name in names:
        found = BUILDERS[name](limiter, notify, popup)
        if found is not None:
            return found
    if setting != "auto":
        log.warning(
            "fallback_browser = %r인데 그 브라우저를 찾지 못했습니다. 실제 브라우저 없이 갑니다",
            setting,
        )
    return None
