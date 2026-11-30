r"""Document → paper.html (혼자 서는 HTML, KaTeX로 수식 렌더, 인터넷 없이 열림).

- 기본은 katex/(동봉한 KaTeX 0.16: js, css, woff2 글꼴)와 figures/를 paper.html 옆에 둔다. embed=True면 KaTeX·글꼴·그림을
  모두 한 파일에 넣는다(data URI).
- 블록마다 id(블록 id), data-page, data-bbox를 달아 원문 위치와 잇는다(앱의 대조 화면용).
- 수식은 TeX 원문을 .math 요소에 두고 KaTeX가 그린다(자바스크립트가 꺼져 있으면 TeX가 그대로 보인다). 식 번호는 \tag 그대로.
- 표는 rowspan/colspan을 살린 table, 각주는 본문 참조가 있으면 끝의 각주 목록과 링크, 없으면 그 자리의 aside.
- arXiv 경로의 그림은 arxiv.org 주소라 인터넷이 있어야 보인다.
"""
from __future__ import annotations

import base64
import html as _html
import json
import re
from importlib import resources
from pathlib import Path

from ..core.document import Block, Document
from ..core.registry import register
from . import _inline, _layout, _texmath
from ._inline import N

_FONT_SRC = re.compile(r'src:url\(fonts/([^)]+?)\.woff2\) format\("woff2"\)(?:,url\([^)]+\) format\("[^"]+"\))*')
CSS = """
body{margin:0;background:#f6f6f3;color:#1d1d1f;font:16px/1.6 "Noto Serif","Times New Roman","Malgun Gothic",serif}
main{max-width:52rem;margin:0 auto;padding:2rem 1.5rem 4rem;background:#fff;box-shadow:0 0 0 1px #e4e4df}
header.meta{font:13px/1.5 system-ui,"Malgun Gothic",sans-serif;color:#666;border-bottom:1px solid #eee;margin-bottom:1.5rem;padding-bottom:.5rem}
h1.title{font-size:1.7rem;line-height:1.3;text-align:center;margin:.5rem 0 1.5rem}
h2,h3,h4,h5,h6{line-height:1.3;margin:1.6em 0 .5em}
p{margin:.6em 0;text-align:justify}
figure{margin:1.2em 0;text-align:center}
figure img{max-width:100%;max-height:70vh}
figcaption,.caption{font-size:.9em;color:#333;margin:.4em auto;max-width:46rem}
.missing{display:inline-block;border:1px dashed #aaa;padding:.6em 1em;font-size:.85em;color:#666}
.table-wrap{overflow-x:auto;margin:1em 0}
table{border-collapse:collapse;margin:.4em auto;font-size:.88em}
td,th{border:1px solid #ccc;padding:.25em .5em;vertical-align:top}
.math.display{display:block;text-align:center;margin:.8em 0;overflow-x:auto;overflow-y:hidden}
.equation{margin:.8em 0}
pre{background:#f4f4f0;padding:.8em;overflow-x:auto;font-size:.85em}
aside.footnote,section.footnotes{font-size:.85em;color:#444}
aside.footnote{border-top:1px solid #ddd;margin:.6em 0;padding-top:.3em}
ul.md-list{list-style:none;padding-left:1.2em}
ul.md-list>li>.marker{display:inline-block;min-width:2em}
ol.references{list-style:none;padding-left:0;font-size:.92em}
ol.references li{padding-left:2.5em;text-indent:-2.5em;margin:.3em 0}
.page-anchor{display:block;height:0}
"""
SCRIPT = """document.querySelectorAll('.math').forEach(function (el) {
  try { katex.render(el.textContent, el, {displayMode: el.classList.contains('display'), throwOnError: false, strict: 'ignore'}); }
  catch (e) {}
});"""


def esc(s: str) -> str:
    return _html.escape(s, quote=True)


def _vendor(name: str) -> bytes:
    return resources.files("paperparse.exporters").joinpath("vendor/katex/" + name).read_bytes()


def katex_css(embed: bool) -> str:
    css = _vendor("katex.min.css").decode("utf-8")

    def font(m: re.Match) -> str:
        if not embed:
            return f'src:url(fonts/{m.group(1)}.woff2) format("woff2")'
        data = base64.b64encode(_vendor(f"fonts/{m.group(1)}.woff2")).decode("ascii")
        return f'src:url(data:font/woff2;base64,{data}) format("woff2")'

    return _FONT_SRC.sub(font, css)


def copy_katex(outdir: Path) -> list[str]:
    d = outdir / "katex"
    (d / "fonts").mkdir(parents=True, exist_ok=True)
    (d / "katex.min.css").write_text(katex_css(False), encoding="utf-8")
    (d / "katex.min.js").write_bytes(_vendor("katex.min.js"))
    written = [str(d / "katex.min.css"), str(d / "katex.min.js")]
    for f in resources.files("paperparse.exporters").joinpath("vendor/katex/fonts").iterdir():
        if f.name.endswith(".woff2"):
            (d / "fonts" / f.name).write_bytes(f.read_bytes())
            written.append(str(d / "fonts" / f.name))
    return written


class _Ctx:
    def __init__(self, notes: dict[str, Block]):
        self.notes = notes
        self.order: list[str] = []  # 쓰인 각주 번호 차례


def math(tex: str, display: bool) -> str:
    if not display:
        tex = _texmath.split_tag(tex)[0]
    cls = "math display" if display else "math inline"
    return f'<span class="{cls}">{esc(tex)}</span>'


def inline(nodes: list[N], ctx: _Ctx) -> str:
    out = []
    for n in nodes:
        k = n.kind
        if k == "text":
            out.append(esc(n.text))
        elif k == "math":
            out.append(math(n.text, n.display))
        elif k in ("strong", "em", "sup", "sub", "u"):
            out.append(f"<{k}>" + inline(n.children, ctx) + f"</{k}>")
        elif k == "code":
            out.append("<code>" + esc(n.text) + "</code>")
        elif k == "link":
            out.append(f'<a href="{esc(n.url or "")}">' + (inline(n.children, ctx) or esc(n.url or "")) + "</a>")
        elif k == "image":
            out.append(f'<img src="{esc(n.url or "")}" alt="">')
        elif k == "br":
            out.append("<br>")
        elif k == "fnref":
            if n.text in ctx.notes:
                if n.text not in ctx.order:
                    ctx.order.append(n.text)
                f = esc(n.text)
                out.append(f'<sup class="fnref"><a href="#fn-{f}" id="fnref-{f}">{f}</a></sup>')
            else:
                out.append("<sup>" + esc(n.text) + "</sup>")
    return "".join(out)


def attrs(b: Block | None) -> str:
    if b is None:
        return ""
    a = [f'id="{esc(b.id)}"'] if b.id else []
    pages = b.pages()
    if pages:
        a.append(f'data-page="{pages[0]}"' + (f' data-pages="{",".join(map(str, pages))}"' if len(pages) > 1 else ""))
    if b.bbox:
        a.append(f'data-bbox="{esc(json.dumps([round(x, 4) for x in b.bbox]))}"')
    return (" " + " ".join(a)) if a else ""


def _list(items: list[_layout.ListItem], ctx: _Ctx) -> str:
    out = ['<ul class="md-list">']
    for it in items:
        inner = inline(_inline.parse(it.text), ctx)
        if it.children:
            inner += _list(it.children, ctx)
        out.append(f'<li><span class="marker">{esc(it.marker)}</span> {inner}</li>')
    out.append("</ul>")
    return "".join(out)


def paragraph(b: Block, ctx: _Ctx) -> str:
    parts = _layout.paragraph_parts(b.content)
    if len(parts) == 1 and parts[0].kind == "text":
        return f"<p{attrs(b)}>" + inline(_inline.parse(parts[0].text), ctx) + "</p>"
    inner = "".join(("<p>" + inline(_inline.parse(p.text), ctx) + "</p>") if p.kind == "text" else _list(p.items, ctx)
                    for p in parts)
    return f"<div{attrs(b)}>" + inner + "</div>"


def table(b: Block, ctx: _Ctx) -> str | None:
    rows = _layout.table_cells(b)
    if not rows:
        return None
    out = ["<table>"]
    for row in rows:
        out.append("<tr>")
        for c in row:
            tag = "th" if c.header else "td"
            span = (f' colspan="{c.colspan}"' if c.colspan > 1 else "") + (f' rowspan="{c.rowspan}"' if c.rowspan > 1 else "")
            out.append(f"<{tag}{span}>" + inline(c.nodes, ctx) + f"</{tag}>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def image(src: str | None, files: dict[str, str], embed_data: dict[str, str]) -> str:
    if src and src in embed_data:
        return f'<img src="{embed_data[src]}" alt="" loading="lazy">'
    if src and src in files:
        return f'<img src="{esc(files[src])}" alt="" loading="lazy">'
    if _layout.is_url(src):
        return f'<img src="{esc(src)}" alt="" loading="lazy">'
    return f'<span class="missing">[figure not included] {esc(src or "")}</span>'


def _caps(blocks: list[Block], ctx: _Ctx, tag: str = "figcaption") -> str:
    return "".join(f'<{tag} class="caption"{attrs(c)}>' + inline(_inline.parse(c.content), ctx) + f"</{tag}>"
                   for c in blocks if c.content)


def body(doc: Document, files: dict[str, str], embed_data: dict[str, str]) -> str:
    lay = _layout.layout(doc)
    ctx = _Ctx(lay.notes)
    parts: list[str] = []
    anchored = set()
    for it in lay.items:
        b = it.block
        if b is not None and b.page is not None and b.page not in anchored:
            anchored.add(b.page)
            parts.append(f'<span class="page-anchor" id="page-{b.page}" data-page="{b.page}"></span>')
        if it.kind == "references":
            items = []
            for i, r in enumerate(doc.references, 1):
                label, text = _layout.ref_label(r)
                lead = f'<span class="ref-label">[{esc(label)}]</span> ' if label else ""
                pg = f' data-page="{r.page}"' if r.page else ""
                items.append(f'<li id="ref-{i}"{pg}>' + lead + inline(_inline.parse(text), ctx) + "</li>")
            parts.append('<ol class="references">' + "".join(items) + "</ol>")
        elif it.kind == "title":
            parts.append(f'<h1 class="title"{attrs(b)}>' + inline(_inline.parse(b.content), ctx) + "</h1>")
        elif it.kind == "heading":
            lvl = max(2, min(6, b.level or 2))
            parts.append(f"<h{lvl}{attrs(b)}>" + inline(_inline.parse(b.content), ctx) + f"</h{lvl}>")
        elif it.kind == "paragraph":
            parts.append(paragraph(b, ctx))
        elif it.kind == "caption":
            parts.append(f'<p class="caption"{attrs(b)}>' + inline(_inline.parse(b.content), ctx) + "</p>")
        elif it.kind == "footnote":
            parts.append(f'<aside class="footnote"{attrs(b)}>' + inline(_inline.parse(b.content), ctx) + "</aside>")
        elif it.kind == "equation":
            parts.append(f'<div class="equation"{attrs(b)}>' + math(b.content, True) + "</div>")
        elif it.kind == "code":
            parts.append(f"<figure{attrs(b)}>" + _caps(it.above, ctx) + "<pre><code>" + esc(b.content) + "</code></pre>"
                         + _caps(it.below, ctx) + "</figure>")
        elif it.kind == "table":
            t = table(b, ctx)
            if t is None:
                src = b.extra.get("image_source")
                t = image(src, files, embed_data) if src else "<p>" + inline(_inline.parse(b.content), ctx) + "</p>"
            parts.append(f"<figure{attrs(b)}>" + _caps(it.above, ctx) + '<div class="table-wrap">' + t + "</div>"
                         + _caps(it.below, ctx) + "</figure>")
        elif it.kind == "figure":
            parts.append(f"<figure{attrs(b)}>" + _caps(it.above, ctx) + image(b.content, files, embed_data)
                         + _caps(it.below, ctx) + "</figure>")
    if ctx.order:
        notes = []
        for label in ctx.order:
            f = esc(label)
            notes.append(f'<li id="fn-{f}" value="{f if label.isdigit() else ""}">'
                         + inline(_inline.parse(lay.notes[label].content), ctx) + f' <a href="#fnref-{f}">↩</a></li>')
        parts.append('<section class="footnotes"><hr><ol>' + "".join(notes) + "</ol></section>")
    return "\n".join(parts)


def source(doc: Document) -> str:
    from .markdown import source_line

    return source_line(doc) + (f", {doc.meta.pages}쪽" if doc.meta.pages and doc.meta.route != "arxiv-html" else "")


def render(doc: Document, files: dict[str, str] | None = None, *, embed: bool = False, lang: str | None = None) -> str:
    """Document → HTML 글. embed면 KaTeX와 그림(자산 자료)을 넣는다."""
    files = files or {}
    embed_data: dict[str, str] = {}
    if embed:
        for b in doc.blocks:
            name = b.content if b.type == "figure" else b.extra.get("image_source") if b.type == "table" else None
            a = doc.asset(name) if name and not _layout.is_url(name) else None
            data = a.read() if a else None
            if data:
                mt = a.media_type or ("image/png" if name.lower().endswith(".png") else "image/jpeg")
                embed_data[name] = f"data:{mt};base64," + base64.b64encode(data).decode("ascii")
    text = body(doc, files, embed_data)
    if lang is None:
        lang = "ko" if re.search(r"[가-힯]", text) else "en"
    title = esc(_inline.plain(_inline.parse(doc.meta.title or "")) or "paper")
    if embed:
        head_katex = "<style>" + katex_css(True) + "</style>"
        tail_katex = "<script>" + _vendor("katex.min.js").decode("utf-8") + "</script>"
    else:
        head_katex = '<link rel="stylesheet" href="katex/katex.min.css">'
        tail_katex = '<script src="katex/katex.min.js"></script>'
    meta = f'<header class="meta">{esc(source(doc))}' + (f" · 경고 {len(doc.warnings)}" if doc.warnings else "") + "</header>"
    return (f'<!DOCTYPE html>\n<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{title}</title>\n'
            f'<meta name="generator" content="paperparse">\n{head_katex}\n<style>{CSS}</style>\n</head>\n<body>\n<main>\n'
            f"{meta}\n{text}\n</main>\n{tail_katex}\n<script>{SCRIPT}</script>\n</body>\n</html>\n")


@register("exporter", "html", label="HTML", extensions=[".html"],
          description="KaTeX로 수식을 그리는 혼자 서는 paper.html(오프라인, 블록마다 쪽·좌표 속성), embed면 한 파일",
          when="Use for human reading in a browser or for previews; block ids and data-page/data-bbox map back to the PDF.",
          tools=[], optional_tools=[], outputs=["html", "html_assets"],
          options={"embed": {"type": "bool", "default": False, "description": "KaTeX·글꼴·그림을 한 파일에 넣는다"}})
def export(doc: Document, outdir: Path, ctx=None, *, embed: bool = False) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    assets: list[str] = []
    files: dict[str, str] = {}
    if not embed:
        files = _layout.write_figures(doc, outdir)
        assets = copy_katex(outdir) + [str(outdir / f) for f in files.values()]
    path = outdir / "paper.html"
    path.write_text(render(doc, files, embed=embed), encoding="utf-8")
    return {"html": str(path), "html_assets": assets}
