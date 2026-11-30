"""참고문헌과 문서의 식별 열쇠: DOI, arXiv ID(판 번호 없이), 정규화한 제목, 연도, 첫 저자 성."""
from __future__ import annotations

import re
import unicodedata

from ..core.document import Document, Reference

DOI = re.compile(r"\b(10\.\d{4,9}/[^\s,;\"<>\]\)*]+[^\s,;\"<>\]\).*_])", re.I)  # 끝의 **(Markdown 굵게)는 뺀다
ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)
_VERSION = re.compile(r"v\d+$")


def norm_title(text: str | None) -> str:
    """글자·숫자만 남기고 소문자, 빈칸 하나로(악센트는 벗김, 한글은 남김)."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = unicodedata.normalize("NFKC", t).lower()
    t = re.sub(r"\$[^$]*\$", " ", t)  # 수식
    t = re.sub(r"[^\w\s]|_", " ", t)
    return " ".join(t.split())


def norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip().lower()
    d = re.sub(r"^(?:https?://)?(?:dx\.)?doi\.org/", "", d)
    d = re.sub(r"^doi:\s*", "", d)
    return d.rstrip(".*_") or None


def norm_arxiv(aid: str | None) -> str | None:
    if not aid:
        return None
    a = aid.strip().lower()
    a = re.sub(r"^arxiv:\s*", "", a)
    return _VERSION.sub("", a) or None


def arxiv_from_doi(doi: str | None) -> str | None:
    m = ARXIV_DOI.match(doi or "")
    return norm_arxiv(m.group(1)) if m else None


def surname(author: str | None) -> str:
    """'K. He', 'He, Kaiming', 'Kaiming He' → 'he'."""
    if not author:
        return ""
    a = author.strip()
    if "," in a:
        last = a.split(",")[0]
    else:
        toks = [t for t in re.split(r"\s+", a) if t]
        toks = [t for t in toks if not re.fullmatch(r"[A-Z]\.?(?:-[A-Z]\.?)?", t)] or toks
        last = toks[-1] if toks else ""
        if len(toks) > 1 and re.fullmatch(r"[A-Z][A-Z.\-]{0,5}", last):  # 'Bang J-Y'
            last = toks[0]
    return norm_title(last).replace(" ", "")


def reference_keys(r: Reference) -> dict:
    """참고문헌 하나 → {doi, arxiv, title, norm_title, year, first_author, text_norm, source}.
    Crossref 처리기가 남긴 r.extra(doi, arxiv_id, resolved)를 먼저 쓴다."""
    from ..exporters.bibtex import parse

    f = parse(r)
    ex = r.extra or {}
    doi = norm_doi(ex.get("doi") or f.get("doi"))
    if doi is None:  # 출판사 PDF의 참고문헌은 DOI를 링크 주소로만 가진다: [J. Appl. Phys.](http://dx.doi.org/10.1063/…)
        m = DOI.search(r.text or "")
        doi = norm_doi(m.group(1)) if m else None
    arxiv = norm_arxiv(ex.get("arxiv_id") or f.get("eprint")) or arxiv_from_doi(doi)
    if arxiv is None:
        m = re.search(r"arXiv\s*(?:preprint\s*)?(?:arXiv)?:?\s*(\d{4}\.\d{4,5})", f.get("raw", ""), re.I)
        arxiv = norm_arxiv(m.group(1)) if m else None
    authors = f.get("authors") or []
    src = (ex.get("resolved") or {}).get("via") or ("text" if doi or arxiv else None)
    return {"doi": doi, "arxiv": arxiv, "title": f.get("title"), "norm_title": norm_title(f.get("title")),
            "year": f.get("year"), "first_author": surname(authors[0]) if authors and authors[0] != "others" else "",
            "text_norm": norm_title(f.get("raw")), "source": src}


def document_keys(doc: Document, title: str | None = None) -> dict:
    """문서의 식별 열쇠: arXiv ID(meta), DOI(앞 쪽 글에서), 정규화한 제목."""
    doi = None
    for b in doc.blocks[:60]:
        if b.page is not None and b.page > 2:
            break
        m = DOI.search(b.content or "")
        if m and b.type not in ("references",):
            doi = norm_doi(m.group(1))
            break
    doi = norm_doi((doc.meta.extra or {}).get("doi")) or doi
    t = doc.meta.title or title
    year = None
    m = re.search(r"\b(19|20)\d{2}\b", " ".join(b.content for b in doc.blocks[:15] if b.content))
    if m:
        year = m.group(0)
    return {"doi": doi, "arxiv": norm_arxiv(doc.meta.arxiv_id) or arxiv_from_doi(doi), "title": t,
            "norm_title": norm_title(t), "year": year,
            "first_author": surname(doc.meta.authors[0]) if doc.meta.authors else ""}


MIN_TITLE_SUBSTRING = 25  # 참고문헌 글 속 제목 찾기는 이만큼 긴 제목만(짧으면 우연히 맞는다)


def match(ref: dict, doc: dict) -> str | None:
    """참고문헌 열쇠가 문서를 가리키면 어떻게 맞았는지(doi|arxiv|title), 아니면 None."""
    if ref.get("doi") and doc.get("doi") and ref["doi"] == doc["doi"]:
        return "doi"
    if ref.get("arxiv") and doc.get("arxiv") and ref["arxiv"] == doc["arxiv"]:
        return "arxiv"
    nt = doc.get("norm_title") or ""
    if nt and len(nt) >= 12 and ref.get("norm_title") == nt:
        return "title"
    if nt and len(nt) >= MIN_TITLE_SUBSTRING and f" {nt} " in f" {ref.get('text_norm') or ''} ":
        return "title"
    return None
