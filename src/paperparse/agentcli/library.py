"""The shared library (<PAPERPARSE_HOME>: paperparse.sqlite + docs/<id>/) as parse-cli sees it.

- input keys: sha256:<hex> (file content), tree:<hex> (LaTeX folder), arxiv:<id>; doc:<id> marks a scanned document.
  Documents the app made are scanned once (source/original.*, source/mineru.zip) so the CLI finds them too.
- resolve a doc reference (doc id, arXiv id, file path, slug), add missing formats from document.json (no GPU),
  copy results out (-o), and summarize how far to trust a result.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from .contract import CliError

ALIASES = {
    "md": "markdown", "markdown": "markdown", "tex": "latex", "latex": "latex", "typ": "typst", "typst": "typst",
    "html": "html", "docx": "docx", "word": "docx", "chunks": "json_chunks", "json_chunks": "json_chunks",
    "jsonl": "json_chunks", "bib": "bibtex", "bibtex": "bibtex", "assets": "assets", "json": "document_json",
    "document_json": "document_json",
}
SHORT = {"markdown": "md", "latex": "tex", "typst": "typ", "html": "html", "docx": "docx", "json_chunks": "chunks",
         "bibtex": "bib", "assets": "assets", "document_json": "json"}
ORDER = ("markdown", "document_json", "latex", "typst", "html", "docx", "json_chunks", "assets", "bibtex")
BASE = ("markdown", "document_json")  # always made: paper.md for reading, document.json for adding formats later
MARKER = ".paperparse"  # same marker as watch folders: a folder parse-cli may overwrite
WEAK = 0.6  # page text-layer agreement below this: verdict check (the MinerU route re-checks such pages itself)
SOFT = 0.8  # WEAK..SOFT: listed as soft_pages, verdict unchanged (usually figure labels / math in the text layer)


def parse_formats(spec: str | None) -> list[str]:
    """'md,tex' / 'all' -> exporter names (base formats included, stable order)."""
    from ..core.registry import names

    want = set(BASE)
    for raw in (spec or "md").split(","):
        f = raw.strip().lower()
        if not f:
            continue
        if f == "all":
            want |= set(names("exporter"))
            continue
        if f not in ALIASES:
            raise CliError("unknown_component", f"Unknown format {raw.strip()!r}",
                           hint="Use md, tex, typ, html, docx, chunks, bib, assets, json or all "
                                "(see 'parse-cli formats').", format=raw.strip())
        want.add(ALIASES[f])
    rank = {n: i for i, n in enumerate(ORDER)}
    return sorted(want, key=lambda n: (rank.get(n, 99), n))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in Path(root).rglob("*") if x.is_file()):
        h.update(p.relative_to(root).as_posix().encode("utf-8") + b"\0" + sha256_file(p).encode() + b"\n")
    return h.hexdigest()


def same_path(a: str | Path, b: str | Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return False


def main_output(fmt: str) -> str:
    from ..core.registry import exporter_info

    return (exporter_info(fmt)[0]["outputs"] or [fmt])[0]


class Library:
    def __init__(self, home: Path):
        from ..jobs.store import Store

        from ..jobs.runner import migrate_notes

        self.home = Path(home).resolve()
        self.store = Store(self.home / "paperparse.sqlite")
        migrate_notes(self.store, self.home)  # 예전 판이 경고로 적은 알림을 notes로(한 번만, 표시 파일로 건너뜀)

    def close(self) -> None:
        self.store.close()

    # documents --------------------------------------------------------------
    def doc(self, did: str) -> dict | None:
        rec = self.store.get_document(did)
        return rec if rec and Path(rec["out_dir"]).is_dir() else None

    def docs(self, limit: int = 1000) -> list[dict]:
        return [r for r in self.store.list_documents(limit=limit) if Path(r["out_dir"]).is_dir()]

    @staticmethod
    def source_keys(rec: dict) -> list[str]:
        """Keys a document can be found by: its arXiv id and the sha256 of every stored source file
        (source/original.<ext>, source/original.pdf, source/mineru.zip)."""
        keys = [f"doc:{rec['id']}"]
        src = rec.get("source") or {}
        if src.get("arxiv_id"):
            keys.append(f"arxiv:{src['arxiv_id']}")
        sdir = Path(rec["out_dir"]) / "source"
        for p in sorted(sdir.glob("original*")) + [sdir / "mineru.zip"]:
            if p.is_file():
                try:
                    keys.append("sha256:" + sha256_file(p))
                except OSError:
                    pass
        return keys

    def backfill_keys(self) -> int:
        """Give keys to documents the CLI has not scanned yet (made by the app, a watch folder, or older versions)."""
        scanned = self.store.keyed_docs()
        n = 0
        for rec in self.store.list_documents(limit=100000):
            if rec["id"] not in scanned:
                self.store.add_doc_keys(rec["id"], self.source_keys(rec))
                n += 1
        return n

    def add_keys(self, did: str, keys: list[str]) -> None:
        """Keys for a document parse-cli just made: the input's key plus everything source_keys finds."""
        rec = self.doc(did)
        self.store.add_doc_keys(did, [*keys, *(self.source_keys(rec) if rec else [f"doc:{did}"])])

    def find(self, key: str) -> dict | None:
        """The newest live document for an input key. 'arxiv:2401.00001' (no version) also finds any version."""
        ids = self.store.docs_for_key(key)
        if key.startswith("arxiv:") and not re.search(r"vd+$", key):
            ids += self.store.docs_for_key(key + "v", prefix=True)
        recs = [r for r in (self.doc(i) for i in dict.fromkeys(ids)) if r]
        recs.sort(key=lambda r: r.get("updated") or r.get("created") or "", reverse=True)
        return recs[0] if recs else None

    def resolve(self, ref: str) -> dict:
        """A doc reference: doc id, arXiv id/URL, file path (by content), or a unique slug/title fragment."""
        from ..arxiv import parse_id

        rec = self.doc(ref)
        if rec:
            return rec
        self.backfill_keys()
        p = Path(ref)
        if p.exists():
            key = ("tree:" + tree_hash(p)) if p.is_dir() else ("sha256:" + sha256_file(p))
            rec = self.find(key)
            if rec:
                return rec
            raise CliError("doc_not_found", f"This file is not in the library yet: {ref}",
                           hint=f"Convert it first: parse-cli read \"{ref}\"  (or parse-cli convert \"{ref}\")")
        aid = parse_id(ref)
        if aid:
            rec = self.find(f"arxiv:{aid}")
            if rec:
                return rec
            raise CliError("doc_not_found", f"arXiv {aid} is not in the library yet",
                           hint=f"Convert it first: parse-cli read {aid}")
        low = ref.lower()
        docs = self.docs()
        hits = [r for r in docs if r["slug"].lower() == low] or \
               [r for r in docs if low in r["slug"].lower() or low in (r.get("title") or "").lower()]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise CliError("doc_not_found", f"{len(hits)} documents match {ref!r}",
                           hint="Use a doc id: " + ", ".join(f"{r['id']} ({(r.get('title') or r['slug'])[:50]})"
                                                             for r in hits[:8]))
        raise CliError("doc_not_found", f"No document {ref!r} in the library")

    # formats ----------------------------------------------------------------
    def missing_formats(self, rec: dict, formats: list[str]) -> list[str]:
        d = Path(rec["out_dir"])
        outs = rec.get("outputs") or {}
        miss = []
        for f in formats:
            v = outs.get(main_output(f))
            if not v or not (d / v).exists():
                miss.append(f)
        return miss

    def add_formats(self, rec: dict, formats: list[str], *, export_options: dict | None = None) -> dict:
        """Run exporters on the stored document.json (no GPU, no network) and update the record."""
        from .. import pipeline
        from ..core.context import Context
        from ..core.document import Document

        d = Path(rec["out_dir"])
        dj = d / "document.json"
        if not dj.exists():
            raise CliError("format_not_ready", f"{rec['id']} has no document.json, so formats cannot be added",
                           hint=f"Re-convert it: parse-cli convert {rec['id']} --force --to {','.join(SHORT.get(f, f) for f in formats)}")
        doc = Document.from_json(dj.read_text(encoding="utf-8"))
        pdf = d / "source" / "original.pdf"
        opts = pipeline.Options(formats=tuple(formats), export_options=export_options).validate()
        outs = pipeline.export(doc, d, Context(slug=rec["slug"], pdf=pdf if pdf.exists() else None), opts)
        merged = dict(rec.get("outputs") or {})
        for k, v in outs.items():
            merged[k] = _rel(v, d)
        rec = dict(rec, outputs=merged)
        return self.store.put_document(rec)

    # outputs ----------------------------------------------------------------
    def files(self, rec: dict, *, source: bool = False) -> list[dict]:
        d = Path(rec["out_dir"])
        out = []
        for p in sorted(d.rglob("*")):
            if p.is_file():
                rel = p.relative_to(d).as_posix()
                if source or not rel.startswith("source/"):
                    out.append({"path": rel, "size": p.stat().st_size, "abs": str(p)})
        return out

    def copy_out(self, rec: dict, outdir: Path) -> Path:
        """Copy the results (not source/) to <outdir>/<slug>/. Never writes into a folder parse-cli did not create."""
        outdir = Path(outdir).resolve()
        base = outdir / rec["slug"]
        dest = None
        for cand in [base] + [outdir / f"{rec['slug']}.paperparse"] + [outdir / f"{rec['slug']}.paperparse-{n}" for n in range(2, 50)]:
            if not cand.exists() or (cand / MARKER).exists():
                dest = cand
                break
        if dest is None:
            raise CliError("output_conflict", f"Folders named {rec['slug']}* in {outdir} were not made by parse-cli")
        if dest.exists():
            shutil.rmtree(dest)
        src = Path(rec["out_dir"])
        shutil.copytree(src, dest, ignore=lambda d, names: ["source"] if same_path(d, src) else [])
        (dest / MARKER).write_text(json.dumps({"doc": rec["id"], "library": str(self.home)}), encoding="utf-8")
        return dest

    def mineru_rate(self, last: int = 30) -> tuple[float | None, int]:
        """(median seconds per page of this library's recent MinerU conversions incl. model load share, samples)."""
        rates = []
        for rec in self.store.list_documents(limit=400):
            if rec.get("route") != "mineru" or not rec.get("pages"):
                continue
            m = self.meta(rec)
            t = m.get("timings")
            if isinstance(t, dict):  # GPU time only: the MinerU batch share plus re-checks (no Crossref, no I/O)
                if not t.get("mineru"):
                    continue  # rebuilt from a stored MinerU zip: no MinerU run, says nothing about speed
                s = t["mineru"] + t.get("repair", 0)
            else:  # results from before timings were recorded
                s = m.get("seconds")
                if not isinstance(s, (int, float)) or s / rec["pages"] < 0.3:
                    continue
            rates.append(s / rec["pages"])
            if len(rates) >= last:
                break
        if not rates:
            return None, 0
        rates.sort()
        return round(rates[len(rates) // 2], 2), len(rates)

    # trust ------------------------------------------------------------------
    def meta(self, rec: dict) -> dict:
        try:
            return json.loads((Path(rec["out_dir"]) / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def trust(self, rec: dict, meta: dict | None = None) -> dict:
        """How far to trust a result. Verdict rules (also in 'parse-cli guide trust'):
        check = a real warning, or a weak page (text-layer recall or precision < WEAK, the engine's own re-check
        threshold). Not counted: notes (routine cleanup, lookups that could not run), fixes (already repaired),
        soft pages (agreement WEAK..SOFT: usually figure labels or math the text layer spells out)."""
        from ..core.document import split_notes

        m = meta if meta is not None else self.meta(rec)
        weak, soft = [], []
        for page, sc in sorted((m.get("page_scores") or {}).items(), key=lambda kv: int(kv[0])):
            if not (isinstance(sc, (list, tuple)) and len(sc) >= 2):
                continue
            row = {"page": int(page), "recall": sc[0], "precision": sc[1]}
            if min(sc[0], sc[1]) < WEAK:
                weak.append(row)
            elif min(sc[0], sc[1]) < SOFT:
                soft.append(row)
        warnings, notes = split_notes(m.get("warnings") or [], m.get("notes"))  # older results kept notes in warnings
        fixes, issues = m.get("fixes") or [], m.get("issues") or []
        pdf = Path(rec["out_dir"]) / "source" / "original.pdf"
        reasons = [f"warning: {w}" for w in warnings] + \
                  [f"weak page {w['page']} (recall {w['recall']}, precision {w['precision']})" for w in weak]
        checked = bool(m.get("page_scores")) or any(
            isinstance(m.get(k), dict) and "recall" in m[k] for k in ("arxiv_vs_pdf", "latex_vs_pdf"))
        out = {
            "route": rec.get("route"), "verdict": "check" if reasons else "ok", "reasons": reasons,
            "warnings": warnings, "notes": notes, "fixes": fixes, "issues": issues, "weak_pages": weak,
            "soft_pages": soft, "checked_against_pdf": checked,
            "original_pdf": str(pdf) if pdf.exists() else None,
        }
        for k in ("arxiv_rejected", "latex_rejected", "arxiv_vs_pdf", "latex_vs_pdf", "latexml_errors"):
            if m.get(k) not in (None, [], {}):
                out[k] = m[k]
        return out


def _rel(v, base: Path):
    if isinstance(v, (list, tuple)):
        return [_rel(x, base) for x in v]
    if v is None:
        return None
    try:
        return Path(v).resolve().relative_to(base.resolve()).as_posix()
    except (ValueError, TypeError, OSError):
        return v


def summary(rec: dict) -> dict:
    """The doc fields parse-cli prints and returns."""
    c = rec.get("counts") or {}
    src = rec.get("source") or {}
    return {"id": rec["id"], "title": rec.get("title"), "slug": rec["slug"], "route": rec.get("route"),
            "pages": rec.get("pages"), "tokens": rec.get("tokens") or {}, "dir": rec["out_dir"],
            "input": rec.get("source_input"), "arxiv_id": src.get("arxiv_id"),
            "warnings": c.get("warnings", 0), "notes": c.get("notes", 0), "fixes": c.get("fixes", 0),
            "created": rec.get("created"),
            "updated": rec.get("updated")}


def output_paths(rec: dict, formats: list[str] | None = None) -> dict:
    """{short format: absolute path of its main file} (+ references for md)."""
    from ..core.registry import exporter_info

    d = Path(rec["out_dir"])
    outs = rec.get("outputs") or {}
    res = {}
    rank = {n: i for i, n in enumerate(ORDER)}
    for e in sorted(exporter_info(), key=lambda e: rank.get(e["name"], 99)):
        if formats is not None and e["name"] not in formats:
            continue
        key = (e["outputs"] or [e["name"]])[0]
        v = outs.get(key)
        if v and (d / v).exists():
            res[SHORT.get(e["name"], e["name"])] = str(d / v)
    refs = outs.get("references")
    if refs and (d / refs).exists() and (formats is None or "markdown" in formats):
        res["references"] = str(d / refs)
    if (d / "meta.json").exists():
        res["meta"] = str(d / "meta.json")
    return res
