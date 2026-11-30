"""Wiley(Wiley Online Library, 학회 하위 도메인 포함)."""

from __future__ import annotations

import html
import re
from urllib.parse import unquote, urlsplit

from ..fetch.browser import PageSnapshot
from . import Phrases, Publisher

WOL = "https://onlinelibrary.wiley.com/doi/"

# /doi/10.1002/x, /doi/abs/10.1002/x, /doi/full/…, /doi/pdf/…, /doi/epdf/…, /doi/pdfdirect/…
_DOI_PATH = re.compile(r"/doi/(?:[a-z]+/)?(10\.\d{4,9}/[^?#]+)", re.IGNORECASE)
_META_DOI = re.compile(r'<meta\s+name="citation_doi"\s+content="([^"]+)"', re.IGNORECASE)


def doi_of(url: str) -> str | None:
    parts = urlsplit(url)
    path = unquote(parts.path)
    if (parts.hostname or "").lower() == "doi.wiley.com":
        doi = path.lstrip("/")
        return doi if doi.startswith("10.") else None
    m = _DOI_PATH.search(path)
    return m[1] if m else None


def article_url(url: str) -> str | None:
    """doi.wiley.com/<DOI>, 학회 하위 도메인, /doi/abs/ 꼴 → onlinelibrary.wiley.com/doi/<DOI>."""
    doi = doi_of(url)
    return WOL + doi if doi else None


def pdf_url(page: PageSnapshot) -> str | None:
    """citation_pdf_url이 없을 때: /doi/pdfdirect/<DOI>(/doi/pdf/는 읽기 화면이다)."""
    doi = doi_of(page.url)
    if doi is None and (m := _META_DOI.search(page.html)):
        doi = html.unescape(m[1]).strip()
    return f"{WOL}pdfdirect/{doi}" if doi else None


def fix_pdf_url(url: str, page: PageSnapshot) -> str | None:
    """citation_pdf_url의 /doi/pdf/(읽기 화면, text/html) → /doi/pdfdirect/(PDF)."""
    doi = doi_of(url)
    if doi and "/doi/pdfdirect/" not in url:
        return f"{WOL}pdfdirect/{doi}"
    return None


PUBLISHER = Publisher(
    name="Wiley",
    hosts=("onlinelibrary.wiley.com", "doi.wiley.com"),
    article_url=article_url,
    pdf_url=pdf_url,
    fix_pdf_url=fix_pdf_url,
    blocks_automation=True,
    phrases=Phrases(
        # Cloudflare 확인 화면 문구는 COMMON에 있다
        not_subscribed=(
            "purchase instant access",
            "get access to the full version of this article",
        ),
    ),
)
