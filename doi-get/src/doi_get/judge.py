"""받은 내용으로 판정하기: PDF 앞부분, 그다음 페이지 문구.

문구는 자료로 한곳에 둔다: 출판사 화면은 publishers/, 학외접속 화면은 institutions/*.toml.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from .fetch.browser import PageSnapshot, PdfProbe
from .institution import Pages
from .publishers import Phrases, challenge_phrases

PDF_TYPE = "application/pdf"
PDF_MAGIC = b"%PDF"

# 잘린 HTML의 닫히지 않은 script도 지운다
_TAG = re.compile(r"(?s)<(script|style)\b.*?(?:</\1>|$)|<[^>]+>")
_SPACE = re.compile(r"\s+")


class Screen(StrEnum):
    """페이지가 어떤 화면인지."""

    BLOCKED = "blocked"  # 캡차·봇 차단
    LOGIN = "login"  # 학외접속 로그인으로 떨어짐(세션 없음)
    PROXY_NOT_FOUND = "proxy_not_found"  # 학외접속이 모르는 주소
    NOT_SUBSCRIBED = "not_subscribed"  # 구매·구독·기관 로그인 권유
    OTHER = "other"


@dataclass(frozen=True)
class Seen:
    screen: Screen
    phrase: str | None = None  # 맞은 문구(보고용)


def is_pdf(probe: PdfProbe) -> bool:
    """Content-Type이 application/pdf이고 내용이 %PDF로 시작해야 PDF."""
    ctype = (probe.content_type or "").split(";")[0].strip().lower()
    return ctype == PDF_TYPE and probe.head.lstrip()[:4] == PDF_MAGIC


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text).strip().lower()


def html_text(html: str) -> str:
    """HTML에서 대강의 글(스크립트·태그를 뺀다)."""
    return _TAG.sub(" ", html)


def _find(haystack: str, phrases: tuple[str, ...]) -> str | None:
    return next((p for p in phrases if _norm(p) in haystack), None)


def classify(
    page: PageSnapshot,
    pages: Pages,
    phrases: tuple[Phrases, ...],
) -> Seen:
    """제목·보이는 글·끝 주소로 화면을 나눈다. 차단을 가장 먼저 본다."""
    hay = _norm(f"{page.title}\n{page.text}")
    url = page.url.lower()

    for ph in phrases:
        if hit := _find(hay, ph.challenge) or _find(hay, ph.blocked):
            return Seen(Screen.BLOCKED, hit)
        if hit := next((u for u in ph.blocked_urls if u.lower() in url), None):
            return Seen(Screen.BLOCKED, hit)
    if hit := _find(hay, pages.not_found):
        return Seen(Screen.PROXY_NOT_FOUND, hit)
    if hit := next((u for u in pages.login_urls if url.startswith(u.lower())), None):
        return Seen(Screen.LOGIN, hit)
    if hit := _find(hay, pages.login):
        return Seen(Screen.LOGIN, hit)
    for ph in phrases:
        if hit := _find(hay, ph.not_subscribed):
            return Seen(Screen.NOT_SUBSCRIBED, hit)
    return Seen(Screen.OTHER)


def is_challenge(page: PageSnapshot) -> str | None:
    """사람이 누르면 넘어가는 확인 화면이면 맞은 문구, 아니면 None."""
    return _find(_norm(f"{page.title}\n{page.text}"), challenge_phrases())


def probe_as_page(probe: PdfProbe) -> PageSnapshot:
    """PDF가 아닌 응답을 문구로 보려고 스냅샷 꼴로 바꾼다."""
    raw = probe.head.decode("utf-8", errors="replace")
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    return PageSnapshot(
        url=probe.url,
        status=probe.status,
        title=m[1].strip() if m else "",
        html=raw,
        text=html_text(raw),
    )
