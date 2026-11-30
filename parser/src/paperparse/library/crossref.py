"""Crossref로 참고문헌의 DOI(와 arXiv ID)를 찾는다. 네트워크를 쓰므로 앱 설정 '네트워크 조회'(network_lookups)가 켜졌을 때만.

- 조회: GET https://api.crossref.org/works?query.bibliographic=<참고문헌 글>&rows=5 (일반 User-Agent, 개인 정보 없음).
- 캐시: <home>/cache/crossref/<sha1>.json(같은 글은 다시 묻지 않는다). 요청 사이 간격 MIN_INTERVAL초(프로세스 안 공용).
- 검증: 후보 제목이 참고문헌 제목과 거의 같고(정규화 후 유사도 ≥ TITLE_MIN, 또는 참고문헌 글 속에 그대로 있음),
  연도가 있으면 ±1년, 첫 저자 성이 있으면 후보 저자 중 첫째와 같아야 받는다. arXiv DOI(10.48550/arXiv.…)면 arXiv ID도.
  제목 없는 물리학식 참고문헌('M. H. Lee, …, J. Appl. Phys. 101, 033305 (2007).')은 연도가 같고 첫 저자 성이 같고
  후보의 권(volume)과 첫 쪽(또는 논문 번호)이 참고문헌 글의 숫자로 그대로 있을 때만 받는다.
- 쓰는 곳: 처리기 crossref(processors/crossref.py, Reference.extra에 doi·arxiv_id·resolved를 남김) →
  bibtex 출력기가 references.bib/json에 넣는다. bibtex.ENRICHERS(또는 export(enrich=))에는 enricher(client)를 넣는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from ..core.document import Document, Reference
from ..home import home as _home
from . import refs as R

API = "https://api.crossref.org/works"
USER_AGENT = "paperparse/0.1 (local document converter)"
MIN_INTERVAL = 1.0
TITLE_MIN = 0.9
_rate = threading.Lock()
_last = [0.0]


class LookupError_(RuntimeError):
    """조회가 네트워크·서버 문제로 실패했다(다음 항목도 실패할 것이므로 멈춘다)."""


def default_cache() -> Path:
    return _home() / "cache" / "crossref"


def _http_get(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Client:
    """Crossref 클라이언트. fetch(url) -> dict를 바꿔 끼우면 시험에서 네트워크 없이 쓴다."""

    def __init__(self, cache: Path | None = None, *, fetch: Callable[[str], dict] | None = None,
                 interval: float = MIN_INTERVAL, rows: int = 5):
        self.cache = Path(cache) if cache else default_cache()
        self.fetch = fetch or _http_get
        self.interval, self.rows = interval, rows
        self.requests = 0  # 실제로 보낸 요청 수(캐시 제외)

    def _cached(self, key: str, url: str) -> dict:
        p = self.cache / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                pass
        with _rate:
            wait = _last[0] + self.interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                data = self.fetch(url)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    data = {"status": "not_found", "message": {"items": []}}
                else:
                    raise LookupError_(f"Crossref HTTP {e.code}") from None
            except (urllib.error.URLError, OSError, ValueError) as e:
                raise LookupError_(f"Crossref에 닿지 못했다: {e}") from None
            finally:
                _last[0] = time.monotonic()
            self.requests += 1
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def search(self, text: str) -> list[dict]:
        q = " ".join(text.split())[:400]
        url = f"{API}?" + urllib.parse.urlencode({"query.bibliographic": q, "rows": self.rows,
                                                   "select": "DOI,title,author,issued,type,container-title,volume,"
                                                             "page,article-number"})
        data = self._cached("q2:" + q, url)  # q2: 권·쪽을 함께 받는 판(예전 캐시는 다시 묻는다)
        return list((data.get("message") or {}).get("items") or [])


def _year(item: dict) -> int | None:
    for k in ("issued", "published-print", "published-online", "created"):
        parts = ((item.get(k) or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            return int(parts[0])
    return None


def verify(fields: dict, item: dict) -> float | None:
    """후보 하나가 참고문헌과 맞으면 제목 유사도(0–1), 아니면 None."""
    cand = R.norm_title(((item.get("title") or [""])[0]) or "")
    if len(cand) < 8:
        return None
    mine = R.norm_title(fields.get("title"))
    raw = R.norm_title(fields.get("raw"))
    if mine:
        sim = SequenceMatcher(None, mine, cand).ratio()
        if sim < TITLE_MIN and not (len(cand) >= 20 and f" {cand} " in f" {raw} "):
            return None
        sim = max(sim, 0.95 if f" {cand} " in f" {raw} " else 0)
    elif len(cand) >= 20 and f" {cand} " in f" {raw} ":
        sim = 0.95
    else:
        return _verify_by_numbers(fields, item)
    y, cy = fields.get("year"), _year(item)
    if y and cy and abs(int(str(y)[:4]) - cy) > 1:
        return None
    authors = [a for a in (fields.get("authors") or []) if a != "others"]
    cauth = [R.surname(a.get("family") or a.get("name") or "") for a in (item.get("author") or [])]
    cauth = [a for a in cauth if a]
    if authors and cauth:
        first = R.surname(authors[0])
        if first and first not in cauth[:2] and not any(first in a or a in first for a in cauth[:1]):
            return None
    return round(min(sim, 1.0), 3)


def _verify_by_numbers(fields: dict, item: dict) -> float | None:
    """제목 없는 참고문헌: 연도 같음 + 첫 저자 성 같음 + 후보의 권과 첫 쪽(논문 번호)이 글 속 숫자로 있음."""
    y, cy = fields.get("year"), _year(item)
    if not (y and cy and int(str(y)[:4]) == cy):
        return None
    vol = str(item.get("volume") or "").strip()
    page = str(item.get("page") or item.get("article-number") or "").split("-")[0].strip()
    nums = set(re.findall(r"\d+", fields.get("raw") or ""))
    if not (vol and page and vol in nums and page in nums):
        return None
    authors = [a for a in (fields.get("authors") or []) if a != "others"]
    cauth = [R.surname(a.get("family") or a.get("name") or "") for a in (item.get("author") or [])]
    first = R.surname(authors[0]) if authors else ""
    if not (first and cauth and cauth[0] and (first == cauth[0] or first in cauth[0] or cauth[0] in first)):
        return None
    return 0.9


def resolve(fields: dict, client: Client) -> dict | None:
    """bibtex.parse 꼴 필드 → {"doi", "arxiv_id"?, "title", "year", "score", "via": "crossref"} 또는 None."""
    text = fields.get("raw") or ""
    if len(text) < 20:
        return None
    best = None
    for item in client.search(text):
        s = verify(fields, item)
        if s is not None and (best is None or s > best[0]):
            best = (s, item)
    if best is None:
        return None
    s, item = best
    doi = R.norm_doi(item.get("DOI"))
    out = {"doi": doi, "title": (item.get("title") or [""])[0], "year": _year(item), "score": s, "via": "crossref"}
    aid = R.arxiv_from_doi(doi)
    if aid:
        out["arxiv_id"] = aid
    return out


def resolve_references(doc: Document, client: Client, *, progress: Callable[[int, int], None] | None = None,
                       redo: bool = False) -> dict:
    """문서의 참고문헌마다 DOI를 찾아 Reference.extra(doi, arxiv_id, resolved)에 남긴다.
    글에 DOI·arXiv가 이미 있으면 조회하지 않고 via 'text'. 결과 {"resolved", "text", "unresolved", "requests", "error"?}."""
    from ..exporters.bibtex import parse

    stats = {"resolved": 0, "text": 0, "unresolved": 0, "requests": 0}
    before = client.requests
    n = len(doc.references)
    for i, r in enumerate(doc.references, 1):
        if progress:
            progress(i, n)
        ex = r.extra
        if not redo and (ex.get("resolved") or {}).get("via"):
            stats["resolved" if ex["resolved"]["via"] == "crossref" else "text"] += 1
            continue
        f = parse(r)
        if f.get("doi") or f.get("eprint"):
            ex["resolved"] = {"via": "text"}
            if f.get("doi"):
                ex["doi"] = R.norm_doi(f["doi"])
            if f.get("eprint"):
                ex["arxiv_id"] = R.norm_arxiv(f["eprint"])
            stats["text"] += 1
            continue
        try:
            got = resolve(f, client)
        except LookupError_ as e:
            stats["error"] = str(e)
            break
        if got:
            ex["doi"] = got["doi"]
            if got.get("arxiv_id"):
                ex["arxiv_id"] = got["arxiv_id"]
            ex["resolved"] = {k: got[k] for k in ("via", "score", "title", "year") if got.get(k) is not None}
            stats["resolved"] += 1
        else:
            ex["resolved"] = {"via": None}
            stats["unresolved"] += 1
    stats["requests"] = client.requests - before
    return stats


def enricher(client: Client | None = None) -> Callable[[dict, Reference], dict]:
    """bibtex.ENRICHERS용: 항목에 DOI가 없으면 Crossref로 찾아 doi(·eprint)와 doi_source를 채운다."""
    client = client or Client()

    def enrich(entry: dict, ref: Reference) -> dict:
        if entry.get("doi"):
            entry.setdefault("doi_source", "text")
            return entry
        try:
            got = resolve(entry, client)
        except LookupError_:
            return entry
        if got:
            entry["doi"], entry["doi_source"] = got["doi"], "crossref"
            entry["crossref_score"] = got["score"]
            if got.get("arxiv_id") and not entry.get("eprint"):
                entry["eprint"], entry["archiveprefix"] = got["arxiv_id"], "arXiv"
        return entry

    return enrich


def resolve_document(out_dir: Path, client: Client | None = None, *, redo: bool = False) -> dict:
    """서재 문서 폴더의 document.json 참고문헌을 조회해 다시 쓰고, references.bib/json이 있으면 다시 만든다."""
    from ..exporters import bibtex

    out_dir = Path(out_dir)
    p = out_dir / "document.json"
    doc = Document.from_json(p.read_text(encoding="utf-8"))
    stats = resolve_references(doc, client or Client(), redo=redo)
    p.write_text(doc.to_json(), encoding="utf-8")
    if (out_dir / "references.bib").exists() or (out_dir / "references.json").exists():
        bibtex.export(doc, out_dir)
    return stats
