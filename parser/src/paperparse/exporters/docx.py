r"""Document → paper.docx (pandoc). 수식은 Word 수식(OMML)이 된다.

Document를 pandoc JSON AST로 직접 만든다(표의 rowspan/colspan, 각주 Note, 그림 Figure, 수식 Math). 식 번호(\tag)는 수식 뒤의 '(n)' 글자.
캡션은 원문 글 그대로(사용자 스타일 'Image Caption'·'Table Caption'). arXiv 주소 그림은 넣지 않고 링크만 남긴다(인터넷 없이).
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from ..core.document import Block, Document
from ..core.registry import register
from . import _inline, _layout, _pandoc, _texmath
from ._inline import N

NOATTR = ["", [], []]


def styled(style: str, blocks: list) -> dict:
    return {"t": "Div", "c": [["", [], [["custom-style", style]]], blocks]}


def text(s: str) -> list:
    out = []
    for part in re.split(r"(\s+)", s.replace("\ufffd", "?")):
        if not part:
            continue
        out.append({"t": "Space"} if part.isspace() else {"t": "Str", "c": part})
    return out


class _Ctx:
    def __init__(self, notes: dict[str, Block]):
        self.notes = notes
        self.used: set[str] = set()


def math(tex: str, display: bool) -> list:
    body, tag = _texmath.split_tag(tex)
    out = [{"t": "Math", "c": [{"t": "DisplayMath" if display else "InlineMath"}, body]}]
    if display and tag:
        out += [{"t": "Space"}, {"t": "Str", "c": f"({tag})"}]
    return out


def inline(nodes: list[N], ctx: _Ctx) -> list:
    out = []
    for n in nodes:
        k = n.kind
        if k == "text":
            out += text(n.text)
        elif k == "math":
            out += math(n.text, n.display)
        elif k in ("strong", "em", "sup", "sub", "u"):
            t = {"strong": "Strong", "em": "Emph", "sup": "Superscript", "sub": "Subscript", "u": "Underline"}[k]
            out.append({"t": t, "c": inline(n.children, ctx)})
        elif k == "code":
            out.append({"t": "Code", "c": [NOATTR, n.text]})
        elif k == "link":
            out.append({"t": "Link", "c": [NOATTR, inline(n.children, ctx) or text(n.url or ""), [n.url or "", ""]]})
        elif k == "image":
            out.append({"t": "Link", "c": [NOATTR, [{"t": "Str", "c": "[image]"}], [n.url or "", ""]]})
        elif k == "br":
            out.append({"t": "LineBreak"})
        elif k == "fnref":
            note = ctx.notes.get(n.text)
            if note is not None and n.text not in ctx.used:
                ctx.used.add(n.text)
                out.append({"t": "Note", "c": [{"t": "Para", "c": inline(_inline.parse(note.content), ctx)}]})
            else:
                out.append({"t": "Superscript", "c": text(n.text)})
    return out


def para(s: str, ctx: _Ctx) -> dict:
    return {"t": "Para", "c": inline(_inline.parse(s), ctx)}


def _list(items: list[_layout.ListItem], ctx: _Ctx) -> dict:
    numbered = all(re.fullmatch(r"\d+[.)]", it.marker) for it in items)
    entries = []
    for it in items:
        blocks = [{"t": "Plain", "c": inline(_inline.parse(it.text), ctx)}]
        if it.children:
            blocks.append(_list(it.children, ctx))
        entries.append(blocks)
    if numbered:
        start = int(re.match(r"\d+", items[0].marker).group(0))
        return {"t": "OrderedList", "c": [[start, {"t": "Decimal"}, {"t": "Period"}], entries]}
    return {"t": "BulletList", "c": entries}


def paragraph(s: str, ctx: _Ctx) -> list:
    return [para(p.text, ctx) if p.kind == "text" else _list(p.items, ctx) for p in _layout.paragraph_parts(s)]


def table(b: Block, ctx: _Ctx) -> dict | None:
    rows = _layout.table_cells(b)
    if not rows:
        return None
    g = _layout.place(rows)

    def row(cells):
        return [NOATTR, [[NOATTR, {"t": "AlignDefault"}, c.rowspan, min(c.colspan, g.ncols - col),
                          [{"t": "Plain", "c": inline(c.nodes, ctx)}]] for col, c in cells]]

    head = [row(r) for r in g.rows[:g.header_rows]]
    bodyrows = [row(r) for r in g.rows[g.header_rows:]]
    return {"t": "Table", "c": [NOATTR, [None, []], [[{"t": "AlignDefault"}, {"t": "ColWidthDefault"}]] * g.ncols,
                                [NOATTR, head], [[NOATTR, 0, [], bodyrows]], [NOATTR, []]]}


def image(src: str | None, files: dict[str, str]) -> dict:
    if src and src in files:
        return {"t": "Plain", "c": [{"t": "Image", "c": [NOATTR, [], [files[src], ""]]}]}
    if _layout.is_url(src):
        return {"t": "Para", "c": [{"t": "Str", "c": "[figure]"}, {"t": "Space"},
                                   {"t": "Link", "c": [NOATTR, text(src), [src, ""]]}]}
    return {"t": "Para", "c": text("[figure not included] " + (src or ""))}


def _caps(blocks: list[Block], ctx: _Ctx, style: str) -> list:
    return [styled(style, [para(c.content, ctx)]) for c in blocks if c.content]


def build(doc: Document, files: dict[str, str]) -> tuple[list, dict]:
    """(블록 AST, meta)."""
    lay = _layout.layout(doc)
    ctx = _Ctx(lay.notes)
    out: list = []
    meta: dict = {}
    title_used = False
    if doc.meta.title:
        meta["title"] = {"t": "MetaInlines", "c": inline(_inline.parse(doc.meta.title), ctx)}
    for it in lay.items:
        b = it.block
        if it.kind == "references":
            for r in doc.references:
                label, t = _layout.ref_label(r)
                inl = ([{"t": "Str", "c": f"[{label}]"}, {"t": "Space"}] if label else []) + inline(_inline.parse(t), ctx)
                out.append(styled("Bibliography", [{"t": "Para", "c": inl}]))
        elif it.kind == "title":
            if not title_used and doc.meta.title and b.content.strip() == doc.meta.title.strip():
                title_used = True
                continue
            out.append({"t": "Header", "c": [1, NOATTR, inline(_inline.parse(b.content), ctx)]})
        elif it.kind == "heading":
            lvl = max(1, min(6, (b.level or 2) - 1))
            out.append({"t": "Header", "c": [lvl, NOATTR, inline(_inline.parse(b.content), ctx)]})
        elif it.kind == "paragraph":
            out += paragraph(b.content, ctx)
        elif it.kind == "caption":
            out += _caps([b], ctx, "Image Caption")
        elif it.kind == "footnote":
            out.append(styled("Footnote Text", [para(b.content, ctx)]))
        elif it.kind == "equation":
            out.append({"t": "Para", "c": math(b.content, True)})
        elif it.kind == "code":
            out += _caps(it.above, ctx, "Image Caption") + [{"t": "CodeBlock", "c": [NOATTR, b.content]}] + _caps(it.below, ctx, "Image Caption")
        elif it.kind == "table":
            t = table(b, ctx)
            if t is None:
                src = b.extra.get("image_source")
                t = image(src, files) if src else para(b.content, ctx)
            out += _caps(it.above, ctx, "Table Caption") + [t] + _caps(it.below, ctx, "Table Caption")
        elif it.kind == "figure":
            out += _caps(it.above, ctx, "Image Caption") + [image(b.content, files)] + _caps(it.below, ctx, "Image Caption")
    return out, meta


@register("exporter", "docx", label="Word(docx)", extensions=[".docx"],
          description="pandoc으로 만든 paper.docx(수식은 Word 수식, 표 병합 셀, 각주, 그림 포함)",
          when="Use when a person will edit or comment in Microsoft Word; equations become native Word equations.",
          tools=["pandoc"], optional_tools=[], outputs=["docx"],
          options={"reference_doc": {"type": "str|null", "default": None, "description": "스타일을 가져올 참고 docx(pandoc --reference-doc)"}})
def export(doc: Document, outdir: Path, ctx=None, *, reference_doc: str | None = None) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / "paper.docx"
    with tempfile.TemporaryDirectory(prefix="paperparse-docx-") as tmp:
        files = _layout.write_figures(doc, Path(tmp))
        files = {k: str((Path(tmp) / v).resolve()).replace("\\", "/") for k, v in files.items()}
        blocks, meta = build(doc, files)
        extra = ["--reference-doc", str(reference_doc)] if reference_doc else []
        _pandoc.run(blocks, "docx", meta=meta, out=path.resolve(), extra=extra, cwd=Path(tmp))
    return {"docx": str(path)}
