"""arXiv HTML(LaTeXML) → Document.

latexml.convert가 만든 Markdown(pandoc)을 빈 줄 단위로 나눠 블록으로 만든다. 블록마다 Markdown 출력기가 다시 만드는 글이
원래 조각과 다르면(예: 표시 수식 $$…$$ 한 줄) extra["md"]에 원래 조각을 둔다. 그래서 Markdown 출력은 변환 결과와 같다.
그림은 내려받지 않고 arxiv.org 주소를 content로 둔다.
"""
from __future__ import annotations

import re

from .. import latexml
from ..core.document import Block, Document, Meta, Reference
from ..core.registry import register
from ..core.tables import grid

_HEADING = re.compile(r"(#{1,6}) (.*)")
_POINTER = re.compile(r"\*References: \d+ entries in references\.md\*")
_FIGURE = re.compile(r"!\[\]\((\S+)\)")
_CAPTION = re.compile(r"(Figure|Fig\.|Table|Algorithm|Listing)\s*(\d+)[:.]")
_SUBCAPTION = re.compile(r"\(([a-z])\)\s")
_REF_LABEL = re.compile(r"\[([^\]]{1,12})\]")
SOURCE = "arxiv-html"


def _is_table(chunk: str) -> bool:
    if chunk.startswith("<table>") and chunk.endswith("</table>"):
        return True
    return all(line.startswith("|") for line in chunk.split("\n"))


def _classify(chunk: str) -> Block:
    m = _HEADING.fullmatch(chunk)
    if m and "\n" not in chunk:
        level = len(m.group(1))
        return Block("title" if level == 1 else "heading", m.group(2), level=level)
    if _POINTER.fullmatch(chunk):
        return Block("references")
    if chunk.startswith("$$") and chunk.endswith("$$") and len(chunk) >= 4 and chunk.count("$$") == 2:
        return Block("equation", chunk[2:-2])
    m = _FIGURE.fullmatch(chunk)
    if m:
        return Block("figure", m.group(1))
    if _is_table(chunk):
        return Block("table", chunk, cells=grid(chunk))
    return Block("paragraph", chunk)


def from_converted(conv: latexml.Converted, arxiv_id: str, *, input: str | None = None, pdf=None) -> Document:
    from ..exporters.markdown import render_block

    doc = Document(meta=Meta(title=conv.title, route=SOURCE, input=input, pdf=str(pdf) if pdf else None,
                             arxiv_id=arxiv_id, tools={"latexml": {"errors": conv.errors}},
                             extra={"counts": {"figures": conv.figures, "tables": conv.tables,
                                               "equations": conv.equations}}))
    body = conv.body if conv.body else conv.markdown
    chunks = body.strip().split("\n\n") if body.strip() else []
    blocks = [_classify(c) for c in chunks]
    for i, (blk, chunk) in enumerate(zip(blocks, chunks)):
        if blk.type != "paragraph":
            pass
        elif m := _CAPTION.match(chunk):
            prev_fig = i > 0 and blocks[i - 1].type == "figure"
            next_tab = i + 1 < len(blocks) and blocks[i + 1].type == "table"
            if prev_fig or next_tab:
                blk.type = "caption"
                blk.label = f"{m.group(1)} {m.group(2)}"
                blk.extra["position"] = "below" if prev_fig else "above"
        elif (m := _SUBCAPTION.match(chunk)) and i > 0 and blocks[i - 1].type == "figure":
            blk.type = "caption"
            blk.label = f"({m.group(1)})"
            blk.extra["position"] = "below"
        blk.source = SOURCE
        doc.add(blk)
    # 캡션의 parent: 바로 앞 그림(들) 또는 바로 뒤 표
    for i, blk in enumerate(doc.blocks):
        if blk.type == "caption":
            if blk.extra["position"] == "below":
                j = i - 1
                while j >= 0 and doc.blocks[j].type == "figure":
                    doc.blocks[j].label = doc.blocks[j].label or blk.label
                    j -= 1
                blk.parent = doc.blocks[i - 1].id
            else:
                blk.parent = doc.blocks[i + 1].id
                doc.blocks[i + 1].label = blk.label
    for r in conv.references:
        m = _REF_LABEL.match(r)
        doc.references.append(Reference(r, label=m.group(1) if m else None, source=SOURCE))
    for n, text in conv.notes:
        doc.add(Block("footnote", text, label=n, source=SOURCE, extra={"group": "notes"}))
    for blk, chunk in zip(doc.blocks, chunks):
        if render_block(blk, doc) != chunk:
            blk.extra["md"] = chunk
    return doc


@register("importer", label="arXiv HTML", kinds=("arxiv", "arxiv_html"), extensions=[".html", ".htm"],
          tools=["pandoc"],
          description="arXiv HTML(LaTeXML)에서 원본 LaTeX 수식·식 번호·표를 가져온다. arXiv ID/URL이면 먼저 쓴다",
          when="Preferred for arXiv papers (ID, URL or arXiv PDF): exact LaTeX math, no GPU.")
class ArxivHtml:
    """arXiv HTML(LaTeXML) → Document. convert 결과(오류 수 등)는 meta.tools.latexml에."""

    name = "arxiv_html"
    kinds = ("arxiv", "arxiv_html")

    def load(self, html: str, arxiv_id: str, *, input: str | None = None, pdf=None, pandoc: str = "pandoc") -> Document:
        conv = latexml.convert(html, arxiv_id, pandoc=pandoc)
        return from_converted(conv, arxiv_id, input=input, pdf=pdf)
