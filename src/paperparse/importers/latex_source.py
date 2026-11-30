r"""LaTeX 원본(arXiv e-print 또는 로컬 .tex·폴더·zip·tar.gz) → Document.

texsource로 풀고 펼치고 걷은 본문을 pandoc JSON AST로 바꾼 뒤 그 AST를 걸어 블록을 만든다.
- 표시 수식은 원본 LaTeX 그대로(pandoc이 \newcommand 매크로를 펼친다). 식 번호는 LaTeX처럼 센다(equation·align 줄마다,
  \nonumber·\notag 빼고, \tag{…}는 그대로). 한 줄이면 \tag{n}, 여러 줄이면 aligned/gathered에 줄마다 \qquad\text{(n)}.
- \ref·\eqref는 위에서 센 번호(식, 그림, 표, 절)로 바꾼다. \cite는 .bbl 순서의 번호 [n](natbib 저자-연도 이름표면 (저자, 연도)).
- 그림은 원본 폴더의 파일을 자산으로 담는다(PNG·JPG 그대로, PDF는 첫 쪽을 PNG로). EPS는 그리지 못해 경고만.
- 표는 셀 합치기가 없으면 파이프 표, 있으면 HTML 표. 캡션은 'Figure n: …', 'Table n: …' 블록(parent로 본 블록).
- 참고문헌은 references로(본문에는 안내 한 줄), 각주는 [^n]과 문서 끝 footnote 블록.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from .. import texsource
from ..core.document import Asset, Block, Document, Meta, Reference
from ..core.registry import register
from ..core.tables import grid
from ..errors import LatexConversionFailed

SOURCE = "latex"
D = "$"
QUOTES = {"SingleQuote": ("‘", "’"), "DoubleQuote": ("“", "”")}
NUMBERED = {"equation", "align", "gather", "multline", "eqnarray", "flalign", "alignat"}
MULTI_ROW = {"align": "aligned", "eqnarray": "aligned", "flalign": "aligned", "alignat": "alignedat",
             "gather": "gathered", "multline": "gathered"}
_ENV = re.compile(r"^\s*\\begin\{(\w+)(\*?)\}(\{[^{}]*\})?(.*)\\end\{\1\*?\}\s*$", re.S)
_LABEL = re.compile(r"\\label\s*\{([^{}]*)\}")
_TAG = re.compile(r"\\tag\*?\s*\{([^{}]*)\}")
_COUNTER = re.compile(r"\\(addtocounter|setcounter)\s*\{[^{}]*\}\s*\{[^{}]*\}|\\(stepcounter|refstepcounter)\s*\{[^{}]*\}")
_REF = re.compile("\x00REF\x01([^\x01\x00]*)\x01([^\x01\x00]*)\x01([^\x01\x00]*)\x00")
_NATBIB = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*(.*)$", re.S)
TICK = "@@TICK@@"


def _split_rows(body: str) -> list[str]:
    """맨 위 단계의 \\\\ 로 줄을 나눈다(중괄호·안쪽 환경 속은 그대로)."""
    rows, depth, env, start, i = [], 0, 0, 0, 0
    while i < len(body):
        c = body[i]
        if c == "\\":
            if body.startswith("\\begin", i):
                env += 1
            elif body.startswith("\\end", i):
                env -= 1
            elif body.startswith("\\\\", i) and depth == 0 and env == 0:
                rows.append(body[start:i])
                j = i + 2
                m = re.match(r"\s*\[[^\]]*\]", body[j:])  # \\[2pt]
                if m:
                    j += m.end()
                start = i = j
                continue
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        i += 1
    rows.append(body[start:])
    return rows


def _unnest_text(s: str) -> str:
    """\\text{a $x$ b} → \\text{a }x\\text{ b}(Markdown이 $에서 수식을 끊지 않게)."""

    def fix(m: re.Match) -> str:
        parts = m.group(1).split(D)
        return "".join(p if k % 2 else ("\\text{" + p + "}" if p else "") for k, p in enumerate(parts))

    return re.sub(r"\\text\{([^{}]*\$[^{}]*)\}", fix, s) if D in s else s


def _math(s: str) -> str:
    s = _LABEL.sub("", s)
    s = s.replace("\\displaystyle", "")
    return _unnest_text(" ".join(s.split()))


def _attr_kv(attr) -> dict:
    return dict(attr[2]) if attr and len(attr) > 2 else {}


class _Walker:
    def __init__(self, src: texsource.Source, doc: Document, ast_meta: dict):
        self.src = src
        self.doc = doc
        self.meta = ast_meta
        self.notes: list[tuple[str, str]] = []
        self.eq_no = 0
        self.fig_no = 0
        self.tab_no = 0
        self.labels: dict[str, str] = {}  # \label → 번호
        self.sec = [0] * 6
        self.appendix = False
        self.bib_placed = False
        self.cite: dict[str, dict] = {}
        self.counts = {"figures": 0, "tables": 0, "equations": 0, "inline_math": 0, "images": 0}
        self.warnings: list[str] = []
        self.asset_names: set[str] = set()
        self.image_cache: dict[str, str] = {}
        self.tenv: dict | None = None  # 지금 table 환경 안: {"caps": [캡션 블록], "tables": [표 블록]}

    # 글(인라인) --------------------------------------------------------------------
    def inl(self, xs, *, breaks: bool = False) -> str:
        parts: list[str] = []
        prev_math = False
        for x in xs or []:
            s = self.one(x, breaks)
            is_math = x.get("t") == "Math" and x["c"][0]["t"] == "InlineMath"
            if is_math and prev_math and parts:  # $a$b$ → $a b$ (Markdown이 $로 읽지 않게)
                parts[-1] = parts[-1][:-1] + " " + s[1:]
            else:
                parts.append(s)
            prev_math = is_math
        return re.sub(r"[ \t]{2,}", " ", "".join(parts))

    def one(self, x: dict, breaks: bool) -> str:
        t, c = x.get("t"), x.get("c")
        if t == "Str":
            return c.replace("\u00a0", " ")  # ~ (붙는 빈칸)
        if t in ("Space", "SoftBreak"):
            return " "
        if t == "LineBreak":
            return "\n" if breaks else " "
        if t == "Emph":
            s = self.inl(c).strip()
            return f"*{s}*" if s else ""
        if t == "Strong":
            s = self.inl(c).strip()
            return f"**{s}**" if s else ""
        if t in ("Underline", "SmallCaps", "Span"):
            return self.inl(c[1] if t == "Span" else c)
        if t == "Strikeout":
            return "~~" + self.inl(c) + "~~"
        if t == "Superscript":
            s = self.inl(c).strip()
            return "^" + s + "^" if s else ""
        if t == "Subscript":
            s = self.inl(c).strip()
            return "~" + s + "~" if s else ""
        if t == "Quoted":
            a, b = QUOTES.get(c[0]["t"], ("“", "”"))
            return a + self.inl(c[1]) + b
        if t == "Code":
            return TICK + c[1] + TICK
        if t == "Math":
            self.counts["inline_math"] += 1
            body = _math(c[1])
            return D + D + body + D + D if c[0]["t"] == "DisplayMath" else D + body + D
        if t == "Cite":
            return self.cite_text(c[0])
        if t == "Link":
            attr, text, (url, _title) = c
            if url.startswith("#"):
                kv = _attr_kv(attr)
                fallback = self.inl(text).strip()
                return f"\x00REF\x01{kv.get('reference-type', 'ref')}\x01{kv.get('reference', url[1:])}\x01{fallback}\x00"
            s = self.inl(text).strip()
            return f"<{url}>" if not s or s == url else f"[{s}]({url})"
        if t == "Note":
            n = str(len(self.notes) + 1)
            self.notes.append((n, self.flat(c)))
            return f"[^{n}]"
        return ""  # Image(문단 속), RawInline 등

    def flat(self, blocks) -> str:
        """블록 목록 → 한 줄 글(각주, 표 칸, 캡션)."""
        parts = []
        for b in blocks or []:
            t, c = b.get("t"), b.get("c")
            if t in ("Plain", "Para"):
                parts.append(self.inl(c).strip())
            elif t in ("BulletList", "OrderedList"):
                parts.append(self.list_md(b).replace("\n", " "))
            elif t in ("Div", "BlockQuote"):
                parts.append(self.flat(c[1] if t == "Div" else c))
            elif t == "LineBlock":
                parts.append(" ".join(self.inl(l) for l in c))
            elif t == "CodeBlock":
                parts.append(TICK + c[1] + TICK)
        return " ".join(p for p in parts if p)

    def cite_text(self, citations: list) -> str:
        normal, intext = [], []
        for ct in citations:
            info = self.cite.get(ct["citationId"])
            suffix = self.inl(ct.get("citationSuffix")).strip().lstrip(",").strip()
            prefix = self.inl(ct.get("citationPrefix")).strip()
            mode = ct.get("citationMode", {}).get("t", "NormalCitation")
            if info is None:
                kind, core = "num", ct["citationId"]
            else:
                kind, core = info["kind"], info["label"]
            if kind == "author":
                if mode == "AuthorInText":
                    intext.append(f"{info['short']} ({info['year']}{', ' + suffix if suffix else ''})")
                    continue
                core = info["year"] if mode == "SuppressAuthor" else f"{info['short']}, {info['year']}"
            item = " ".join(p for p in (prefix, core) if p) + (f", {suffix}" if suffix else "")
            normal.append((kind, item))
        out = []
        if intext:
            out.append(", ".join(intext))
        if normal:
            if all(k == "author" for k, _ in normal):
                out.append("(" + "; ".join(i for _, i in normal) + ")")
            else:
                out.append("[" + ", ".join(i for _, i in normal) + "]")
        return " ".join(out)

    def list_md(self, b: dict, indent: str = "") -> str:
        ordered = b["t"] == "OrderedList"
        items = b["c"][1] if ordered else b["c"]
        start = b["c"][0][0] if ordered else 1
        lines = []
        for k, item in enumerate(items):
            mark = f"{start + k}. " if ordered else "- "
            head, rest = [], []
            for sub in item:
                if sub.get("t") in ("BulletList", "OrderedList"):
                    rest.append(self.list_md(sub, indent + "  "))
                else:
                    head.append(self.flat([sub]))
            lines.append(indent + mark + " ".join(h for h in head if h))
            lines.extend(rest)
        return "\n".join(lines)

    # 블록 --------------------------------------------------------------------------
    def add(self, b: Block) -> Block:
        b.source = SOURCE
        return self.doc.add(b)

    def walk(self, blocks) -> None:
        for b in blocks or []:
            t, c = b.get("t"), b.get("c")
            if t in ("Para", "Plain"):
                self.para(c)
            elif t == "Header":
                self.header(*c)
            elif t in ("BulletList", "OrderedList"):
                text = self.list_md(b)
                if text.strip():
                    self.add(Block("paragraph", text, extra={"role": "list"}))
            elif t == "Div":
                if not ({"thebibliography", "references", "refs"} & set(c[0][1])):
                    self.walk(c[1])
            elif t == "BlockQuote":
                self.walk(c)
            elif t == "CodeBlock":
                if c[1].strip():
                    self.add(Block("code", c[1]))
            elif t == "LineBlock":
                text = "\n".join(self.inl(l) for l in c).strip()
                if text:
                    self.add(Block("paragraph", text))
            elif t == "DefinitionList":
                for term, defs in c:
                    body = " ".join(self.flat(d) for d in defs)
                    self.add(Block("paragraph", f"**{self.inl(term).strip()}** {body}".strip()))
            elif t == "Table":
                self.table(c)
            elif t == "Figure":
                self.figure(c)

    def para(self, inlines) -> None:
        run: list = []

        def flush():
            if not run:
                return
            imgs = [x for x in run if x.get("t") == "Image"]
            text = self.inl(run).strip()
            run.clear()
            if text == "PPTBEGINX":
                self.tenv = {"caps": [], "tables": []}
                return
            if text == "PPTENDX":
                self.close_tenv()
                return
            m = re.match(r"PPTCAP\x01([^\x01]*)\x01X\s*(.*)", text, re.S)
            if m:
                self.table_caption(m.group(1), m.group(2).strip())
                return
            if text == "PPAPPENDIXX":
                self.appendix, self.sec = True, [0] * 6
                return
            if text == "PPBIBX":
                if not self.bib_placed and self.doc.references:
                    self.add(Block("heading", "References", level=2))
                    self.add(Block("references"))
                    self.bib_placed = True
                return
            if imgs and not text:
                for im in imgs:
                    name = self.image(im["c"][2][0])
                    if name:
                        self.add(Block("figure", name))
                return
            if text:
                self.add(Block("paragraph", text))

        for x in inlines or []:
            if x.get("t") == "Math" and x["c"][0]["t"] == "DisplayMath":
                flush()
                content = self.display(x["c"][1])
                if content:
                    self.add(Block("equation", content))
            else:
                run.append(x)
        flush()

    def header(self, level: int, attr, inlines) -> None:
        title = self.inl(inlines).strip()
        if not title:
            return
        num = None
        if "unnumbered" not in attr[1] and level <= 3:
            self.sec[level - 1] += 1
            for k in range(level, 6):
                self.sec[k] = 0
            parts = [str(n) for n in self.sec[:level]]
            if self.appendix and 0 < self.sec[0] <= 26:
                parts[0] = chr(64 + self.sec[0])
            num = ".".join(parts)
        if attr[0] and num:
            self.labels[attr[0]] = num
        self.add(Block("heading", f"{num} {title}" if num else title, level=min(6, level + 1)))

    def display(self, tex: str) -> str:
        tex = tex.strip()
        m = _ENV.match(tex)
        if m:
            env, star, arg, body = m.group(1), m.group(2), m.group(3) or "", m.group(4)
        else:
            env, star, arg, body = None, "", "", tex
        numbered = env in NUMBERED and not star
        multi = env in MULTI_ROW
        rows = _split_rows(body) if multi else [body]
        out, tags = [], []
        for row in rows:
            labels = _LABEL.findall(row)
            explicit = [t for t in _TAG.findall(row) if t.strip() != "\\theequation"]
            manual = "\\theequation" in row
            off = "\\nonumber" in row or "\\notag" in row
            clean = _TAG.sub("", _COUNTER.sub("", _LABEL.sub("", row)))
            clean = clean.replace("\\nonumber", "").replace("\\notag", "")
            clean = re.sub(r"\\(begin|end)\{split\}", lambda mm: "\\" + mm.group(1) + "{aligned}", clean)
            tag = None
            if explicit:
                tag = explicit[0].strip()
            elif manual or (numbered and not off and clean.strip()):
                self.eq_no += 1
                tag = str(self.eq_no)
            for lab in labels:
                self.labels[lab] = tag or "?"
            if clean.strip() or not multi:
                out.append(" ".join(clean.split()))
                tags.append(tag)
        if not out or not any(o.strip() for o in out):
            return ""
        self.counts["equations"] += 1
        if not multi:
            return _unnest_text(out[0]) + (" \\tag{" + tags[0] + "}" if tags[0] else "")
        inner = MULTI_ROW[env]
        opener = "\\begin{" + inner + "}" + (arg if inner == "alignedat" else "")
        tagged = [t for t in tags if t]
        if len(tagged) > 1:
            out = [o + (" \\qquad \\text{(" + t + ")}" if t else "") for o, t in zip(out, tags)]
        content = opener + " \\\\ ".join(out) + "\\end{" + inner + "}"
        if len(tagged) == 1:
            content += " \\tag{" + tagged[0] + "}"
        return _unnest_text(content)

    def table_caption(self, label_key: str, text: str) -> None:
        """table 환경의 \\caption(texsource가 표시로 바꿔 둔 것) → 'Table n: …' 캡션 블록."""
        self.tab_no += 1
        self.counts["tables"] += 1
        label = f"Table {self.tab_no}"
        if label_key:
            self.labels[label_key] = str(self.tab_no)
        b = self.add(Block("caption", f"{label}: {text}" if text else label, label=label, extra={"position": "above"}))
        if self.tenv is not None:
            self.tenv["caps"].append(b)

    def close_tenv(self) -> None:
        env, self.tenv = self.tenv, None
        if not env:
            return
        caps, tables = env["caps"], env["tables"]
        order = {b.id: k for k, b in enumerate(self.doc.blocks)}
        for k, t in enumerate(tables):
            cap = caps[min(k, len(caps) - 1)] if caps else None
            if cap is None:
                continue
            t.label = t.label or cap.label
            if k < len(caps):
                caps[k].parent = t.id
                caps[k].extra["position"] = "above" if order[caps[k].id] < order[t.id] else "below"
        if len(caps) > len(tables):  # 그림으로 넣은 표 등: 환경 안의 그림을 가리킨다
            figs = [b for b in self.doc.blocks[order[caps[0].id] - 1 if caps else 0:] if b.type == "figure"]
            for cap in caps[len(tables):]:
                if figs and cap.parent is None:
                    cap.parent = figs[0].id

    def caption_text(self, caption) -> str:
        return self.flat(caption[1]) if caption and caption[1] else ""

    def figure(self, c, *, sub: str | None = None, number: str | None = None) -> None:
        attr, caption, body = c
        cap = self.caption_text(caption)
        if sub is None:
            self.fig_no += 1
            number = str(self.fig_no)
            self.counts["figures"] += 1
            label = f"Figure {number}"
        else:
            label = f"({sub})"
        if attr[0]:
            self.labels[attr[0]] = number if sub is None else f"{number}{sub}"
        made: list[Block] = []
        subs = 0

        def visit(bs):
            nonlocal subs
            for b in bs or []:
                t, cc = b.get("t"), b.get("c")
                if t == "Figure":
                    letter = chr(97 + subs % 26)
                    subs += 1
                    self.figure(cc, sub=letter, number=number)
                elif t in ("Para", "Plain"):
                    for x in cc:
                        if x.get("t") == "Image":
                            name = self.image(x["c"][2][0])
                            made.append(self.add(Block("figure", name or "", label=label,
                                                       extra={} if name else {"missing": x["c"][2][0]})))
                        elif x.get("t") == "Link" and any(y.get("t") == "Image" for y in x["c"][1]):
                            visit([{"t": "Plain", "c": x["c"][1]}])
                elif t == "Table":
                    self.table(cc, number_label=label)
                elif t == "Div":
                    visit(cc[1])
                elif t == "BlockQuote":
                    visit(cc)

        visit(body)
        if cap:
            text = f"{label}: {cap}" if sub is None else f"({sub}) {cap}"
            capb = self.add(Block("caption", text, label=label, extra={"position": "below"}))
            if made:
                capb.parent = made[0].id

    def table(self, c, *, number_label: str | None = None) -> None:
        attr, caption, _colspecs, head, bodies, foot = c
        rows = []

        def take(rs):
            for r in rs:
                cells = [(self.flat(cell[4]).replace("\n", " ").strip(), int(cell[3] or 1), int(cell[2] or 1))
                         for cell in r[1]]
                if cells:
                    rows.append(cells)

        take(head[1])
        for b in bodies:
            take(b[2])
            take(b[3])
        take(foot[1])
        cap = self.caption_text(caption)
        label = number_label
        if label is None and cap:
            self.tab_no += 1
            self.counts["tables"] += 1
            label = f"Table {self.tab_no}"
            if attr[0]:
                self.labels[attr[0]] = str(self.tab_no)
        capb = self.add(Block("caption", f"{label}: {cap}", label=label, extra={"position": "above"})) if cap else None
        if not rows:
            return
        spans = any(cs > 1 or rs > 1 for r in rows for _, cs, rs in r)
        if not spans and all(len(r) == len(rows[0]) for r in rows):
            esc = lambda s: s.replace("|", "\\|")
            lines = ["| " + " | ".join(esc(x) for x, _, _ in rows[0]) + " |", "|" + "---|" * len(rows[0])]
            lines += ["| " + " | ".join(esc(x) for x, _, _ in r) + " |" for r in rows[1:]]
            md = "\n".join(lines)
        else:
            md = "<table>" + "".join(
                "<tr>" + "".join("<td" + (f' colspan="{cs}"' if cs > 1 else "") + (f' rowspan="{rs}"' if rs > 1 else "")
                                 + ">" + x + "</td>" for x, cs, rs in r) + "</tr>" for r in rows) + "</table>"
        tb = self.add(Block("table", md, label=label, cells=grid(md)))
        if capb is not None:
            capb.parent = tb.id
        elif self.tenv is not None and number_label is None:
            self.tenv["tables"].append(tb)

    # 그림 파일 ---------------------------------------------------------------------
    def find_image(self, url: str) -> Path | None:
        root, base = self.src.root, self.src.main.parent
        gp = self.src.graphics_paths
        dirs = [base, root] + [base / g for g in gp] + [root / g for g in gp]
        for d in dirs:
            p = d / url.strip()
            cands = [p] if p.suffix.lower() in texsource.IMAGE_EXTS else []
            cands += [p.with_name(p.name + e) for e in texsource.IMAGE_EXTS]
            for q in cands:
                if q.is_file() and texsource._inside(root, q):
                    return q
        return None

    def image(self, url: str) -> str:
        if url in self.image_cache:
            return self.image_cache[url]
        p = self.find_image(url)
        name = ""
        if p is None:
            self.warnings.append(f"그림 파일을 찾지 못함: {url}")
        else:
            ext = p.suffix.lower()
            data, media = None, None
            if ext in (".png", ".jpg", ".jpeg"):
                data, media = p.read_bytes(), "image/png" if ext == ".png" else "image/jpeg"
            elif ext == ".pdf":
                data, media, ext = _render_pdf(p), "image/png", ".png"
            else:
                self.warnings.append(f"EPS/PS 그림은 그리지 못함: {p.name}")
            if data:
                stem = re.sub(r"[^\w.\-]+", "_", p.stem) or "figure"
                name, n = f"images/{stem}{ext}", 2
                while name in self.asset_names:
                    name, n = f"images/{stem}-{n}{ext}", n + 1
                self.asset_names.add(name)
                self.doc.assets.append(Asset(name, "image", media_type=media, data=data,
                                             extra={"source_file": p.relative_to(self.src.root).as_posix()}))
                self.counts["images"] += 1
        self.image_cache[url] = name
        return name

    # 머리 ---------------------------------------------------------------------------
    def meta_text(self, v, *, breaks=False) -> str:
        if not v:
            return ""
        t, c = v.get("t"), v.get("c")
        if t == "MetaInlines":
            return self.inl(c, breaks=breaks).strip()
        if t == "MetaBlocks":
            return self.flat(c)
        if t == "MetaString":
            return c
        if t == "MetaList":
            return ", ".join(self.meta_text(x) for x in c)
        return ""

    def front(self) -> None:
        title = self.meta_text(self.meta.get("title"))
        if title:
            self.doc.meta.title = title
            self.add(Block("title", title, level=1))
        authors = self.meta.get("author")
        if authors:
            items = authors["c"] if authors.get("t") == "MetaList" else [authors]
            for a in items:
                first = self.meta_text(a, breaks=True).split("\n")[0].strip()
                if first:
                    self.doc.meta.authors.append(first)
        ab = self.meta.get("abstract")
        if ab:
            self.add(Block("heading", "Abstract", level=2))
            if ab.get("t") == "MetaBlocks":
                self.walk(ab["c"])
            else:
                self.add(Block("paragraph", self.meta_text(ab)))

    def resolve(self) -> None:
        unresolved = set()

        def fix(s: str) -> str:
            def rep(m: re.Match) -> str:
                kind, lab, fallback = m.group(1), m.group(2), m.group(3)
                if "," in lab:  # \cref{a,b}
                    nums = [self.labels.get(x.strip()) for x in lab.split(",")]
                    if all(nums):
                        return ", ".join(f"({n})" if kind == "eqref" else n for n in nums)
                num = self.labels.get(lab)
                if num is None:
                    if fallback and not fallback.startswith("["):
                        return fallback
                    unresolved.add(lab)
                    return "?"
                return f"({num})" if kind == "eqref" else num
            s = s.replace(TICK, "`")
            return _REF.sub(rep, s) if "\x00" in s else s

        for b in self.doc.blocks:
            b.content = fix(b.content)
        self.notes = [(n, fix(t)) for n, t in self.notes]
        if unresolved:
            self.warnings.append(f"풀지 못한 참조 {len(unresolved)}개: {', '.join(sorted(unresolved)[:8])}")


def _render_pdf(p: Path, max_px: int = 1600) -> bytes | None:
    import pymupdf

    try:
        with pymupdf.open(p) as d:
            if d.page_count < 1:
                return None
            r = d[0].rect
            zoom = min(2.0, max_px / max(1.0, r.width, r.height))
            return d[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
    except Exception:  # noqa: BLE001  깨진 그림은 건너뜀
        return None


def _bibliography(w: _Walker, items: list, workdir: Path, pandoc: str) -> list[Reference]:
    """bib 항목을 한 번의 pandoc으로 글로 바꾸고, 인용 이름표를 정한다."""
    if not items:
        return []
    parts = []
    for i, (_key, label, text) in enumerate(items):
        if label:
            parts.append(f"PPBIL{i}X {label}")
        parts.append(f"PPBIT{i}X {text}")
    ast, _ = texsource.pandoc_ast("\n\n".join(parts) + "\n", workdir, pandoc=pandoc, name="_paperparse_bib.tex")
    labels: dict[int, str] = {}
    texts: dict[int, str] = {}
    sub = _Walker(w.src, Document(), {})
    for b in ast.get("blocks", []):
        if b.get("t") not in ("Para", "Plain"):
            continue
        s = sub.inl(b["c"]).replace(TICK, "`").strip()
        m = re.match(r"PPBI([LT])(\d+)X\s*(.*)", s, re.S)
        if m:
            (labels if m.group(1) == "L" else texts)[int(m.group(2))] = m.group(3).strip()
    natbib = bool(labels) and all(_NATBIB.match(v) for v in labels.values())
    refs = []
    for i, (key, _label, _text) in enumerate(items):
        text = re.sub(r"\s+", " ", texts.get(i, "")).strip()
        lab = labels.get(i)
        if lab and natbib:
            m = _NATBIB.match(lab)
            short, year = m.group(1).strip(), m.group(2).strip()
            w.cite[key] = {"kind": "author", "short": short, "year": year, "label": f"{short}, {year}"}
            refs.append(Reference(text, label=f"{short}, {year}", source=SOURCE, extra={"key": key}))
        elif lab:
            w.cite[key] = {"kind": "label", "label": lab}
            refs.append(Reference(f"[{lab}] {text}", label=lab, source=SOURCE, extra={"key": key}))
        else:
            w.cite[key] = {"kind": "num", "label": str(i + 1)}
            refs.append(Reference(f"[{i + 1}] {text}", label=str(i + 1), source=SOURCE, extra={"key": key}))
    return refs


def convert(src: texsource.Source, workdir: Path, *, input: str | None = None, arxiv_id: str | None = None,
            pdf=None, pandoc: str = "pandoc") -> Document:
    t0 = time.perf_counter()
    ast, secs = texsource.pandoc_ast(src.tex, workdir, pandoc=pandoc)
    doc = Document(meta=Meta(route=SOURCE, input=input, pdf=str(pdf) if pdf else None, arxiv_id=arxiv_id))
    w = _Walker(src, doc, ast.get("meta", {}))
    try:
        doc.references = _bibliography(w, src.bib_items, workdir, pandoc)
    except LatexConversionFailed as e:
        w.warnings.append(f"참고문헌 변환 실패: {e}")
    w.front()
    w.walk(ast.get("blocks", []))
    if doc.references and not w.bib_placed:
        w.add(Block("heading", "References", level=2))
        w.add(Block("references"))
    for n, text in w.notes:
        w.add(Block("footnote", text, label=n, extra={"group": "notes"}))
    w.resolve()
    for b, (n, text) in zip([b for b in doc.blocks if b.type == "footnote"], w.notes):
        b.content = text
    drawn = {k: v for k, v in src.removed.items() if k in texsource.DROP_ENVS}  # 그림 내용이 빠졌다: 경고
    layout = {k: v for k, v in src.removed.items() if k not in texsource.DROP_ENVS}  # 꾸밈·전처리 구문: 알림
    if drawn:
        w.warnings.append("그리지 못한 그림(TikZ 등, 캡션만 남음): " + ", ".join(f"{k} {v}" for k, v in sorted(drawn.items())))
    if layout:
        doc.notes.append("걷어 낸 구문: " + ", ".join(f"{k} {v}" for k, v in sorted(layout.items())))
    doc.warnings.extend(w.warnings)
    doc.meta.tools = {"pandoc": {"version": texsource.pandoc_version(pandoc), "seconds": round(secs, 2)},
                      "latex": {"main": src.main.relative_to(src.root).as_posix(), "files": src.files,
                                "removed": src.removed, "bib_items": len(src.bib_items),
                                "display_envs": src.display_envs}}
    doc.meta.extra = {"counts": dict(w.counts), "seconds": round(time.perf_counter() - t0, 2)}
    return doc


@register("importer", "latex_source", label="LaTeX 원본", kinds=("latex", "arxiv_source"),
          extensions=[".tex", ".zip", ".tar.gz", ".tgz", ".tar", ".gz"], tools=["pandoc"],
          description="LaTeX 원본(.tex, 폴더, zip·tar.gz 묶음, arXiv e-print)을 pandoc으로 바꾼다. 수식·식 번호·참고문헌을 원본 그대로",
          when="Use when you have the author's LaTeX source: exact math and numbering, no GPU. Not for PDFs.")
class LatexSource:
    """LaTeX 원본 → Document. path는 .tex 파일, 원본 폴더, 또는 묶음(.zip, .tar.gz, .tgz, .tar, .gz)."""

    name = "latex_source"
    kinds = ("latex", "arxiv_source")

    def prepare(self, path: Path, workdir: Path) -> tuple[Path, Path | None]:
        """(원본 폴더, 주 파일 또는 None). 묶음은 workdir/src에 푼다."""
        path = Path(path)
        if path.is_dir():
            return path, None
        if path.suffix.lower() in (".tex", ".ltx", ".latex") and texsource._sniff(path) == "text":
            return path.parent, path
        return texsource.unpack(path, workdir / "src"), None

    def load(self, path: Path, *, workdir: Path, input: str | None = None, arxiv_id: str | None = None,
             pdf=None, pandoc: str = "pandoc", main: Path | None = None) -> Document:
        root, found = self.prepare(Path(path), Path(workdir))
        src = texsource.load(root, main or found)
        return convert(src, Path(workdir), input=input, arxiv_id=arxiv_id, pdf=pdf, pandoc=pandoc)
