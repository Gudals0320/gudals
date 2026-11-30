"""DOI 정규화와 Crossref 조회."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote, unquote

import httpx

from .fetch.http import HttpClient
from .pipeline import Paper, StageVerdict
from .verdict import Code

log = logging.getLogger(__name__)

CROSSREF_WORKS = "https://api.crossref.org/works/"

# 10.<등록자>[.<하위>]/<접미사>
_DOI = re.compile(r"^10\.\d{4,9}(?:\.\d+)*/\S+$")
_PREFIX = re.compile(r"^(?:https?://(?:www\.|dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)


def normalize_doi(text: str) -> str | None:
    """입력을 표준 DOI(소문자)로 정리한다. DOI 꼴이 아니면 None."""
    s = unquote(text.strip())
    s = _PREFIX.sub("", s).strip().rstrip(".")
    if not _DOI.match(s):
        return None
    return s.lower()  # DOI는 대소문자를 가리지 않는다


def _first(value: Any) -> str | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if not isinstance(value, str):
        return None
    return " ".join(value.split()) or None


def parse_work(doi: str, data: Any) -> Paper:
    """Crossref /works 응답에서 Paper를 만든다."""
    msg = data.get("message") if isinstance(data, dict) else None
    if not isinstance(msg, dict):
        raise ValueError("Crossref 응답에 message가 없음")
    resource = msg.get("resource")
    primary = resource.get("primary") if isinstance(resource, dict) else None
    url = primary.get("URL") if isinstance(primary, dict) else None
    return Paper(
        doi=doi,
        publisher=_first(msg.get("publisher")),
        journal=_first(msg.get("container-title")),
        title=_first(msg.get("title")),
        url=_first(url) or _first(msg.get("URL")),
    )


class CrossrefResolver:
    """Resolver: DOI → Paper. Crossref에는 이메일을 보내지 않는다."""

    def __init__(self, client: HttpClient) -> None:
        self.client = client

    def __call__(self, doi: str) -> Paper:
        norm = normalize_doi(doi)
        if norm is None:
            raise StageVerdict(Code.NOT_FOUND, f"DOI 꼴이 아님: {doi.strip()}")
        url = CROSSREF_WORKS + quote(norm, safe="/")
        try:
            resp = self.client.get(url)
        except httpx.HTTPError as e:
            log.debug("Crossref 요청 실패", exc_info=True)
            reason = f"Crossref 조회 실패: 네트워크 오류({type(e).__name__})"
            raise StageVerdict(Code.ERROR, reason) from e
        if resp.status_code == 404:
            raise StageVerdict(Code.NOT_FOUND, f"Crossref에 없는 DOI: {norm}")
        if resp.status_code != 200:
            raise StageVerdict(Code.ERROR, f"Crossref 조회 실패: HTTP {resp.status_code}")
        try:
            return parse_work(norm, resp.json())
        except ValueError as e:
            log.debug("Crossref 응답을 읽지 못함", exc_info=True)
            raise StageVerdict(Code.ERROR, f"Crossref 응답을 읽지 못함: {e}") from e
