"""출력기 점검: 캐시된 논문(MinerU zip + arXiv HTML)을 모든 출력 형식으로 내보내고 LaTeX·Typst를 컴파일해 표로 보인다.

    python -X utf8 bench/export_check.py OUT [--json OUT.json]

입력 위치는 PAPERPARSE_ZIPS(MinerU zip 폴더), PAPERPARSE_E2E(그 안 .cache/arxiv/*.html). GPU는 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_compile import load_paper  # noqa: E402

from paperparse.core.registry import exporter  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
ZIPS = Path(os.environ.get("PAPERPARSE_ZIPS", REPO / "results/_zip"))
E2E = Path(os.environ.get("PAPERPARSE_E2E", REPO / "out/e2e"))


def pdf_pages(p: Path) -> int | None:
    try:
        import pymupdf

        with pymupdf.open(p) as d:
            return len(d)
    except Exception:
        return None


def check(kind: str, path: Path, out: Path) -> dict:
    slug = (("arxiv-" if kind == "arxiv" else "") + path.stem)[:40]
    d = out / slug
    doc = load_paper(kind, path, out / ".docs")
    row: dict = {"paper": slug, "route": doc.meta.route, "blocks": len(doc.blocks), "references": len(doc.references)}
    for fmt in ("latex", "typst", "html", "docx", "json_chunks", "assets", "bibtex"):
        t = time.perf_counter()
        exporter(fmt)(doc, d / fmt)
        row[f"{fmt}_s"] = round(time.perf_counter() - t, 2)
    t = time.perf_counter()
    p = subprocess.run(["xelatex", "-interaction=nonstopmode", "-halt-on-error", "paper.tex"], cwd=d / "latex",
                       capture_output=True, timeout=900)
    log = (d / "latex" / "paper.log").read_text(encoding="utf-8", errors="replace")
    tex = (d / "latex" / "paper.tex").read_text(encoding="utf-8")
    row.update(latex_ok=p.returncode == 0, latex_compile_s=round(time.perf_counter() - t, 1),
               latex_pages=pdf_pages(d / "latex" / "paper.pdf"),
               latex_errors=[l for l in log.splitlines() if l.startswith("!")][:3],
               latex_missing_glyphs=log.count("Missing character"),
               latex_math_fallback=len(re.findall(r"\\texttt\{", tex)) - tex.count("\\texttt{http"))
    t = time.perf_counter()
    p = subprocess.run(["typst", "compile", "paper.typ"], cwd=d / "typst", capture_output=True, timeout=900)
    typ = (d / "typst" / "paper.typ").read_text(encoding="utf-8")
    row.update(typst_ok=p.returncode == 0, typst_compile_s=round(time.perf_counter() - t, 1),
               typst_pages=pdf_pages(d / "typst" / "paper.pdf"),
               typst_errors=p.stderr.decode("utf-8", "replace")[:300] if p.returncode else "",
               typst_math_fallback=typ.count('#raw(lang: "latex"'))
    with zipfile.ZipFile(d / "docx" / "paper.docx") as z:
        x = z.read("word/document.xml").decode("utf-8")
    row.update(docx_equations=x.count("<m:oMath>") + x.count("<m:oMath "), docx_tables=x.count("<w:tbl>"))
    chunks = [json.loads(l) for l in (d / "json_chunks" / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    row.update(chunks=len(chunks), chunk_max_tokens=max((c["tokens"] for c in chunks), default=0))
    figs = json.loads((d / "assets" / "figures.json").read_text(encoding="utf-8"))
    tabs = json.loads((d / "assets" / "tables.json").read_text(encoding="utf-8"))
    row.update(figures=len(figs), figures_labeled=sum(bool(f["label"]) for f in figs), tables=len(tabs),
               tables_csv=sum(bool(t["file"]) for t in tabs))
    bib = json.loads((d / "bibtex" / "references.json").read_text(encoding="utf-8"))
    row["bib_confidence"] = dict(Counter(e["confidence"] for e in bib))
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    srcs = [("zip", z) for z in sorted(ZIPS.glob("*.zip"))]
    srcs += [("arxiv", h) for h in sorted((E2E / ".cache" / "arxiv").glob("*.html"))]
    rows = []
    for kind, path in srcs:
        r = check(kind, path, a.out)
        rows.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = all(r["latex_ok"] and r["typst_ok"] for r in rows)
    print(f"\nLaTeX {sum(r['latex_ok'] for r in rows)}/{len(rows)}, Typst {sum(r['typst_ok'] for r in rows)}/{len(rows)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
