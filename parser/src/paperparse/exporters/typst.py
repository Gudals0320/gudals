r"""Document → paper.typ + figures/ ("typst compile paper.typ"로 PDF).

- 글은 Typst 특수 문자를 이스케이프한다. 함수 호출(#strong[…] 등) 뒤에는 ;를 붙여 다음 글자가 인자로 읽히지 않게 한다.
- 수식은 pandoc(texmath)으로 LaTeX → Typst 수식으로 한 번에 바꾼다. 못 바꾼 수식은 원문을 raw로 보인다.
  식 번호(\tag)는 떼어 오른쪽에 둔다(grid). 수식 속 한글 같은 여러 글자 비라틴 낱말은 \text로 감싼 뒤 바꾼다.
- 표는 table(table.cell(colspan, rowspan)), 그림은 image와 원문 캡션(번호를 새로 매기지 않음).
- 각주: 본문에서 참조되면 #footnote, 참조 없는 MinerU 각주는 작은 글씨 블록.
- 한글 글꼴은 Malgun Gothic(본문 New Computer Modern 뒤의 대체 글꼴).
"""
from __future__ import annotations

import re
from pathlib import Path

from ..core.document import Block, Document
from ..core.registry import register
from . import _inline, _layout, _pandoc, _texmath
from ._inline import N

_ESC = set("\\#*_$@<>[]~'\"=-+/") | {chr(96)}
_HANGUL = re.compile(r"[\uac00-\ud7af]")


def escape(text: str) -> str:
    out = []
    for c in text:
        if "\ue000" <= c <= "\uf8ff":
            continue
        if c == "\n":
            out.append(" ")
        elif c in _ESC:
            out.append("\\" + c)
        elif c == "\ufffd":
            out.append("?")
        else:
            out.append(c)
    return "".join(out)


def string(text: str) -> str:
    """Typst 문자열 글자."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'


class _Ctx:
    def __init__(self, notes: dict[str, Block], math: dict[tuple[str, bool], str | None]):
        self.notes = notes
        self.math = math
        self.used_notes: set[str] = set()


def _math_items(doc: Document) -> list[tuple[str, bool]]:
    """문서의 모든 수식((\tag 뗀 본문, display))."""
    items = []

    def from_nodes(nodes):
        for n in _inline.walk(nodes):
            if n.kind == "math":
                items.append((_texmath.split_tag(n.text)[0], n.display))

    for b in doc.blocks:
        if b.type == "equation":
            items.append((_texmath.split_tag(b.content)[0], True))
        elif b.type == "table":
            for row in _layout.table_cells(b) or []:
                for c in row:
                    from_nodes(c.nodes)
        elif b.content and b.type not in ("figure", "code"):
            from_nodes(_inline.parse(b.content))
    for r in doc.references:
        from_nodes(_inline.parse(r.text))
    return items


def math(tex: str, ctx: _Ctx, display: bool) -> str:
    body, tag = _texmath.split_tag(tex)
    conv = ctx.math.get((body, display))
    if conv is None or not conv.strip():
        raw = '#raw(lang: "latex", ' + string(" ".join(body.split())) + ");"
        return ("#align(center)[" + raw + "];") if display else raw
    if not display:
        return "$" + conv + "$"
    eq = "$ " + conv + " $"
    if tag:
        return ("#grid(columns: (1fr, auto), align: (center + horizon, right + horizon), [" + eq + "], [("
                + escape(tag) + ")]);")
    return eq


def inline(nodes: list[N], ctx: _Ctx) -> str:
    out = []
    for n in nodes:
        k = n.kind
        if k == "text":
            out.append(escape(n.text))
        elif k == "math":
            m = math(n.text, ctx, n.display)
            out.append(("\n" + m + "\n") if n.display else m)
        elif k in ("strong", "em", "sup", "sub", "u"):
            fn = {"strong": "strong", "em": "emph", "sup": "super", "sub": "sub", "u": "underline"}[k]
            out.append("#" + fn + "[" + inline(n.children, ctx) + "];")
        elif k == "code":
            out.append("#raw(" + string(n.text) + ");")
        elif k == "link":
            text = inline(n.children, ctx) or escape(n.url or "")
            out.append("#link(" + string(n.url or "") + ")[" + text + "];")
        elif k == "image":
            out.append("#link(" + string(n.url or "") + ")[\\[image\\]];")
        elif k == "br":
            out.append("#linebreak();")
        elif k == "fnref":
            note = ctx.notes.get(n.text)
            if note is None or n.text in ctx.used_notes:
                out.append("#super[" + escape(n.text) + "];")
            else:
                ctx.used_notes.add(n.text)
                out.append("#footnote[" + inline(_inline.parse(note.content), ctx) + "];")
    return "".join(out)


def _list(items: list[_layout.ListItem], ctx: _Ctx) -> str:
    rows = []
    for it in items:
        inner = inline(_inline.parse(it.text), ctx)
        if it.children:
            inner += "\n\n" + _list(it.children, ctx)
        rows.append("[" + escape(it.marker) + "], [" + inner + "]")
    return "#grid(columns: (2.2em, 1fr), row-gutter: 0.6em, " + ", ".join(rows) + ");"


def paragraph(text: str, ctx: _Ctx) -> str:
    out = []
    for p in _layout.paragraph_parts(text):
        out.append(inline(_inline.parse(p.text), ctx) if p.kind == "text" else _list(p.items, ctx))
    return "\n\n".join(out)


def _caps(blocks: list[Block], ctx: _Ctx) -> str:
    return "".join("#align(center)[#text(size: 0.9em)[" + inline(_inline.parse(c.content), ctx) + "]];\n"
                   for c in blocks if c.content)


def table(b: Block, ctx: _Ctx) -> str | None:
    rows = _layout.table_cells(b)
    if not rows:
        return None
    g = _layout.place(rows)
    cells = []
    for r, row in enumerate(g.rows):
        starts = {c: cell for c, cell in row}
        c = 0
        while c < g.ncols:
            if c in starts:
                cell = starts[c]
                span = min(cell.colspan, g.ncols - c)
                body = "[" + inline(cell.nodes, ctx) + "]"
                if span > 1 or cell.rowspan > 1:
                    args = ([f"colspan: {span}"] if span > 1 else []) + ([f"rowspan: {cell.rowspan}"] if cell.rowspan > 1 else [])
                    body = "table.cell(" + ", ".join(args) + ")" + body
                cells.append(body)
                c += span
            elif (r, c) in g.covered:
                start, cell = g.covered[(r, c)]
                c += min(cell.colspan - (c - start), g.ncols - c)
            else:
                cells.append("[]")
                c += 1
    size = "0.8em" if g.ncols > 6 else "0.9em"
    return ("#text(size: " + size + ")[#table(columns: " + str(g.ncols) + ", align: left, stroke: 0.4pt + luma(140), inset: 4pt, "
            + ", ".join(cells) + ")];")


def image(src: str | None, files: dict[str, str]) -> str:
    if src and src in files:
        return "#image(" + string(files[src]) + ', width: 100%, height: 40%, fit: "contain");'
    if _layout.is_url(src):
        link = "#link(" + string(src) + ")[#raw(" + string(src) + ")];"
    else:
        link = "#raw(" + string(src or "(no image)") + ");"
    return "#rect(width: 80%, inset: 8pt, stroke: 0.5pt + luma(150))[#text(size: 0.85em)[\\[figure not included\\] " + link + "]];"


def body(doc: Document, files: dict[str, str], pandoc: str | None = None) -> str:
    lay = _layout.layout(doc)
    items = _math_items(doc)
    conv = _pandoc.tex_to_typst(items, pandoc) if items else []
    ctx = _Ctx(lay.notes, dict(zip(items, conv)))
    parts: list[str] = []
    for it in lay.items:
        b = it.block
        if it.kind == "references":
            for r in doc.references:
                label, text = _layout.ref_label(r)
                lead = ("\\[" + escape(label) + "\\] ") if label else ""
                parts.append("#par(hanging-indent: 1.5em)[" + lead + inline(_inline.parse(text), ctx) + "];")
        elif it.kind == "title":
            parts.append('#align(center)[#text(size: 1.6em, weight: "bold")[' + inline(_inline.parse(b.content), ctx) + "]];")
        elif it.kind == "heading":
            lvl = max(1, min(5, (b.level or 2) - 1))
            parts.append("=" * lvl + " " + inline(_inline.parse(b.content), ctx))
        elif it.kind == "paragraph":
            parts.append(paragraph(b.content, ctx))
        elif it.kind == "caption":
            parts.append(_caps([b], ctx).strip())
        elif it.kind == "footnote":
            parts.append("#block(above: 0.8em)[#text(size: 0.8em)[" + inline(_inline.parse(b.content), ctx) + "]];")
        elif it.kind == "equation":
            parts.append(math(b.content, ctx, True))
        elif it.kind == "code":
            parts.append(_caps(it.above, ctx) + "#raw(block: true, " + string(b.content) + ");\n" + _caps(it.below, ctx))
        elif it.kind == "table":
            t = table(b, ctx)
            if t is None:
                src = b.extra.get("image_source")
                t = image(src, files) if src else paragraph(b.content, ctx)
            parts.append("#block(width: 100%, breakable: true)[\n" + _caps(it.above, ctx) + "#align(center)[" + t + "];\n"
                         + _caps(it.below, ctx) + "];")
        elif it.kind == "figure":
            parts.append("#block(width: 100%, breakable: false)[\n" + _caps(it.above, ctx) + "#align(center)["
                         + image(b.content, files) + "];\n" + _caps(it.below, ctx) + "];")
    return "\n\n".join(p for p in parts if p.strip()) + "\n"


def preamble(doc: Document, *, hangul_font: str, main_font: str, korean: bool) -> str:
    title = _inline.plain(_inline.parse(doc.meta.title or ""))
    lines = ["#set document(title: " + string(title) + ")"] if title else []
    lines += [
        '#set page(paper: "a4", margin: 2.2cm, numbering: "1")',
        "#set text(font: (" + string(main_font) + ", " + string(hangul_font) + "), size: 10pt" + (', lang: "ko"' if korean else "") + ")",
        '#show math.equation: set text(font: ("New Computer Modern Math", ' + string(hangul_font) + "))",
        "#set par(justify: true)",
        "#set heading(numbering: none)",
        "#set figure(numbering: none)",
        '#show link: set text(fill: rgb("#1a4f9c"))',
    ]
    return "\n".join(lines) + "\n"


def render(doc: Document, files: dict[str, str] | None = None, *, hangul_font: str = "Malgun Gothic",
           main_font: str = "New Computer Modern", pandoc: str | None = None) -> str:
    """Document → Typst 글(파일은 쓰지 않음). files: 자산 이름 → 그림 경로."""
    text = body(doc, files or {}, pandoc)
    return preamble(doc, hangul_font=hangul_font, main_font=main_font, korean=bool(_HANGUL.search(text))) + "\n" + text


@register("exporter", "typst", label="Typst", extensions=[".typ"],
          description="typst compile로 PDF가 되는 paper.typ와 figures/(수식은 pandoc이 Typst 수식으로 바꿈)",
          when="Use for a fast, dependency-light PDF build (typst compile) or to edit in Typst; needs pandoc for math.",
          tools=["pandoc"], optional_tools=["typst"], outputs=["typst", "typst_figures"],
          options={"hangul_font": {"type": "str", "default": "Malgun Gothic", "description": "한글 글꼴"},
                   "main_font": {"type": "str", "default": "New Computer Modern", "description": "본문 글꼴"}})
def export(doc: Document, outdir: Path, ctx=None, *, hangul_font: str = "Malgun Gothic",
           main_font: str = "New Computer Modern") -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    files = _layout.write_figures(doc, outdir)
    path = outdir / "paper.typ"
    path.write_text(render(doc, files, hangul_font=hangul_font, main_font=main_font), encoding="utf-8")
    return {"typst": str(path), "typst_figures": [str(outdir / f) for f in files.values()]}
