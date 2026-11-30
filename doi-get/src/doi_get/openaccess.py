"""Unpaywall로 공개 PDF 주소 찾기(실패해도 흐름을 멈추지 않고 None), 공개 PDF 받기."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from .fetch.browser import MAX_PDF_BYTES, PdfProbe, too_big
from .fetch.http import HttpClient
from .judge import is_pdf
from .pipeline import NotPdf, Paper
from .redact import register_secret

log = logging.getLogger(__name__)

UNPAYWALL_V2 = "https://api.unpaywall.org/v2/"
HEAD_BYTES = 1_024  # PDF인지 보는 앞부분


def _pdf_of(location: Any) -> str | None:
    if isinstance(location, dict):
        url = location.get("url_for_pdf")
        if isinstance(url, str) and url.strip():
            return url.strip()
    return None


def pick_pdf_url(data: Any) -> str | None:
    """best_oa_location.url_for_pdf, 없으면 oa_locations에서 url_for_pdf가 있는 첫 항목."""
    if not isinstance(data, dict):
        return None
    if url := _pdf_of(data.get("best_oa_location")):
        return url
    locations = data.get("oa_locations")
    for loc in locations if isinstance(locations, list) else ():
        if url := _pdf_of(loc):
            return url
    return None


class UnpaywallFinder:
    """OpenAccessFinder: Paper → 공개 PDF 주소 또는 None."""

    def __init__(self, client: HttpClient, email: str | None) -> None:
        self.client = client
        self.email = email
        register_secret(email)  # 이메일은 로그에 남기지 않는다

    def __call__(self, paper: Paper) -> str | None:
        if not self.email:
            log.debug("Unpaywall 이메일 설정(unpaywall_email)이 없어 오픈 액세스 확인을 건너뜀")
            return None
        url = UNPAYWALL_V2 + quote(paper.doi, safe="/")
        try:
            resp = self.client.get(url, params={"email": self.email})
        except httpx.HTTPError as e:
            log.warning("Unpaywall 요청 실패(%s): 오픈 액세스 확인을 건너뜀", type(e).__name__)
            return None
        if resp.status_code == 404:
            log.warning("Unpaywall에 없는 DOI: 오픈 액세스 확인을 건너뜀")
            return None
        if resp.status_code != 200:
            log.warning("Unpaywall 응답 HTTP %s: 오픈 액세스 확인을 건너뜀", resp.status_code)
            return None
        try:
            data = resp.json()
        except ValueError:
            log.warning("Unpaywall 응답을 읽지 못함: 오픈 액세스 확인을 건너뜀")
            return None
        pdf = pick_pdf_url(data)
        log.debug("Unpaywall: %s", f"공개 PDF {pdf}" if pdf else "공개 PDF 없음")
        return pdf


class OpenPdfDownloader:
    """PdfDownloader: 공개 PDF 주소를 HTTP로 받는다(요청 하나로 판정과 저장).

    Content-Type이 application/pdf이고 내용이 %PDF로 시작해야 PDF로 보고 끝까지 받는다.
    아니면(HTML 안내 페이지, 403 등) 앞부분만 보고 끊고 NotPdf를 낸다.
    """

    def __init__(self, client: HttpClient, *, max_bytes: int = MAX_PDF_BYTES) -> None:
        self.client = client
        self.max_bytes = max_bytes

    def __call__(self, url: str) -> bytes:
        try:
            with self.client.stream("GET", url, follow_redirects=True) as resp:
                chunks = resp.iter_bytes()
                first = b""
                for chunk in chunks:
                    first += chunk
                    if len(first) >= HEAD_BYTES:
                        break
                ctype = resp.headers.get("content-type")
                probe = PdfProbe(
                    url=str(resp.url),
                    status=resp.status_code,
                    content_type=ctype,
                    head=first[:HEAD_BYTES],
                )
                if not is_pdf(probe):
                    raise NotPdf(f"HTTP {resp.status_code}, {ctype or 'Content-Type 없음'}")
                body = bytearray(first)
                for chunk in chunks:
                    body += chunk
                    if len(body) > self.max_bytes:
                        raise NotPdf(too_big(len(body)))
        except httpx.HTTPError as e:
            raise NotPdf(f"요청 실패({type(e).__name__})") from None
        log.debug("공개 PDF %d바이트를 받았습니다", len(body))
        return bytes(body)
