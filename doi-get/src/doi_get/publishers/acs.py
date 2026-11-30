"""ACS(pubs.acs.org)."""

from __future__ import annotations

import html
import re
from urllib.parse import unquote, urljoin, urlsplit

from ..fetch.browser import PageSnapshot
from . import Phrases, Publisher

ACS = "https://pubs.acs.org/doi/"

# /doi/10.1021/x, /doi/abs/…, /doi/full/…, /doi/pdf/…
_DOI_PATH = re.compile(r"/doi/(?:[a-z]+/)?(10\.\d{4,9}/[^?#]+)", re.IGNORECASE)
_META_DOI = re.compile(r'<meta\s+name="citation_doi"\s+content="([^"]+)"', re.IGNORECASE)
# 새 논문 페이지(/<저널>/article/…)의 PDF 단추: /<저널>/article-pdf/…/<파일>.pdf
_ARTICLE_PDF_HREF = re.compile(r'href="([^"]*/article-pdf/[^"]+)"', re.IGNORECASE)


def doi_of(url: str) -> str | None:
    m = _DOI_PATH.search(unquote(urlsplit(url).path))
    return m[1] if m else None


def article_url(url: str) -> str | None:
    """http, /doi/abs/ 꼴 → https://pubs.acs.org/doi/<DOI>(redirector가 받는 꼴)."""
    doi = doi_of(url)
    return ACS + doi if doi else None


def pdf_url(page: PageSnapshot) -> str | None:
    """citation_pdf_url이 없을 때: PDF 단추의 href, 없으면 /doi/pdf/<DOI>."""
    if m := _ARTICLE_PDF_HREF.search(page.html):
        return urljoin(page.url, html.unescape(m[1]))
    doi = doi_of(page.url)
    if doi is None and (m := _META_DOI.search(page.html)):
        doi = html.unescape(m[1]).strip()
    return f"{ACS}pdf/{doi}" if doi else None


PUBLISHER = Publisher(
    name="ACS",
    hosts=("pubs.acs.org",),
    article_url=article_url,
    pdf_url=pdf_url,
    blocks_automation=True,
    phrases=Phrases(
        # Cloudflare 확인 화면 문구는 COMMON에 있다
        not_subscribed=(
            "purchase options",
            "log in to access",
            "rent this article",
        ),
    ),
)
