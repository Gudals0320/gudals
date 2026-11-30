"""Document → figures/ + figures.json, tables/ (표마다 CSV) + tables.json.

figures.json: [{id, label, caption, page, bbox, file, url, kind, bytes}] — file은 출력 폴더 기준 경로(자료가 없으면 null),
arXiv 경로처럼 그림이 주소면 url.
tables.json: [{id, label, caption, page, bbox, file, rows, cols, header_rows, spans[{row, col, rowspan, colspan}], parent}].
CSV는 병합 칸의 글을 첫 칸에만 두고 덮인 칸은 빈칸으로 둔다(spans로 다시 맞출 수 있다). 수식은 $…$ 그대로.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from ..core.document import Document
from ..core.registry import register
from . import _inline, _layout


def _captions(doc: Document) -> dict[str, list]:
    lay = _layout.layout(doc)
    out = {}
    for it in lay.items:
        if it.kind in ("figure", "table", "code") and it.block is not None:
            out[it.block.id] = it.above + it.below
    return out


def table_rows(b) -> tuple[list[list[str]], _layout.Grid] | None:
    cells = _layout.table_cells(b)
    if not cells:
        return None
    g = _layout.place(cells)
    rows = []
    for row in g.rows:
        line = [""] * g.ncols
        for c, cell in row:
            if c < g.ncols:
                line[c] = cell.text
        rows.append(line)
    return rows, g


def figures(doc: Document, outdir: Path) -> list[dict]:
    files = _layout.write_figures(doc, outdir, "figures", tables=False)
    caps = _captions(doc)
    out = []
    for b in doc.blocks:
        if b.type != "figure" or not b.content:
            continue
        cs = caps.get(b.id, [])
        f = files.get(b.content)
        out.append({
            "id": b.id, "label": _layout.label_of(b, cs),
            "caption": _layout.caption_text(cs) or None, "page": b.page, "bbox": b.bbox,
            "file": f, "url": b.content if _layout.is_url(b.content) else None,
            "kind": b.extra.get("mineru_type", "image"),
            "bytes": (outdir / f).stat().st_size if f else None,
        })
    return out


def tables(doc: Document, outdir: Path, *, bom: bool = False) -> list[dict]:
    caps = _captions(doc)
    out = []
    n = 0
    for b in doc.blocks:
        if b.type != "table":
            continue
        got = table_rows(b)
        cs = caps.get(b.id, [])
        entry = {"id": b.id, "label": _layout.label_of(b, cs), "caption": _layout.caption_text(cs) or None,
                 "page": b.page, "bbox": b.bbox, "file": None, "rows": 0, "cols": 0, "header_rows": 0, "spans": [],
                 "parent": b.parent}
        if got is not None:
            rows, g = got
            n += 1
            name = f"tables/table_{n:02d}.csv"
            (outdir / "tables").mkdir(parents=True, exist_ok=True)
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(rows)
            (outdir / name).write_text(buf.getvalue(), encoding="utf-8-sig" if bom else "utf-8")
            entry.update(file=name, rows=len(rows), cols=g.ncols, header_rows=g.header_rows,
                         spans=[{"row": r, "col": c, "rowspan": cell.rowspan, "colspan": cell.colspan}
                                for r, row in enumerate(g.rows) for c, cell in row if cell.rowspan > 1 or cell.colspan > 1])
        out.append(entry)
    return out


@register("exporter", "assets", label="그림·표 자산", extensions=[".json", ".csv"],
          description="figures/와 figures.json(꼬리표·캡션·쪽·좌표·파일), 표마다 tables/*.csv와 tables.json(병합 칸 정보)",
          when="Use to work with figures and tables as data: images with captions and page boxes, tables as CSV for analysis.",
          tools=[], optional_tools=[], outputs=["figures_json", "tables_json", "figures", "tables"],
          options={"bom": {"type": "bool", "default": False, "description": "CSV에 UTF-8 BOM(엑셀용)"}})
def export(doc: Document, outdir: Path, ctx=None, *, bom: bool = False) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    figs = figures(doc, outdir)
    tabs = tables(doc, outdir, bom=bom)
    (outdir / "figures.json").write_text(json.dumps(figs, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "tables.json").write_text(json.dumps(tabs, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"figures_json": str(outdir / "figures.json"), "tables_json": str(outdir / "tables.json"),
            "figures": [str(outdir / f["file"]) for f in figs if f["file"]],
            "tables": [str(outdir / t["file"]) for t in tabs if t["file"]]}
