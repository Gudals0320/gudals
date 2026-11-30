"""IEEE Xplore(ieeexplore.ieee.org)."""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin

from ..fetch.browser import PageSnapshot
from . import Phrases, Publisher

XPLORE = "https://ieeexplore.ieee.org"

# /document/<번호>, /abstract/document/<번호>, stamp.jsp?...arnumber=<번호>
_NUMBER = re.compile(r"(?:/document/|[?&]arnumber=)(\d+)")
# stamp 페이지(PDF를 담은 틀)의 iframe·embed 주소
_FRAME_PDF = re.compile(r'<(?:iframe|embed)[^>]+src="([^"]+\.pdf[^"]*)"', re.IGNORECASE)


def number_of(url: str) -> str | None:
    m = _NUMBER.search(url)
    return m[1] if m else None


def article_url(url: str) -> str | None:
    """http://ieeexplore.ieee.org/document/<번호>/ → https://ieeexplore.ieee.org/document/<번호>."""
    n = number_of(url)
    return f"{XPLORE}/document/{n}" if n else None


def pdf_url(page: PageSnapshot) -> str | None:
    """stamp 페이지면 안에 담긴 PDF 주소, 아니면 PDF를 바로 주는 getPDF.jsp 주소."""
    if m := _FRAME_PDF.search(page.html):
        return urljoin(page.url, html.unescape(m[1]))
    n = number_of(page.url)
    return f"{XPLORE}/stampPDF/getPDF.jsp?tp=&arnumber={n}&ref=" if n else None


PUBLISHER = Publisher(
    name="IEEE",
    hosts=("ieeexplore.ieee.org",),
    article_url=article_url,
    pdf_url=pdf_url,
    blocks_automation=True,
    phrases=Phrases(
        blocked=(
            "unusual traffic detected",
            "has detected an unusual request pattern",
        ),
        not_subscribed=(
            "access to this document requires membership or subscription",
            "purchase pdf",
            "sign in to continue reading",
        ),
    ),
)
