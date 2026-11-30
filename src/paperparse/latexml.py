"""arXiv HTML(LaTeXML) → Markdown.

LaTeXML HTML에는 수식마다 원본 LaTeX(alttext, 매크로가 펼쳐진 것)와 식 번호 칸이 있다.
수식·표·그림·각주처럼 pandoc이 망가뜨리기 쉬운 부분은 자리표시자로 바꿔 두고, 나머지 글만 pandoc으로 바꾼 뒤 되돌려 넣는다.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, NavigableString, Tag

from .errors import ConversionError, PandocMissing

PANDOC_TO = ("markdown-raw_html-raw_attribute-fenced_divs-bracketed_spans-native_divs-native_spans"
             "-link_attributes-header_attributes-implicit_figures-smart-escaped_line_breaks")
_HOLD = re.compile(r"PPHOLD\d{5}X")
D = "$"


@dataclass
class Converted:
    markdown: str
    references: list[str] = field(default_factory=list)
    title: str | None = None
    errors: int = 0
    figures: int = 0
    tables: int = 0
    equations: int = 0
    body: str = ""  # 각주 정의를 붙이기 전의 본문
    notes: list[tuple[str, str]] = field(default_factory=list)  # (번호, 글)


def _unnest_text(m: re.Match) -> str:
    """\\text{3$\\times$3, 64} → \\text{3}\\times\\text{3, 64}: 수식 속 \\text 안의 $를 없앤다(Markdown이 $에서 수식을 끊는다)."""
    parts = m.group(1).split(D)
    out = []
    for i, p in enumerate(parts):
        if i % 2:
            out.append(p)
        elif p:
            out.append("\\text{" + p + "}")
    return "".join(out)


def _alt(m: Tag) -> str:
    a = m.get("alttext")
    if not a:
        ann = m.find("annotation", attrs={"encoding": "application/x-tex"})
        a = ann.get_text() if ann else m.get_text()
    a = re.sub(r"\\displaystyle\s*", "", a)
    if D in a:
        a = re.sub(r"\\text\{([^{}]*\$[^{}]*)\}", _unnest_text, a)
    return " ".join(a.split())


def _inline(m: Tag) -> str:
    return D + _alt(m) + D


def _text(el: Tag) -> str:
    return " ".join(el.get_text(" ").split())


def _outermost(tags: list[Tag], name: str, classes: list[str]) -> list[Tag]:
    out = []
    for t in tags:
        p = t.find_parent(name)
        nested = False
        while p is not None:
            if set(p.get("class", [])) & set(classes):
                nested = True
                break
            p = p.find_parent(name)
        if not nested:
            out.append(t)
    return out


def _display(rows: list[tuple[list[str], str | None]]) -> str:
    """식 번호가 붙은 표시 수식. 한 줄이면 칸을 그냥 잇고, 여러 줄이면 aligned로 칸을 &로 맞춘다."""
    tags = [t for _, t in rows if t]
    if len(rows) == 1:
        cells, tag = rows[0]
        return D + D + " ".join(cells) + (" \\tag{" + tag + "}" if tag else "") + D + D
    lines = []
    for cells, tag in rows:
        body = " & ".join(cells)
        if tag and len(tags) > 1:
            body += " \\qquad \\text{(" + tag + ")}"
        lines.append(body)
    out = D + D + "\\begin{aligned}" + " \\\\ ".join(lines) + "\\end{aligned}"
    if len(tags) == 1:
        out += " \\tag{" + tags[0] + "}"
    return out + D + D


def _table(tab: Tag) -> str:
    rows = []
    for tr in tab.find_all("tr"):
        if tr.find_parent("table") is not tab:
            continue
        cells = []
        for td in tr.find_all(["td", "th"], recursive=False):
            cells.append((_text(td), int(td.get("colspan", 1) or 1), int(td.get("rowspan", 1) or 1)))
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    spans = any(cs > 1 or rs > 1 for r in rows for _, cs, rs in r)
    if not spans and all(len(r) == len(rows[0]) for r in rows):
        esc = lambda s: s.replace("|", "\\|")
        lines = ["| " + " | ".join(esc(c) for c, _, _ in rows[0]) + " |", "|" + "---|" * len(rows[0])]
        lines += ["| " + " | ".join(esc(c) for c, _, _ in r) + " |" for r in rows[1:]]
        return "\n".join(lines)
    html = []
    for r in rows:
        tds = "".join(
            "<td" + (f' colspan="{cs}"' if cs > 1 else "") + (f' rowspan="{rs}"' if rs > 1 else "") + ">" + c + "</td>"
            for c, cs, rs in r)
        html.append("<tr>" + tds + "</tr>")
    return "<table>" + "".join(html) + "</table>"


_MATH_SPAN = re.compile(r"\$\$.+?\$\$|(?<![\\$])\$[^\n$]+?(?<![\\$])\$", re.S)


def tidy(md: str) -> str:
    """LaTeXML 흔적과 pandoc 이스케이프를 걷어 토큰을 줄인다."""
    md = re.sub(r"\\\\\[-?[\d.]+(?:pt|em|ex|mm)\]", r"\\\\", md)  # \\[-1.00006pt] → \\
    md = md.replace("\\begin{array}[]{", "\\begin{array}{")
    out, pos = [], 0
    for m in _MATH_SPAN.finditer(md):  # 수식 밖에서만 \[ \] 를 [ ] 로
        out.append(md[pos:m.start()].replace("\\[", "[").replace("\\]", "]"))
        out.append(m.group(0))
        pos = m.end()
    out.append(md[pos:].replace("\\[", "[").replace("\\]", "]"))
    md = "".join(out)
    md = re.sub(r"[ \t]+\n", "\n", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"


_LONE_MACRO = re.compile(r"\s*\\[A-Za-z@]+\*?\s*")


def drop_leftovers(art: Tag) -> int:
    """LaTeXML이 풀지 못한 매크로 흔적을 걷는다: ltx_ERROR 조각(정의 안 된 \\workshoptitle 같은 것)과, 수식·코드 밖에서
    매크로 이름 하나만 남은 글 조각. 수식은 이미 자리표시자라 건드리지 않는다. 걷은 수."""
    n = 0
    for el in art.select(".ltx_ERROR"):
        el.decompose()
        n += 1
    for s in list(art.find_all(string=_LONE_MACRO)):
        if not isinstance(s, NavigableString) or not _LONE_MACRO.fullmatch(str(s)):
            continue
        if s.find_parent(["code", "pre", "math"]) or s.find_parent(class_=["ltx_listing", "ltx_verbatim"]):
            continue
        s.replace_with(" ")
        n += 1
    for p in art.select("div.ltx_para, p.ltx_p"):  # 흔적만 있던 문단은 통째로
        if not p.get_text(strip=True) and not p.find(["img", "table", "figure"]):
            p.decompose()
    return n


def convert(html: str, arxiv_id: str, *, pandoc: str = "pandoc", timeout: int = 120) -> Converted:
    soup = BeautifulSoup(html, "lxml")
    art = soup.select_one("article.ltx_document")
    if art is None:
        raise ConversionError("article.ltx_document가 없다")
    conv = Converted(markdown="", errors=len(art.select(".ltx_ERROR")))
    holds: dict[str, str] = {}
    base = "https://arxiv.org/html/" + arxiv_id

    def hold(text: str, block: bool = False):
        key = "PPHOLD%05dX" % len(holds)
        holds[key] = text
        if block:
            p = soup.new_tag("p")
            p.string = key
            return p
        return NavigableString(key)

    for sel in ("nav", "footer", "script", "style", "button", ".ltx_page_navbar", ".ltx_TOC", ".ltx_page_footer"):
        for el in art.select(sel):
            el.decompose()
    h = art.select_one("h1.ltx_title_document")
    conv.title = _text(h) if h else None
    for h6 in art.select("h6.ltx_title_abstract"):
        h6.name = "h2"

    # 참고문헌: 따로 모으고 본문에는 안내 한 줄만 둔다.
    for bib in art.select("section.ltx_bibliography"):
        for li in bib.select("li.ltx_bibitem"):
            for m in li.select("math"):
                m.replace_with(_inline(m))
            conv.references.append(_text(li))
        head = soup.new_tag("h2")
        head.string = "References"
        bib.replace_with(head)
        head.insert_after(hold(f"*References: {len(conv.references)} entries in references.md*", block=True))

    # 저자 칸의 \footnotemark(같은 각주를 다시 가리키는 표시일 뿐, 내용 없음): 걷는다
    for note in art.select("span.ltx_note.ltx_role_footnotemark"):
        note.decompose()
    # 각주와 저자 \thanks: 본문에는 [^n], 내용은 문서 끝으로. 같은 표시·같은 글은 한 번만, 표시가 겹치면 번호를 덧붙인다.
    notes = []
    seen: dict[str, str] = {}
    for note in art.select("span.ltx_note.ltx_role_footnote, span.ltx_note.ltx_role_thanks"):
        mark = note.select_one("sup.ltx_note_mark")
        n = mark.get_text(strip=True) if mark else ""
        n = n or str(len(notes) + 1)
        content = note.select_one("span.ltx_note_content")
        text = ""
        if content:
            for s in content.select("sup.ltx_note_mark, span.ltx_tag_note, span.ltx_note_type"):
                s.decompose()
            for m in content.select("math"):
                m.replace_with(_inline(m))
            text = _text(content)
        if seen.get(n) == text:
            note.replace_with(hold(f"[^{n}]"))
            continue
        if n in seen:
            k = 2
            while f"{n}{k}" in seen:
                k += 1
            n = f"{n}{k}"
        seen[n] = text
        notes.append((n, text))
        note.replace_with(hold(f"[^{n}]"))

    # 표시 수식(식 번호 포함)
    eq_classes = ["ltx_equationgroup", "ltx_equation"]
    for tbl in _outermost(art.select("table.ltx_equationgroup, table.ltx_equation"), "table", eq_classes):
        rows = []
        for tr in tbl.find_all("tr"):
            maths = [_alt(m) for m in tr.find_all("math")]
            if not maths:
                continue
            tag = tr.select_one(".ltx_tag_equation")
            rows.append((maths, tag.get_text(strip=True).strip("()") if tag else None))
        if rows:
            conv.equations += 1
            tbl.replace_with(hold(_display(rows), block=True))
        else:
            tbl.decompose()

    for m in art.select("math"):
        a = _alt(m)
        m.replace_with(hold(D + D + a + D + D if m.get("display") == "block" else D + a + D))

    for tab in _outermost(art.select("table.ltx_tabular"), "table", ["ltx_tabular"]):
        conv.tables += 1
        tab.replace_with(hold(_table(tab), block=True))

    for svg in art.select("svg"):
        svg.decompose()

    for fig in _outermost(art.select("figure.ltx_figure"), "figure", ["ltx_figure"]):
        cap = fig.find("figcaption")
        captext = _text(cap) if cap else ""
        lines = ["![](" + base + "/" + img["src"] + ")" for img in fig.select("img") if img.get("src")]
        conv.figures += 1
        fig.replace_with(hold("\n\n".join(lines + ([captext] if captext else [])), block=True))

    for fig in art.select("figure.ltx_table"):
        cap = fig.find("figcaption")
        captext = _text(cap) if cap else ""
        if cap:
            cap.decompose()
        inner = _HOLD.findall(fig.get_text(" "))
        fig.replace_with(hold("\n\n".join([captext] + [holds[k] for k in inner]), block=True))

    for lst in art.select("div.ltx_listing"):
        lines = [_text(l) for l in lst.select("div.ltx_listingline")]
        lst.replace_with(hold("\n".join(l for l in lines if l), block=True))

    for a in art.select("a"):
        a.unwrap()

    drop_leftovers(art)

    try:
        res = subprocess.run([pandoc, "-f", "html", "-t", PANDOC_TO, "--wrap=none"], input=str(art),
                             capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise ConversionError("pandoc 시간 초과") from e
    except FileNotFoundError as e:
        raise PandocMissing(f"pandoc을 찾을 수 없다(PATH에 pandoc 필요): {pandoc}") from e
    if res.returncode != 0:
        raise ConversionError("pandoc 실패: " + res.stderr[-300:])
    md = res.stdout
    for _ in range(6):
        new = _HOLD.sub(lambda m: holds[m.group(0)], md)
        if new == md:
            break
        md = new
    md = tidy(md)
    conv.body = md
    conv.notes = notes
    if notes:
        md += "\n" + "\n".join(f"[^{n}]: {t}" for n, t in notes) + "\n"
    conv.markdown = md
    return conv
