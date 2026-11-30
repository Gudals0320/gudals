"""Elsevier(ScienceDirect, Cell Press)."""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin

from ..fetch.browser import PageSnapshot
from . import Phrases, Publisher

SCIENCEDIRECT = "https://www.sciencedirect.com/science/article/pii/"

_PII = re.compile(r"/(?:retrieve/)?pii/([0-9A-Z()\-]+)", re.IGNORECASE)
# 페이지에 실린 자료(JSON)의 "linkToPdf":"/science/article/pii/.../pdfft?..."
_LINK_TO_PDF = re.compile(r'"linkToPdf"\s*:\s*"([^"]+)"')
# 내려받기 단추의 href(쿼리 md5·pid가 붙는다)
_PDFFT_HREF = re.compile(r'href="([^"]*/pdfft\b[^"]*)"')


def pii_of(url: str) -> str | None:
    m = _PII.search(url)
    return m[1].upper() if m else None


def article_url(url: str) -> str | None:
    """linkinghub.elsevier.com/retrieve/pii/<PII> → sciencedirect.com/science/article/pii/<PII>."""
    pii = pii_of(url)
    return SCIENCEDIRECT + pii if pii else None


def _clean(raw: str) -> str:
    return html.unescape(raw).replace("\\u002F", "/").replace("\\/", "/")


def pdf_url(page: PageSnapshot) -> str | None:
    """그 논문 PII가 든 pdfft href → 페이지 자료의 linkToPdf → /pdfft.

    실제 논문 페이지에는 citation_pdf_url과 linkToPdf가 없고, 추천 논문의 pdfft 링크도 함께 있다.
    """
    pii = pii_of(page.url)
    if pii:
        for raw in _PDFFT_HREF.findall(page.html):
            href = _clean(raw)
            if pii in href.upper():
                return urljoin(page.url, href)
    if m := _LINK_TO_PDF.search(page.html):
        return urljoin(page.url, _clean(m[1]))
    return f"{SCIENCEDIRECT}{pii}/pdfft" if pii else None


PUBLISHER = Publisher(
    name="Elsevier",
    hosts=("sciencedirect.com", "linkinghub.elsevier.com", "elsevier.com", "cell.com"),
    article_url=article_url,
    pdf_url=pdf_url,
    blocks_automation=True,
    phrases=Phrases(
        blocked=("there was a problem providing the content you requested",),
        challenge=("please confirm you are a human",),
        not_subscribed=(
            "get full text access",
            "purchase pdf",
            "access through your organization",
            "other access options",
        ),
    ),
)
