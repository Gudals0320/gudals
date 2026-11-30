"""출판사별 규칙: 논문 주소 바꾸기, PDF 주소 찾기, 판정 문구.

출판사마다 이 폴더에 파일 하나를 두고 그 안에 `PUBLISHER = Publisher(...)`를 적는다.
파일을 더하면 저절로 등록되고, 주소의 호스트(hosts의 이름이거나 그 하위 도메인)로 고른다.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from urllib.parse import urlsplit

from ..fetch.browser import PageSnapshot


@dataclass(frozen=True)
class Phrases:
    """판정 문구. 페이지 제목·보이는 글에서 대소문자를 가리지 않고 찾는다."""

    blocked: tuple[str, ...] = ()  # 캡차·봇 차단 화면
    not_subscribed: tuple[str, ...] = ()  # 구매·구독·기관 로그인 권유 화면
    blocked_urls: tuple[str, ...] = ()  # 끝 주소에 들어 있으면 차단 화면
    # 사람이 누르면 넘어가는 확인 화면(차단으로도 본다). 실제 브라우저는 이 화면이면 기다린다
    challenge: tuple[str, ...] = ()


@dataclass(frozen=True)
class Publisher:
    name: str
    hosts: tuple[str, ...]
    # Crossref가 준 논문 주소를 학외접속(redirector)이 받는 주소로 바꾼다. 못 바꾸면 None
    article_url: Callable[[str], str | None] | None = None
    # citation_pdf_url이 없을 때 스냅샷에서 PDF 주소를 찾는다
    pdf_url: Callable[[PageSnapshot], str | None] | None = None
    # citation_pdf_url이 PDF가 아닌 읽기 화면을 가리킬 때 고친다(None이면 그대로 쓴다)
    fix_pdf_url: Callable[[str, PageSnapshot], str | None] | None = None
    phrases: Phrases = Phrases()
    # 자동화 브라우저를 막는다고 알려진 출판사: 실제 브라우저가 있으면 처음부터 그것으로 연다
    blocks_automation: bool = False

    def matches(self, url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in self.hosts)


# 출판사를 가리지 않는 문구(출판사 파일의 문구와 함께 쓴다)
COMMON = Phrases(
    challenge=(
        # Cloudflare 확인 화면(영어·한국어)과 캡차
        "just a moment...",
        "잠시만 기다리십시오",
        "performing security verification",
        "verifies you are not a bot",
        "checking your browser",
        "checking if the site connection is secure",
        "enable javascript and cookies to continue",
        "are you a robot",
        "verify you are human",
        "verify that you are human",
        "confirm you are human",
        "사람인지 확인",
        "captcha",
    ),
    blocked=(
        "unusual traffic",
        "request unsuccessful. incapsula",
        "you don't have permission to access",
        "you have been blocked",
        "bot detection",
    ),
    not_subscribed=(
        "buy article",
        "buy this article",
        "purchase pdf",
        "purchase this article",
        "purchase access",
        "rent this article",
        "subscribe to journal",
        "subscribe to this journal",
        "get access",
        "access through your institution",
        "log in via your institution",
        "you do not have access",
        "you don't have access",
        "check access",
    ),
    blocked_urls=("/captcha", "hcaptcha.com", "recaptcha", "validate.perfdrive.com"),
)


@cache
def all_publishers() -> tuple[Publisher, ...]:
    """이 폴더의 모듈에서 PUBLISHER를 모은다(이름 순)."""
    found: list[Publisher] = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        pub = getattr(module, "PUBLISHER", None)
        if isinstance(pub, Publisher):
            found.append(pub)
    return tuple(found)


def for_url(url: str | None) -> Publisher | None:
    """주소의 호스트에 맞는 출판사 규칙. 없으면 None."""
    if not url:
        return None
    return next((p for p in all_publishers() if p.matches(url)), None)


def article_url(url: str) -> str:
    """redirector에 넘길 논문 주소. 출판사 규칙이 바꾸지 않으면 그대로."""
    pub = for_url(url)
    if pub is not None and pub.article_url is not None:
        return pub.article_url(url) or url
    return url


@cache
def challenge_phrases() -> tuple[str, ...]:
    """모든 출판사와 COMMON의 사람 확인 문구(실제 브라우저가 기다릴 화면)."""
    seen: dict[str, None] = dict.fromkeys(COMMON.challenge)
    for p in all_publishers():
        seen.update(dict.fromkeys(p.phrases.challenge))
    return tuple(seen)


def phrases_for(*urls: str | None) -> tuple[Phrases, ...]:
    """주소들에 맞는 출판사 문구와 COMMON."""
    pubs = {p for u in urls if (p := for_url(u)) is not None}
    return (COMMON, *(p.phrases for p in sorted(pubs, key=lambda p: p.name)))
