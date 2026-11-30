"""Document → paper.md, references.md, images/.

- 머리말(제목, 출처, 쪽 수, 인쇄 쪽 번호 범위, 참고문헌 수, 경고 수), 쪽마다 <!-- p.N -->(그 쪽의 첫 블록 앞, 각주는 쪽 표시를
  만들지 않는다). N은 PDF 쪽 순서(1부터, 표지 포함). 인쇄된 쪽 번호를 알면 <!-- p.N printed=M -->.
- 수식은 $$…$$, 표는 HTML/파이프 표 그대로, 그림은 ![](주소). 각주는 '> 글'(MinerU) 또는 '[^n]: 글'(번호가 있으면).
- 참고문헌은 references.md로, 본문에는 references 블록 자리에 안내 한 줄.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..core.document import FURNITURE, Block, Document
from ..core.registry import register


def pointer(doc: Document) -> str:
    return f"*References: {len(doc.references)} entries in references.md*" if doc.references else ""


def render_block(b: Block, doc: Document | None = None, content: str | None = None) -> str:
    """블록 하나의 Markdown. content를 주면 블록 글 대신 쓴다(쪽 조각 그리기)."""
    if "md" in b.extra and content is None:
        return b.extra["md"]
    c = b.content if content is None else content
    t = b.type
    if t in ("title", "heading"):
        return "#" * (b.level or (1 if t == "title" else 2)) + " " + c
    if t == "equation":
        return f"$$\n{c}\n$$" if c else ""
    if t == "figure":
        return f"![]({c})" if c else ""
    if t == "code":
        if not c or b.extra.get("sub_type") == "algorithm":
            return c
        return f"~~~\n{c}\n~~~"
    if t == "footnote":
        return f"[^{b.label}]: {c}" if b.label else f"> {c}"
    if t == "references":
        return pointer(doc) if doc is not None else ""
    if t in FURNITURE:
        return ""
    return c


def anchor(doc: Document, page: int) -> str:
    """쪽 표시. 앞부분 '<!-- p.N'은 늘 같다(읽는 쪽이 이것으로 쪽을 찾는다)."""
    pg = doc.page(page)
    if pg is not None and pg.label and pg.label != str(page):  # 같으면 N이 곧 인쇄 쪽 번호: 덧붙이지 않는다
        return f"<!-- p.{page} printed={pg.label} -->"
    return f"<!-- p.{page} -->"


def printed_range(doc: Document) -> str | None:
    pages = [p for p in sorted(doc.pages, key=lambda p: p.number) if p.label and p.kind != "cover"]
    if not any(p.label != str(p.number) for p in pages):
        return None
    labels = [p.label for p in pages]
    if len(labels) == 1:
        return labels[0]
    sep = " to " if "-" in labels[0] + labels[-1] else "-"  # 093302-1 to 093302-5 (article numbers carry a dash)
    return f"{labels[0]}{sep}{labels[-1]}"


def body_parts(doc: Document, *, page_anchors: bool = True) -> list[str]:
    parts: list[str] = []
    anchored: int | None = None
    group = object()
    for b in doc.blocks:
        if b.type in FURNITURE:
            continue
        if b.type == "footnote":
            text = render_block(b, doc)
            g = b.extra.get("group", id(b))
            if parts and g == group and text:
                parts[-1] += "\n" + text
            elif text:
                parts.append(text)
                group = g
            continue
        group = object()
        if page_anchors and b.page is not None and b.page != anchored:
            parts.append(anchor(doc, b.page))
            anchored = b.page
        parts.append(render_block(b, doc))
    return [p for p in parts if p]


def body(doc: Document, *, page_anchors: bool = True) -> str:
    return "\n\n".join(body_parts(doc, page_anchors=page_anchors)).strip() + "\n"


def source_line(doc: Document) -> str:
    m = doc.meta
    if m.route == "arxiv-html":
        return f"arXiv {m.arxiv_id} (arXiv HTML/LaTeXML)"
    if m.route == "latex":
        pv = m.tools.get("pandoc", {}).get("version", "?")
        what = f"arXiv {m.arxiv_id} e-print" if m.arxiv_id else Path(m.input or "").name
        return f"{what} (LaTeX 원본, pandoc {pv})"
    mi = m.tools.get("mineru", {})
    # 받은 입력의 이름(서재에서 다시 만들면 m.pdf는 source/original.pdf라 이름이 없다)
    name = Path(m.input or "").name if (m.input or "").lower().endswith(".pdf") or not m.pdf else Path(m.pdf).name
    return f"{name} (MinerU {mi.get('version', '?')} {mi.get('tier', '')}, {mi.get('parse_mode', '')})"


def front_matter(doc: Document) -> str:
    lines = ["---"]
    if doc.meta.title:
        lines.append("title: " + json.dumps(doc.meta.title, ensure_ascii=False))
    lines.append(f"source: {source_line(doc)}")
    if doc.meta.pages and doc.meta.route != "arxiv-html":
        unit = {"slide": "slides", "sheet": "sheets"}.get(doc.meta.extra.get("page_unit"), "pages")
        lines.append(f"{unit}: {doc.meta.pages}")
        pr = printed_range(doc)
        if pr:
            lines.append(f"printed_pages: {pr} (anchors: <!-- p.PDF_PAGE printed=PRINTED -->)")
    if doc.references:
        lines.append(f"references: references.md ({len(doc.references)})")
    if doc.warnings:
        lines.append(f"warnings: {len(doc.warnings)} (meta.json)")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def paper(doc: Document) -> str:
    return front_matter(doc) + body(doc)


def references(doc: Document) -> str | None:
    if not doc.references:
        return None
    return "# References\n\n" + "\n".join(f"- {r.text}" for r in doc.references) + "\n"


def images(doc: Document) -> list[str]:
    """본문에 나오는 그림 자산 이름(차례대로, URL 제외)."""
    return [b.content for b in doc.blocks if b.type == "figure" and b.content and doc.asset(b.content)]


@register("exporter", "markdown", label="Markdown", extensions=[".md"],
          description="본문 paper.md(수식 $…$, 표 HTML/파이프), 참고문헌 references.md, 그림 images/",
          when="Default for an LLM to read the paper cheaply; keeps LaTeX math and page anchors.",
          outputs=["paper", "references", "images"])
def export(doc: Document, outdir: Path, ctx=None) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "paper.md").write_text(paper(doc), encoding="utf-8")
    refs = references(doc)
    rpath = outdir / "references.md"
    if refs is not None:
        rpath.write_text(refs, encoding="utf-8")
    elif rpath.exists():
        rpath.unlink()
    written = []
    for name in images(doc):
        data = doc.asset(name).read()
        if data:
            (outdir / name).parent.mkdir(parents=True, exist_ok=True)
            (outdir / name).write_bytes(data)
            if str(outdir / name) not in written:
                written.append(str(outdir / name))
    return {"paper": str(outdir / "paper.md"), "references": str(rpath) if refs is not None else None,
            "images": written}
