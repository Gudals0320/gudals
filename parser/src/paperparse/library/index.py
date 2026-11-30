"""서재 색인(<home>/library.sqlite): 블록 전문 검색(FTS5), 문서·참고문헌 열쇠, 서재 안 인용 관계.

- 문서 기록(jobs.store의 document 사전)을 받아 그 폴더의 document.json을 읽고 블록마다 한 줄을 넣는다:
  heading(제목 경로 'A › B', 찾지는 않고 보여 주기만), text(꾸밈 없는 글: 문단·제목·캡션·각주·코드, 표는 칸 글, 수식은 LaTeX), 참고문헌은 type 'reference'.
- signature(document.json 크기·고친 때 + 기록의 updated)가 같으면 다시 넣지 않는다. sync(기록들)는 없는 문서를 빼고 바뀐 것만 넣는다.
- 인용: 참고문헌 열쇠(DOI, arXiv, 제목)가 서재의 다른 문서와 맞으면 cites(src → dst)에 넣는다. 문서가 바뀔 때마다 다시 잇는다.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

from ..core.document import FURNITURE, Document
from . import refs as R

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
  id TEXT PRIMARY KEY, title TEXT, slug TEXT, route TEXT, doi TEXT, arxiv TEXT, norm_title TEXT, year TEXT,
  first_author TEXT, signature TEXT, blocks INTEGER, refs INTEGER, created TEXT, updated TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
  heading UNINDEXED, text, doc UNINDEXED, block UNINDEXED, page UNINDEXED, type UNINDEXED, ref UNINDEXED,
  tokenize = "unicode61 remove_diacritics 2"
);
CREATE TABLE IF NOT EXISTS refs (
  doc TEXT NOT NULL, idx INTEGER NOT NULL, text TEXT, doi TEXT, arxiv TEXT, title TEXT, norm_title TEXT, text_norm TEXT,
  year TEXT, first_author TEXT, source TEXT, PRIMARY KEY (doc, idx)
);
CREATE TABLE IF NOT EXISTS cites (src TEXT NOT NULL, idx INTEGER NOT NULL, dst TEXT NOT NULL, via TEXT,
  PRIMARY KEY (src, idx, dst));
CREATE INDEX IF NOT EXISTS cites_dst ON cites(dst);
"""

TYPE_ALIASES = {"references": "reference", "refs": "reference", "figure": "caption", "captions": "caption",
                "equations": "equation", "math": "equation", "tables": "table", "headings": "heading", "text": "paragraph"}
SEARCH_TYPES = ("title", "heading", "paragraph", "equation", "table", "caption", "footnote", "code", "reference")
MARK_OPEN, MARK_CLOSE = "\x02", "\x03"


class SearchError(ValueError):
    code = "invalid_query"


def _plain(text: str) -> str:
    from ..exporters import _inline

    try:
        return " ".join(_inline.plain(_inline.parse(text)).split())
    except Exception:  # noqa: BLE001  글이 이상해도 색인은 한다
        return " ".join(text.split())


def _table_text(b) -> str:
    if b.cells:
        return " | ".join(" ".join(str(c.get("text", "")) for c in row) for row in b.cells)
    t = re.sub(r"<[^>]+>", " ", b.content or "")
    return " ".join(t.replace("|", " ").split())


def block_rows(doc: Document) -> list[tuple]:
    """Document → 색인 줄(heading, text, block, page, type, ref)."""
    rows = []
    stack: list[tuple[int, str]] = []
    ref_block = None
    for b in doc.blocks:
        if b.type in FURNITURE or b.type == "figure":
            continue
        page = b.spans[0].page if b.spans else b.page
        if b.type == "references":
            ref_block = (b.id, page)
            continue
        if b.type == "heading":
            lvl = b.level or 2
            stack = [(lv, t) for lv, t in stack if lv < lvl] + [(lvl, _plain(b.content))]
        path = " › ".join(t for _, t in stack)
        if b.type == "equation":
            text = b.content or ""
        elif b.type == "table":
            text = _table_text(b)
        else:
            text = _plain(b.content or "")
        if not text.strip():
            continue
        rows.append((path, text, b.id, page, b.type, None))
    for i, r in enumerate(doc.references):
        text = _plain(r.text)
        if text:
            rows.append(("References", text, ref_block[0] if ref_block else None,
                         r.page if r.page is not None else (ref_block[1] if ref_block else None), "reference", i))
    return rows


KEYS_VERSION = 2  # 열쇠 뽑는 규칙(refs.py)이 바뀌면 올린다: 모든 문서를 한 번 다시 색인한다


def _signature(rec: dict) -> str | None:
    p = Path(rec["out_dir"]) / "document.json"
    try:
        st = p.stat()
    except OSError:
        return None
    return f"k{KEYS_VERSION}:{st.st_size}:{st.st_mtime_ns}:{rec.get('updated') or ''}"


def fts_query(q: str) -> str:
    """사용자 검색어 → FTS5 식. 낱말마다 앞부분 맞춤(term*), 모두 AND. "따옴표"는 구절. -낱말은 뺌."""
    parts = []
    for m in re.finditer(r'(-?)"([^"]+)"|(-?)(\S+)', q):
        neg = m.group(1) or m.group(3)
        raw = m.group(2) if m.group(2) is not None else m.group(4)
        toks = re.findall(r"\w+", raw, flags=re.UNICODE)
        if not toks:
            continue
        phrase = '"' + " ".join(toks) + '"'
        if m.group(2) is None:
            phrase += "*"
        parts.append(("NOT " if neg else "") + phrase)
    pos = [p for p in parts if not p.startswith("NOT ")]
    if not pos:
        raise SearchError("검색어에 찾을 낱말이 없다")
    neg = [p for p in parts if p.startswith("NOT ")]
    return " AND ".join(pos) + "".join(" " + p for p in neg)


def _snippets(s: str) -> tuple[str, str]:
    import html

    plain = s.replace(MARK_OPEN, "").replace(MARK_CLOSE, "")
    esc = html.escape(s).replace(MARK_OPEN, "<mark>").replace(MARK_CLOSE, "</mark>")
    return plain, esc


class LibraryIndex:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=15)
        self.db.row_factory = sqlite3.Row
        with self._lock:
            from ..jobs.store import open_wal

            open_wal(self.db, SCHEMA)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    # 넣기·빼기 ---------------------------------------------------------------
    def index_record(self, rec: dict, *, relink: bool = True, force: bool = False) -> bool:
        """문서 기록 하나를 색인한다. 바뀐 것이 없으면 False."""
        sig = _signature(rec)
        if sig is None:
            self.remove(rec["id"], relink=relink)
            return False
        if not force:
            old = self._q("SELECT signature FROM docs WHERE id = ?", (rec["id"],))
            if old and old[0]["signature"] == sig:
                return False
        try:
            doc = Document.from_json((Path(rec["out_dir"]) / "document.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001  깨진 document.json: 제목만 남긴다
            doc = Document()
        rows = block_rows(doc)
        keys = R.document_keys(doc, rec.get("title"))
        rkeys = [R.reference_keys(r) for r in doc.references]
        with self._lock:
            self.db.execute("BEGIN")
            try:
                self.db.execute("DELETE FROM fts WHERE doc = ?", (rec["id"],))
                self.db.execute("DELETE FROM refs WHERE doc = ?", (rec["id"],))
                self.db.executemany("INSERT INTO fts (heading, text, doc, block, page, type, ref) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    [(h, t, rec["id"], b, p, ty, ref) for h, t, b, p, ty, ref in rows])
                self.db.executemany(
                    "INSERT INTO refs (doc, idx, text, doi, arxiv, title, norm_title, text_norm, year, first_author, source) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(rec["id"], i, r.text, k["doi"], k["arxiv"], k["title"], k["norm_title"], k["text_norm"], k["year"],
                      k["first_author"], k["source"]) for i, (r, k) in enumerate(zip(doc.references, rkeys))])
                self.db.execute(
                    "INSERT OR REPLACE INTO docs (id, title, slug, route, doi, arxiv, norm_title, year, first_author, signature, "
                    "blocks, refs, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (rec["id"], keys["title"] or rec.get("title") or rec.get("slug"), rec.get("slug"), rec.get("route"),
                     keys["doi"], keys["arxiv"], keys["norm_title"], keys["year"], keys["first_author"], sig, len(rows),
                     len(doc.references), rec.get("created"), rec.get("updated")))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        if relink:
            self.relink()
        return True

    def remove(self, did: str, *, relink: bool = True) -> None:
        with self._lock:
            for t, col in (("fts", "doc"), ("refs", "doc"), ("docs", "id")):
                self.db.execute(f"DELETE FROM {t} WHERE {col} = ?", (did,))
            self.db.execute("DELETE FROM cites WHERE src = ? OR dst = ?", (did, did))
        if relink:
            self.relink()

    def sync(self, records: list[dict]) -> dict:
        """문서 기록 전체와 맞춘다(앱을 켤 때 채우기). {"indexed": n, "removed": n, "total": n}."""
        ids = {r["id"] for r in records}
        gone = [r["id"] for r in self._q("SELECT id FROM docs") if r["id"] not in ids]
        for did in gone:
            self.remove(did, relink=False)
        n = 0
        for rec in records:
            try:
                n += self.index_record(rec, relink=False)
            except Exception:  # noqa: BLE001  문서 하나가 나머지를 막지 않게
                import traceback

                traceback.print_exc()
        self.relink()
        return {"indexed": n, "removed": len(gone), "total": len(records)}

    def relink(self) -> int:
        """참고문헌 → 서재 문서 인용 관계를 처음부터 다시 만든다. 이은 수."""
        docs = [dict(r) for r in self._q("SELECT id, doi, arxiv, norm_title FROM docs")]
        by_doi = {d["doi"]: d["id"] for d in docs if d["doi"]}
        by_arxiv = {d["arxiv"]: d["id"] for d in docs if d["arxiv"]}
        edges = []
        for r in self._q("SELECT doc, idx, doi, arxiv, norm_title, text_norm FROM refs"):
            r = dict(r)
            hit = None
            if r["doi"] and r["doi"] in by_doi:
                hit = (by_doi[r["doi"]], "doi")
            elif r["arxiv"] and r["arxiv"] in by_arxiv:
                hit = (by_arxiv[r["arxiv"]], "arxiv")
            else:
                for d in docs:
                    if d["id"] != r["doc"] and R.match({"norm_title": r["norm_title"], "text_norm": r["text_norm"]}, d):
                        hit = (d["id"], "title")
                        break
            if hit and hit[0] != r["doc"]:
                edges.append((r["doc"], r["idx"], hit[0], hit[1]))
        with self._lock:
            self.db.execute("BEGIN")
            self.db.execute("DELETE FROM cites")
            self.db.executemany("INSERT OR IGNORE INTO cites (src, idx, dst, via) VALUES (?, ?, ?, ?)", edges)
            self.db.execute("COMMIT")
        return len(edges)

    # 읽기 -------------------------------------------------------------------
    def stats(self) -> dict:
        r = self._q("SELECT (SELECT COUNT(*) FROM docs) AS docs, (SELECT COUNT(*) FROM fts) AS rows, "
                    "(SELECT COUNT(*) FROM refs) AS refs, (SELECT COUNT(*) FROM cites) AS cites")[0]
        return dict(r)

    def search(self, q: str, *, doc: str | None = None, types: str | list[str] | None = None, limit: int = 50,
               offset: int = 0) -> dict:
        """전문 검색. hits: doc, title, block, page, type, heading, ref, snippet(꾸밈 없는 글), snippet_html(<mark>), score."""
        expr = fts_query(q or "")
        where, args = ["fts MATCH ?"], [expr]
        if doc:
            where.append("fts.doc = ?")
            args.append(doc)
        tl = [t.strip() for t in (types.split(",") if isinstance(types, str) else (types or [])) if t.strip()]
        tl = [TYPE_ALIASES.get(t, t) for t in tl]
        bad = [t for t in tl if t not in SEARCH_TYPES]
        if bad:
            raise SearchError(f"type은 {', '.join(SEARCH_TYPES)} 중에서: {', '.join(bad)}")
        if tl:
            where.append(f"fts.type IN ({','.join('?' * len(tl))})")
            args += tl
        w = " AND ".join(where)
        limit = max(1, min(int(limit), 500))
        try:
            total = self._q(f"SELECT COUNT(*) FROM fts WHERE {w}", tuple(args))[0][0]
            rows = self._q(
                f"SELECT fts.doc AS doc, fts.block AS block, fts.page AS page, fts.type AS type, fts.heading AS heading, "
                f"fts.ref AS ref, snippet(fts, 1, '{MARK_OPEN}', '{MARK_CLOSE}', '…', 18) AS snip, "
                f"bm25(fts) AS score, docs.title AS title, docs.slug AS slug "
                f"FROM fts LEFT JOIN docs ON docs.id = fts.doc WHERE {w} ORDER BY score LIMIT ? OFFSET ?",
                tuple(args) + (limit, max(0, int(offset))))
        except sqlite3.OperationalError as e:
            raise SearchError(f"검색어를 읽을 수 없다: {e}") from None
        hits = []
        for r in rows:
            plain, html_ = _snippets(r["snip"] or "")
            hits.append({"doc": r["doc"], "title": r["title"], "slug": r["slug"], "block": r["block"],
                         "page": int(r["page"]) if r["page"] not in (None, "") else None, "type": r["type"],
                         "heading": r["heading"] or "", "ref": r["ref"], "snippet": plain, "snippet_html": html_,
                         "score": round(-float(r["score"]), 4)})
        docs: dict[str, int] = {}
        for r in self._q(f"SELECT fts.doc AS doc, COUNT(*) AS n FROM fts WHERE {w} GROUP BY fts.doc", tuple(args)):
            docs[r["doc"]] = r["n"]
        return {"query": q, "expr": expr, "total": total, "limit": limit, "offset": offset, "hits": hits,
                "docs": docs}

    def doc_keys(self, did: str) -> dict | None:
        r = self._q("SELECT * FROM docs WHERE id = ?", (did,))
        return dict(r[0]) if r else None

    def citations(self, did: str) -> dict:
        """서재 안에서 이 문서가 인용한 문서(cites)와 이 문서를 인용한 문서(cited_by)."""
        cites = [dict(r) for r in self._q(
            "SELECT c.dst AS doc, c.idx AS ref, c.via AS via, d.title AS title, r.text AS ref_text "
            "FROM cites c JOIN docs d ON d.id = c.dst LEFT JOIN refs r ON r.doc = c.src AND r.idx = c.idx "
            "WHERE c.src = ? ORDER BY c.idx", (did,))]
        cited_by = [dict(r) for r in self._q(
            "SELECT c.src AS doc, c.idx AS ref, c.via AS via, d.title AS title, r.text AS ref_text "
            "FROM cites c JOIN docs d ON d.id = c.src LEFT JOIN refs r ON r.doc = c.src AND r.idx = c.idx "
            "WHERE c.dst = ? ORDER BY d.title", (did,))]
        refs = [dict(r) for r in self._q("SELECT idx, doi, arxiv, source FROM refs WHERE doc = ? AND "
                                         "(doi IS NOT NULL OR arxiv IS NOT NULL) ORDER BY idx", (did,))]
        return {"doc": did, "keys": self.doc_keys(did), "cites": cites, "cited_by": cited_by, "identified_refs": refs}

    def graph(self) -> dict:
        nodes = [dict(r) for r in self._q(
            "SELECT d.id, d.title, d.route, d.year, d.refs AS references_count, "
            "(SELECT COUNT(DISTINCT dst) FROM cites WHERE src = d.id) AS cites, "
            "(SELECT COUNT(DISTINCT src) FROM cites WHERE dst = d.id) AS cited_by FROM docs d ORDER BY d.title")]
        edges = [dict(r) for r in self._q(
            "SELECT src AS source, dst AS target, MIN(via) AS via, COUNT(*) AS refs FROM cites GROUP BY src, dst")]
        return {"nodes": nodes, "edges": edges}
