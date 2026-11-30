r"""Document → paper.tex + figures/ (XeLaTeX로 컴파일).

- 글자는 LaTeX 특수 문자를 이스케이프하고, 수식은 _texmath로 다듬어 넣는다. 고칠 수 없는 수식은 \texttt로 원문을 보인다.
- 인라인: **굵게**/<strong> → \textbf, *기울임*/<em> → \emph, <sup>/<sub> → \textsuperscript/\textsubscript, 링크 → \href, <br> → \newline.
- 식 번호는 \tag(equation*), 표는 tabular/tabularx(+ \multicolumn·\multirow, 넓으면 줄임), 그림은 \includegraphics(+ \caption*).
  캡션은 원문 글(“Figure 3: …”)을 그대로 쓰므로 번호를 새로 매기지 않는다. 떠다니지 않게 [H]로 둔다.
- 각주: 본문에서 참조되면(arXiv) 그 자리의 \footnote, 참조가 없으면(MinerU) 번호를 살려 \footnotetext.
- 참고문헌은 thebibliography(원래 꼬리표 [12]를 \bibitem[12]로).
- 한글이 있으면 kotex(XeTeX-ko)와 한글 글꼴(기본 Malgun Gothic).
- body_only=True면 본문 조각만(\begin{document} 없이) 쓰고 필요한 패키지는 머리 주석에 적는다.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..core.document import Block, Document
from ..core.registry import register
from . import _inline, _layout, _texmath
from ._inline import N

_HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
_SPECIAL = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#", "^": r"\^{}",
            "_": r"\_", "%": r"\%", "~": r"\textasciitilde{}", "\ufffd": "?", "\n": " ", "†": r"\textdagger{}",
            "‡": r"\ensuremath{\ddagger}", "\u200b": "", "\u2003": r"\quad{}", "\u2002": r"\enskip{}", "\u2009": r"\,", "\u200a": r"\,"}
# 본문 글꼴(Latin Modern)에 없는 수학 기호·그리스 문자는 수식으로
_TEXT_MATH = {c: v.strip() for c, v in _texmath.UNICODE.items()
              if v.startswith("\\") and c not in "\u00a0\u2009\u2002\u2003\u200b°·µÅ†"}
_HEAD = {2: "section", 3: "subsection", 4: "subsubsection", 5: "paragraph", 6: "subparagraph"}
PACKAGES = ["fontspec", "geometry", "amsmath", "amssymb", "bm", "mathrsfs", "upgreek", "graphicx", "booktabs",
            "multirow", "makecell", "tabularx", "array", "float", "caption", "xcolor", "hyperref", "kotex(한글이 있을 때)"]


_SCRIPTS = {**{chr(0x2080 + i): ("sub", str(i)) for i in range(10)}, **{c: ("sup", str(i)) for i, c in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")},
            "⁺": ("sup", "+"), "⁻": ("sup", "-"), "₊": ("sub", "+"), "₋": ("sub", "-"), "ₑ": ("sub", "e"), "ₓ": ("sub", "x"),
            "ᵢ": ("sub", "i"), "ⱼ": ("sub", "j"), "ₙ": ("sub", "n"), "ₘ": ("sub", "m"), "ₖ": ("sub", "k"), "ⁿ": ("sup", "n")}


def escape(text: str) -> str:
    out = []
    for c in text:
        if "\ue000" <= c <= "\uf8ff":
            continue  # 사용자 영역 글자(Symbol 글꼴의 괄호 조각 등)는 글꼴에 없다
        if c in _SCRIPTS:
            kind, v = _SCRIPTS[c]
            out.append(("\\textsubscript{" if kind == "sub" else "\\textsuperscript{") + v + "}")
        elif c in _SPECIAL:
            out.append(_SPECIAL[c])
        elif c in _TEXT_MATH:
            out.append("\\ensuremath{" + _TEXT_MATH[c] + "}")
        else:
            out.append(c)
    return "".join(out)


def escape_url(url: str) -> str:
    url = url.replace("\\", "%5C").replace("{", "%7B").replace("}", "%7D").replace("^", "%5E").replace(" ", "%20")
    return url.replace("%", r"\%").replace("#", r"\#").replace("&", r"\&").replace("\\%5C", "%5C")


class _Ctx:
    def __init__(self, notes: dict[str, Block]):
        self.notes = notes
        self.cmds: set[str] = set()
        self.pending: list[str] = []  # 표·캡션 안에서 못 쓴 각주 → 뒤에 \footnotetext로
        self.used_notes: set[str] = set()


def math(tex: str, ctx: _Ctx, *, display: bool = False, inline_only: bool = False) -> str:
    body, tag = _texmath.split_tag(tex)
    s = _texmath.sanitize(body)
    if s is None:
        raw = r"\texttt{" + escape(" ".join(body.split())) + "}"
        return raw if not display or inline_only else "\n\\begin{center}" + raw + "\\end{center}\n"
    ctx.cmds |= _texmath.commands(s)
    if display and not inline_only:
        if tag:
            return "\n\\begin{equation*}\n" + s + "\n\\tag{" + escape(tag) + "}\n\\end{equation*}\n"
        return "\n\\[\n" + s + "\n\\]\n"
    if display:
        return "$\\displaystyle " + s + "$"
    return "$" + s + "$"


def inline(nodes: list[N], ctx: _Ctx, *, cell: bool = False, moving: bool = False) -> str:
    """노드 → LaTeX. cell: 표 칸 안(표시 수식·줄바꿈 없음), moving: 캡션·제목 안(각주는 위첨자로)."""
    out = []
    for n in nodes:
        k = n.kind
        if k == "text":
            out.append(escape(n.text))
        elif k == "math":
            out.append(math(n.text, ctx, display=n.display, inline_only=cell or moving))
        elif k == "strong":
            out.append(r"\textbf{" + inline(n.children, ctx, cell=cell, moving=moving) + "}")
        elif k == "em":
            out.append(r"\emph{" + inline(n.children, ctx, cell=cell, moving=moving) + "}")
        elif k == "u":
            out.append(r"\underline{" + inline(n.children, ctx, cell=cell, moving=moving) + "}")
        elif k == "sup":
            out.append(r"\textsuperscript{" + inline(n.children, ctx, cell=cell, moving=moving) + "}")
        elif k == "sub":
            out.append(r"\textsubscript{" + inline(n.children, ctx, cell=cell, moving=moving) + "}")
        elif k == "code":
            out.append(r"\texttt{" + escape(n.text) + "}")
        elif k == "link":
            text = inline(n.children, ctx, cell=cell, moving=moving) or escape(n.url or "")
            out.append(r"\href{" + escape_url(n.url or "") + "}{" + text + "}")
        elif k == "image":
            out.append(r"\href{" + escape_url(n.url or "") + "}{[image]}")
        elif k == "br":
            out.append(" " if cell else r"\newline{}")
        elif k == "fnref":
            note = ctx.notes.get(n.text)
            if note is None or n.text in ctx.used_notes:
                out.append(r"\textsuperscript{" + escape(n.text) + "}")
                continue
            ctx.used_notes.add(n.text)
            body = inline(_inline.parse(note.content), ctx, moving=True)
            if cell or moving:
                mark = n.text if n.text.isdigit() else None
                out.append(r"\textsuperscript{" + escape(n.text) + "}")
                ctx.pending.append(r"\footnotetext" + (f"[{mark}]" if mark else "") + "{" + body + "}")
            else:
                out.append((r"\footnote[" + n.text + "]{" if n.text.isdigit() else r"\footnote{") + body + "}")
    return "".join(out)


def _flush_pending(ctx: _Ctx) -> str:
    if not ctx.pending:
        return ""
    s = "\n".join(ctx.pending) + "\n"
    ctx.pending.clear()
    return s


_NOTE_MARK = re.compile(r"^\s*(?:<sup>\s*([^<]{1,6})\s*</sup>|\$\s*\^\s*\{?\s*([^{}$]{1,6}?)\s*\}?\s*\$|(\d{1,3})(?=\s|[A-Z]))\s*")


def footnote(b: Block, ctx: _Ctx) -> str:
    """흐름 속 각주(참조 없음). 꼬리표가 숫자면 그 번호의 \footnotetext, 아니면 꼬리표를 글에 남긴 번호 없는 각주."""
    text = b.content
    m = _NOTE_MARK.match(text)
    mark = (m.group(1) or m.group(2) or m.group(3)).strip() if m else (b.label or "")
    rest = text[m.end():] if m else text
    body = inline(_inline.parse(rest), ctx, moving=True)
    if mark.isdigit():
        return r"\footnotetext[" + mark + "]{" + body + "}\n"
    lead = (r"\textsuperscript{" + escape(mark) + "}") if mark else ""
    return r"{\renewcommand{\thefootnote}{}\footnotetext{" + lead + body + "}}\n"


def _captions(blocks: list[Block], ctx: _Ctx) -> str:
    return "".join(r"\caption*{" + inline(_inline.parse(c.content), ctx, moving=True) + "}\n" for c in blocks if c.content)


def table(b: Block, ctx: _Ctx) -> str | None:
    rows = _layout.table_cells(b)
    if not rows:
        return None
    g = _layout.place(rows)
    widths = [0] * g.ncols
    for row in g.rows:
        for c, cell in row:
            if cell.colspan == 1 and c < g.ncols:
                widths[c] = max(widths[c], len(cell.text))
    wide = sum(widths) > 110 and max(widths) > 25
    if wide:
        spec = "".join(r">{\raggedright\arraybackslash}X" if w > 25 else "l" for w in widths)
        begin, end = r"\begin{tabularx}{\linewidth}{" + spec + "}", r"\end{tabularx}"
    else:
        begin, end = r"\begin{tabular}{" + "l" * g.ncols + "}", r"\end{tabular}"
    lines = [begin, r"\toprule"]
    for r, row in enumerate(g.rows):
        starts = {c: cell for c, cell in row}
        parts, c = [], 0
        while c < g.ncols:
            if c in starts:
                cell = starts[c]
                span = min(cell.colspan, g.ncols - c)
                body = inline(cell.nodes, ctx, cell=True)
                if cell.rowspan > 1:
                    body = r"\multirow{" + str(cell.rowspan) + "}{" + ("=" if wide and widths[c] > 25 and span == 1 else "*") + "}{" + body + "}"
                if span > 1:
                    body = r"\multicolumn{" + str(span) + "}{c}{" + body + "}"
                parts.append(body)
                c += span
            elif (r, c) in g.covered:
                start, cell = g.covered[(r, c)]
                span = min(cell.colspan - (c - start), g.ncols - c)
                parts.append(r"\multicolumn{" + str(span) + "}{c}{}" if span > 1 else "")
                c += span
            else:
                parts.append("")
                c += 1
        lines.append(" & ".join(parts) + r" \\")
        if g.header_rows and r == g.header_rows - 1:
            lines.append(r"\midrule")
    lines += [r"\bottomrule", end]
    body = "\n".join(lines)
    if not wide:
        body = r"\resizebox{\ifdim\width>\linewidth\linewidth\else\width\fi}{!}{%" + "\n" + body + "\n}"
    return body


def image(src: str | None, files: dict[str, str]) -> str:
    if src and src in files:
        return r"\includegraphics[width=\linewidth,height=0.42\textheight,keepaspectratio]{" + files[src] + "}"
    shown = escape(src or "(no image)")
    link = (r"\href{" + escape_url(src) + "}{" + r"\texttt{" + shown + "}}") if _layout.is_url(src) else r"\texttt{" + shown + "}"
    return r"\fbox{\parbox{0.8\linewidth}{\centering\small [figure not included] \\ " + link + "}}"


def _ref_text(doc: Document, ctx: _Ctx) -> str:
    if not doc.references:
        return ""
    items, widest = [], "99"
    for i, r in enumerate(doc.references, 1):
        label, text = _layout.ref_label(r)
        body = inline(_inline.parse(text), ctx, moving=True)
        if label:
            items.append(r"\bibitem[" + escape(label).replace("]", "{]}") + "]{ref" + str(i) + "} " + body)
            if len(label) > len(widest):
                widest = label
        else:
            items.append(r"\bibitem{ref" + str(i) + "} " + body)
    return ("\\begingroup\\renewcommand{\\section}[2]{}%\n\\begin{thebibliography}{" + escape(widest) + "}\n"
            + "\n".join(items) + "\n\\end{thebibliography}\n\\endgroup\n")


def _items(items: list[_layout.ListItem], ctx: _Ctx, depth: int = 1) -> str:
    out = ["\\begin{itemize}"]
    for it in items:
        out.append("\\item[" + escape(it.marker).replace("]", "{]}") + "] " + inline(_inline.parse(it.text), ctx))
        if it.children:
            out.append(_items(it.children, ctx, depth + 1) if depth < 4 else
                       "\\newline{}" + "\\newline{}".join(escape(c.marker) + " " + inline(_inline.parse(c.text), ctx)
                                                    for c in it.children))
    out.append("\\end{itemize}")
    return "\n".join(out)


def paragraph(text: str, ctx: _Ctx) -> str:
    out = []
    for p in _layout.paragraph_parts(text):
        out.append(inline(_inline.parse(p.text), ctx) if p.kind == "text" else _items(p.items, ctx))
    return "\n\n".join(out)


def body(doc: Document, files: dict[str, str], ctx: _Ctx) -> str:
    lay = _layout.layout(doc)
    ctx.notes = lay.notes
    parts: list[str] = []
    for it in lay.items:
        b = it.block
        if it.kind == "references":
            parts.append(_ref_text(doc, ctx))
            continue
        if it.kind == "title":
            parts.append(r"{\centering\LARGE\bfseries " + inline(_inline.parse(b.content), ctx, moving=True)
                         + r"\par}\bigskip" + "\n" + _flush_pending(ctx))
        elif it.kind == "heading":
            cmd = _HEAD.get(max(2, min(6, b.level or 2)))
            parts.append("\\" + cmd + "*{" + inline(_inline.parse(b.content), ctx, moving=True) + "}\n" + _flush_pending(ctx))
        elif it.kind == "paragraph":
            parts.append(paragraph(b.content, ctx) + "\n" + _flush_pending(ctx))
        elif it.kind == "caption":
            parts.append(r"\begin{center}\small " + inline(_inline.parse(b.content), ctx, moving=True)
                         + r"\end{center}" + "\n" + _flush_pending(ctx))
        elif it.kind == "footnote":
            parts.append(footnote(b, ctx))
        elif it.kind == "equation":
            parts.append(math(b.content, ctx, display=True).strip() + "\n")
        elif it.kind == "code":
            code = b.content.replace("\\end{verbatim}", "\\end {verbatim}")
            inner = "\\begin{verbatim}\n" + code + "\n\\end{verbatim}\n"
            if it.above or it.below:
                inner = "\\begin{figure}[H]\n" + _captions(it.above, ctx) + inner + _captions(it.below, ctx) + "\\end{figure}\n"
            parts.append(inner + _flush_pending(ctx))
        elif it.kind == "table":
            t = table(b, ctx)
            if t is None:
                src = b.extra.get("image_source")
                t = image(src, files) if src else (inline(_inline.parse(b.content), ctx) if b.content else "")
            parts.append("\\begin{table}[H]\n\\centering\n" + _captions(it.above, ctx) + t + "\n"
                         + _captions(it.below, ctx) + "\\end{table}\n" + _flush_pending(ctx))
        elif it.kind == "figure":
            parts.append("\\begin{figure}[H]\n\\centering\n" + _captions(it.above, ctx) + image(b.content, files) + "\n"
                         + _captions(it.below, ctx) + "\\end{figure}\n" + _flush_pending(ctx))
    return "\n".join(p for p in parts if p.strip())


def preamble(doc: Document, ctx: _Ctx, *, korean: bool, hangul_font: str, main_font: str | None) -> str:
    title = escape(doc.meta.title or "")
    lines = [
        r"\documentclass[10pt,a4paper]{article}",
        r"\usepackage[margin=2.2cm]{geometry}",
        r"\usepackage{fontspec}",
    ]
    if main_font:
        lines.append(r"\setmainfont{" + main_font + "}")
    lines += [
        r"\usepackage{amsmath,amssymb,bm,mathrsfs,upgreek}",
        r"\usepackage{graphicx}",
        r"\usepackage{booktabs,multirow,makecell,tabularx,array}",
        r"\usepackage{float}",
        r"\usepackage[font=small,skip=4pt]{caption}",
        r"\usepackage{xcolor}",
    ]
    if korean:
        lines += [r"\usepackage{kotex}", r"\setmainhangulfont{" + hangul_font + "}",
                  r"\setsanshangulfont{" + hangul_font + "}", r"\setmonohangulfont{" + hangul_font + "}"]
    lines += [
        r"\usepackage[hidelinks]{hyperref}",
        r"\hypersetup{pdftitle={" + title + "}}" if title else "",
        r"\setlength{\parskip}{0.4em}",
        r"\setlength{\parindent}{0pt}",
        r"\sloppy",
        r"\emergencystretch=3em",
    ]
    lines.append("% 수식에 쓰였지만 정의되지 않은 명령은 글자로 보인다(정의된 명령에는 영향 없음)")
    for name in sorted(ctx.cmds):
        lines.append(r"\providecommand{\%s}{\ensuremath{\mathrm{%s}}}" % (name, name))
    return "\n".join(l for l in lines if l) + "\n"


def render(doc: Document, files: dict[str, str] | None = None, *, body_only: bool = False, korean: str | bool = "auto",
           hangul_font: str = "Malgun Gothic", main_font: str | None = None) -> str:
    """Document → LaTeX 글(파일은 쓰지 않음). files: 자산 이름 → 그림 경로."""
    ctx = _Ctx({})
    text = body(doc, files or {}, ctx)
    if korean == "auto":
        use_ko = bool(_HANGUL.search(text))
    else:
        use_ko = bool(korean) and korean != "false"
    if body_only:
        return ("% paperparse LaTeX 본문 조각. 필요한 패키지: " + ", ".join(PACKAGES) + "\n"
                + "% 수식 대비 정의: " + " ".join(r"\providecommand{\%s}{\ensuremath{\mathrm{%s}}}" % (c, c) for c in sorted(ctx.cmds)) + "\n\n"
                + text + "\n")
    return preamble(doc, ctx, korean=use_ko, hangul_font=hangul_font, main_font=main_font) + "\n\\begin{document}\n\n" + text + "\n\\end{document}\n"


@register("exporter", "latex", label="LaTeX", extensions=[".tex"],
          description="XeLaTeX로 컴파일되는 paper.tex와 figures/(표는 tabular, 식 번호 \\tag, 참고문헌 thebibliography, 한글 kotex)",
          when="Use to edit or re-typeset the paper in LaTeX, or to get a PDF via xelatex; body_only for pasting into another .tex.",
          tools=[], optional_tools=["xelatex"], outputs=["latex", "latex_figures"],
          options={"body_only": {"type": "bool", "default": False, "description": "본문 조각만(머리말·\\begin{document} 없이)"},
                   "korean": {"type": "auto|bool", "default": "auto", "description": "kotex 사용(auto: 한글이 있으면)"},
                   "hangul_font": {"type": "str", "default": "Malgun Gothic", "description": "한글 글꼴"},
                   "main_font": {"type": "str|null", "default": None, "description": "본문 글꼴(없으면 Latin Modern)"}})
def export(doc: Document, outdir: Path, ctx=None, *, body_only: bool = False, korean: str | bool = "auto",
           hangul_font: str = "Malgun Gothic", main_font: str | None = None) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    files = _layout.write_figures(doc, outdir)
    path = outdir / "paper.tex"
    path.write_text(render(doc, files, body_only=body_only, korean=korean, hangul_font=hangul_font, main_font=main_font),
                    encoding="utf-8")
    return {"latex": str(path), "latex_figures": [str(outdir / f) for f in files.values()]}
