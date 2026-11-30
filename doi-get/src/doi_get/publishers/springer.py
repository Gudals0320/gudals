"""Springer Nature의 link.springer.com(nature.com은 표준 태그만으로 된다)."""

from __future__ import annotations

import re
from urllib.parse import unquote, urljoin, urlsplit

from ..fetch.browser import PageSnapshot
from . import Phrases, Publisher

LINK = "https://link.springer.com"

# Crossref의 link.springer.com/<DOI> 또는 /article/<DOI>, /chapter/<DOI> 꼴
_PATH = re.compile(r"^/(?:(article|chapter|book|referenceworkentry)/)?(10\.\d{4,9}/.+?)/?$")
# 책(978-…)의 장은 /chapter/, 그 밖은 학술지 논문으로 본다
_BOOK = re.compile(r"^10\.\d+/978-")
# 내려받기 단추: /content/pdf/<DOI>.pdf
_CONTENT_PDF = re.compile(r'href="([^"]*/content/pdf/[^"]+\.pdf)"')


def doi_of(url: str) -> tuple[str | None, str | None]:
    """주소에서 (종류, DOI). 못 찾으면 (None, None)."""
    m = _PATH.match(unquote(urlsplit(url).path))
    return (m[1], m[2]) if m else (None, None)


def article_url(url: str) -> str | None:
    """link.springer.com/<DOI> → https://link.springer.com/article/<DOI> (책의 장은 /chapter/)."""
    kind, doi = doi_of(url)
    if doi is None:
        return None
    if kind is None:
        kind = "chapter" if _BOOK.match(doi) else "article"
    return f"{LINK}/{kind}/{doi}"


def pdf_url(page: PageSnapshot) -> str | None:
    if m := _CONTENT_PDF.search(page.html):
        return urljoin(page.url, m[1].replace("&amp;", "&"))
    _, doi = doi_of(page.url)
    return f"{LINK}/content/pdf/{doi}.pdf" if doi else None


PUBLISHER = Publisher(
    name="Springer",
    hosts=("link.springer.com", "fsso.springer.com"),
    article_url=article_url,
    pdf_url=pdf_url,
    phrases=Phrases(
        not_subscribed=(
            "access this article",
            "buy article pdf",
            "log in via an institution",
            "institutional subscriptions",
        ),
    ),
)
