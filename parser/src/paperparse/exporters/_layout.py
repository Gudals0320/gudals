"""조판형 출력기(LaTeX·Typst·HTML·docx)가 함께 쓰는 것: 읽는 차례의 항목, 캡션 묶기, 각주 참조, 그림 파일, 표 격자.

- 머리글·바닥글·쪽 번호·옆면 글(FURNITURE)은 뺀다.
- 캡션(parent가 그림·표·코드)은 본 블록에 붙인다(위·아래). 캡션의 parent가 캡션이면 그 캡션의 본 블록에 붙인다.
- 본문에 [^n]으로 참조되는 각주(arXiv)는 그 자리의 각주로 쓰고 흐름에서 뺀다. 참조가 없는 각주(MinerU)는 그 자리에 둔다.
- 참고문헌 자리는 references 블록. 블록이 없는데 참고문헌이 있으면 끝에 둔다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ..core.document import FURNITURE, Block, Document, Reference
from . import _inline
from ._inline import N

_FNREF = re.compile(r"\[\^([^\]\s]{1,20})\]")
_TABLE_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.S | re.I)
_TABLE_CELL = re.compile(r"<(t[dh])\b([^>]*)>(.*?)</t[dh]\s*>", re.S | re.I)
_SPAN = re.compile(r"""\b(colspan|rowspan)\s*=\s*["']?(\d+)""", re.I)
_REF_LABEL = re.compile(r"^\s*(?:\[([^\]]{1,16})\]|(\d{1,4})[.)]\s)\s*")
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".svg", ".webp", ".bmp", ".tif", ".tiff"}


@dataclass
class Item:
    kind: str  # title heading paragraph equation table figure code caption footnote references
    block: Block | None = None
    above: list[Block] = field(default_factory=list)  # 위 캡션
    below: list[Block] = field(default_factory=list)  # 아래 캡션·표 밑 주석


@dataclass
class Layout:
    items: list[Item]
    notes: dict[str, Block]  # 각주 번호 → 각주 블록(본문에서 참조되는 것)
    references: list[Reference]


def is_url(s: str | None) -> bool:
    return bool(s) and bool(re.match(r"(?:https?|ftp)://", s))


def layout(doc: Document) -> Layout:
    by_id = {b.id: b for b in doc.blocks}
    refs_used = set()
    for b in doc.blocks:
        if b.type != "footnote" and "[^" in b.content:
            refs_used.update(_FNREF.findall(b.content))
    notes = {b.label: b for b in doc.blocks if b.type == "footnote" and b.label and b.label in refs_used}
    caps: dict[str, list[Block]] = {}
    attached = set()
    for b in doc.blocks:
        if b.type != "caption" or not b.parent:
            continue
        p, seen = by_id.get(b.parent), set()
        while p is not None and p.type == "caption" and p.parent and p.id not in seen:
            seen.add(p.id)
            p = by_id.get(p.parent)
        if p is not None and p.type in ("figure", "table", "code"):
            caps.setdefault(p.id, []).append(b)
            attached.add(b.id)
    items: list[Item] = []
    has_refs_block = False
    for b in doc.blocks:
        if b.type in FURNITURE or b.id in attached:
            continue
        if b.type == "footnote" and b.label in notes and notes[b.label] is b:
            continue
        if b.type == "references":
            has_refs_block = True
            items.append(Item("references", b))
            continue
        if b.type in ("figure", "table", "code"):
            cs = caps.get(b.id, [])
            above = [c for c in cs if c.extra.get("position") == "above"]
            below = [c for c in cs if c.extra.get("position") != "above"]
            if not b.content and not cs:
                continue
            items.append(Item(b.type, b, above, below))
            continue
        if not b.content.strip() and b.type != "equation":
            continue
        if b.type == "equation" and not b.content.strip():
            continue
        items.append(Item(b.type if b.type in ("title", "heading", "paragraph", "equation", "caption", "footnote") else "paragraph", b))
    if doc.references and not has_refs_block:
        items.append(Item("references"))
    return Layout(items, notes, list(doc.references))


# 문단 속 Markdown 목록 ----------------------------------------------------------------------------

_LIST_ITEM = re.compile(r"^(\s*)(\d{1,3}[.)]|[-*+•])\s+(.*)$")


@dataclass
class ListItem:
    marker: str
    text: str
    children: list["ListItem"] = field(default_factory=list)


@dataclass
class Part:
    """문단 글의 조각: kind="text"(글) 또는 "list"(목록, items)."""

    kind: str
    text: str = ""
    items: list[ListItem] = field(default_factory=list)


def paragraph_parts(text: str) -> list[Part]:
    """문단 글을 글과 목록으로 나눈다(arXiv의 pandoc Markdown에는 '1.  …', '- …' 목록과 들여 쓴 이어지는 줄이 있다).
    목록이 아닌 줄바꿈은 빈칸(Markdown의 부드러운 줄바꿈)."""
    lines = text.split("\n")
    if len(lines) == 1 or not any(_LIST_ITEM.match(l) for l in lines):
        return [Part("text", " ".join(l.strip() for l in lines if l.strip()))]
    parts: list[Part] = []
    stack: list[tuple[int, list[ListItem]]] = []  # (들여쓰기, 그 단계의 항목들)
    last: ListItem | None = None
    for line in lines:
        if not line.strip():
            continue
        m = _LIST_ITEM.match(line)
        if m:
            indent, marker, rest = len(m.group(1).expandtabs(4)), m.group(2), m.group(3).strip()
            if rest.startswith(marker + " ") or rest == marker:
                rest = rest[len(marker):].strip()  # '1.  1. 글' 같은 겹친 번호
            item = ListItem(marker, rest)
            if not stack or (parts and parts[-1].kind != "list"):
                parts.append(Part("list"))
                stack = [(indent, parts[-1].items)]
            while len(stack) > 1 and indent < stack[-1][0]:
                stack.pop()
            if indent > stack[-1][0] and last is not None:
                stack.append((indent, last.children))
            stack[-1][1].append(item)
            last = item
            continue
        if line[:1].isspace() and last is not None and parts and parts[-1].kind == "list":
            last.text = (last.text + " " + line.strip()).strip()
            continue
        if parts and parts[-1].kind == "text":
            parts[-1].text += " " + line.strip()
        else:
            parts.append(Part("text", line.strip()))
        stack, last = [], None
    return parts


# 참고문헌 -------------------------------------------------------------------------------------

def ref_label(r: Reference) -> tuple[str | None, str]:
    """(꼬리표, 꼬리표를 뗀 글). '[12] A. B…' → ('12', 'A. B…'). 꼬리표가 없으면 (r.label, 글)."""
    m = _REF_LABEL.match(r.text)
    if m:
        return (m.group(1) or m.group(2)), r.text[m.end():].strip()
    return r.label, r.text.strip()


# 그림 파일 ------------------------------------------------------------------------------------

def figure_name(name: str, used: set[str]) -> str:
    """자산 이름 → 겹치지 않는 안전한 파일 이름(영숫자 . _ - 만)."""
    base = PurePosixPath(name.replace("\\", "/")).name or "figure"
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "figure"
    stem, suf = (base.rsplit(".", 1) + [""])[:2] if "." in base else (base, "")
    cand, n = base, 2
    while cand in used:
        cand = f"{stem}-{n}.{suf}" if suf else f"{stem}-{n}"
        n += 1
    used.add(cand)
    return cand


def write_figures(doc: Document, outdir: Path, sub: str = "figures", *, tables: bool = True) -> dict[str, str]:
    """그림 블록(tables면 표 그림도)이 쓰는 자산을 outdir/sub/에 쓴다. {자산 이름: 'figures/파일'}(자료가 없는 자산·URL은 빠진다)."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for b in doc.blocks:
        name = b.content if b.type == "figure" else b.extra.get("image_source") if b.type == "table" and tables else None
        if not name or name in out or is_url(name):
            continue
        a = doc.asset(name)
        data = a.read() if a else None
        if not data:
            continue
        fn = figure_name(name, used)
        if PurePosixPath(fn).suffix.lower() not in _IMAGE_EXT:
            fn += ".png"
        d = outdir / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / fn).write_bytes(data)
        out[name] = f"{sub}/{fn}"
    return out


# 표 -------------------------------------------------------------------------------------------

@dataclass
class Cell:
    nodes: list[N]
    colspan: int = 1
    rowspan: int = 1
    header: bool = False

    @property
    def text(self) -> str:
        return " ".join(_inline.plain(self.nodes).split())


@dataclass
class Grid:
    ncols: int
    rows: list[list[tuple[int, Cell]]]  # 행마다 (시작 열, 칸)
    covered: dict[tuple[int, int], tuple[int, Cell]]  # 위 칸의 rowspan이 덮은 자리 → (시작 열, 원래 칸)
    header_rows: int = 0

    @property
    def has_spans(self) -> bool:
        return any(c.colspan > 1 or c.rowspan > 1 for row in self.rows for _, c in row)


def table_cells(b: Block) -> list[list[Cell]] | None:
    """표 블록 → 칸 목록. HTML 표면 칸 안의 꾸밈(<sup> 등)을 살려 다시 읽고, 아니면 cells(파이프 표)를 쓴다."""
    content = b.content or ""
    rows: list[list[Cell]] = []
    if "<t" in content.lower():
        for row in _TABLE_ROW.findall(content):
            cells = []
            for tag, attrs, body in _TABLE_CELL.findall(row):
                spans = {k.lower(): max(1, int(v)) for k, v in _SPAN.findall(attrs)}
                cells.append(Cell(_inline.parse(" ".join(body.split())), spans.get("colspan", 1),
                                  spans.get("rowspan", 1), tag.lower() == "th"))
            if cells:
                rows.append(cells)
    elif b.cells:
        for row in b.cells:
            rows.append([Cell(_inline.parse(c.get("text", "")), max(1, int(c.get("colspan", 1))),
                              max(1, int(c.get("rowspan", 1))), bool(c.get("header"))) for c in row])
    return rows or None


def place(rows: list[list[Cell]]) -> Grid:
    """칸을 격자에 놓는다(rowspan이 덮은 자리를 건너뜀). 표 끝을 넘는 rowspan은 줄인다."""
    nrows = len(rows)
    covered: dict[tuple[int, int], tuple[int, Cell]] = {}
    placed: list[list[tuple[int, Cell]]] = []
    ncols = 0
    for r, row in enumerate(rows):
        c, out = 0, []
        for cell in row:
            while (r, c) in covered:
                c += 1
            cell.rowspan = max(1, min(cell.rowspan, nrows - r))
            out.append((c, cell))
            for dr in range(1, cell.rowspan):
                for dc in range(cell.colspan):
                    covered[(r + dr, c + dc)] = (c, cell)
            c += cell.colspan
        width = max([c] + [cc + 1 for (rr, cc) in covered if rr == r])
        ncols = max(ncols, width)
        placed.append(out)
    header = 0
    for row in rows:
        if row and all(c.header for c in row):
            header += 1
        else:
            break
    if header == len(rows):
        header = 0
    return Grid(max(ncols, 1), placed, covered, header)


def caption_text(blocks: list[Block]) -> str:
    return " ".join(b.content for b in blocks if b.content)


_LABEL = re.compile(r"^\s*\**\s*(Fig(?:ure)?s?\.?|FIG(?:URE)?\.?|Table|TABLE|Algorithm|그림|표|Scheme|Chart)\s*([0-9]+[A-Za-z]?|[IVX]+)", re.I)


def label_of(b: Block, captions: list[Block]) -> str | None:
    """'Figure 3' 같은 꼬리표: 블록 label, 없으면 캡션 첫머리."""
    if b.label:
        return b.label
    for c in captions:
        m = _LABEL.match(_inline.plain(_inline.parse(c.content)))
        if m:
            kind = m.group(1).rstrip(".").lower()
            kind = {"fig": "Figure", "figs": "Figure", "figure": "Figure", "figures": "Figure", "table": "Table",
                    "그림": "그림", "표": "표"}.get(kind, m.group(1).rstrip(".").title())
            return f"{kind} {m.group(2)}"
    return None
