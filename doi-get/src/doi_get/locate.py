"""스냅샷에서 PDF 주소 찾기: citation_pdf_url 태그 먼저, 없으면 출판사 규칙."""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urljoin

from . import publishers
from .fetch.browser import PageSnapshot


class _MetaParser(HTMLParser):
    def __init__(self, name: str) -> None:
        super().__init__(convert_charrefs=True)
        self.name = name.lower()
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta":
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        key = (a.get("name") or a.get("property") or "").strip().lower()
        if key == self.name and a.get("content", "").strip():
            self.found.append(a["content"].strip())


def meta_contents(html: str, name: str) -> list[str]:
    """<meta name=...> 값들(문서 순서)."""
    parser = _MetaParser(name)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # 망가진 HTML이어도 찾은 데까지 쓴다
        pass
    return parser.found


def citation_pdf_url(page: PageSnapshot) -> str | None:
    found = meta_contents(page.html, "citation_pdf_url")
    return urljoin(page.url, found[0]) if found else None


def find_pdf_url(page: PageSnapshot) -> str | None:
    """PDF 주소. 못 찾으면 None.

    citation_pdf_url이 읽기 화면을 가리키는 출판사는 규칙(fix_pdf_url)이 그 주소를 고친다.
    """
    pub = publishers.for_url(page.url)
    if url := citation_pdf_url(page):
        if pub is not None and pub.fix_pdf_url is not None:
            return pub.fix_pdf_url(url, page) or url
        return url
    if pub is not None and pub.pdf_url is not None:
        return pub.pdf_url(page)
    return None
