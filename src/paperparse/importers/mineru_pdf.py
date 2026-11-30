"""MinerU 결과(zip 또는 structured_content.json) → Document.

- 쪽 번호·머리글·바닥글·옆면 글(arXiv 도장 포함)은 FURNITURE 블록으로 남긴다(출력기가 버린다). arXiv 도장에서 ID를 얻는다.
- 참고문헌 항목(ref_text)은 references로 모은다.
- 다음 쪽(단)으로 이어지는 문단(continues_prev)은 앞 문단에 잇고, 쪽마다의 조각을 spans에 둔다.
- 각주(page_footnote)는 이어지는 문단이 끝난 뒤, 다음 블록 바로 앞에 둔다(같이 나온 각주는 extra.group이 같다).
- 표·그림·코드의 캡션은 위치(위/아래)대로 따로 caption 블록으로 두고 parent로 본 블록을 가리킨다.
- 내용이 빈 블록도 남긴다(그 쪽의 첫 블록이면 쪽 표시 위치를 정한다).
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from ..core.document import Asset, Block, Document, Meta, Page, Reference, Span
from ..core.registry import register
from ..core.tables import grid
from ..errors import MinerUOutputInvalid
from ..util import join_continued, plain_title, slim_html

FURNITURE_TYPES = {"header": "header", "footer": "footer", "page_number": "page_number", "aside_text": "aside"}
_ROMAN = re.compile(r"[ivxlcdm]{1,8}", re.I)
_ARTICLE_PAGE = re.compile(r"\d{4,8}-\d{1,3}")  # 논문 번호-쪽(055032-3, Phys. Rev.·IOP)


def page_label(text: str) -> str | None:
    """MinerU page_number 블록 글에서 인쇄된 쪽 번호. '12', '- 12 -', 'Page 12', '12 of 20', 'xii', 'S3', '055032-3'."""
    t = inline(text)
    t = re.sub(r"^(?:page|p\.|pp\.|pg\.|seite|s\.)\s*", "", t, flags=re.I)
    t = t.strip(" -–—·|•[]()")
    m = re.fullmatch(r"(\d{1,5})(?:\s*(?:/|of)\s*\d{1,5})?", t, re.I)
    if m:
        return m.group(1)
    if _ARTICLE_PAGE.fullmatch(t) or re.fullmatch(r"[A-Z]{1,2}\d{1,4}", t):
        return t
    if _ROMAN.fullmatch(t):
        return t
    return None


_EDGE_ARTICLE_PAGE = re.compile(r"^(\d{4,8}-\d{1,3})\b|\b(\d{4,8}-\d{1,3})$")


def edge_label(text: str) -> str | None:
    """머리글·바닥글에 섞인 쪽 번호: 글 전체가 쪽 번호이거나('5', '123503-4'), 앞·뒤에 논문 번호-쪽이 붙은 것
    ('123503-2 Lee, Kim, and Chung', '22, 123503-1')."""
    lab = page_label(text)
    if lab:
        return lab
    m = _EDGE_ARTICLE_PAGE.search(inline(text))
    return (m.group(1) or m.group(2)) if m else None


def assign_page_labels(doc: Document, found: dict[int, str]) -> None:
    """찾은 인쇄 쪽 번호를 Page.label에 둔다. 숫자 번호는 'PDF 쪽 - 인쇄 쪽' 차이가 대부분과 같아야 한다(어긋난 것은 버림).
    같은 차이가 3쪽 이상이면 그 사이 번호 없는 쪽(장 첫 쪽 등)을 메운다(extra.label_inferred)."""
    if not found:
        return
    num = {p: int(v) for p, v in found.items() if v.isdigit()}
    keep = dict(found)
    offset = None
    if len(num) >= 2:
        from collections import Counter

        offset, n = Counter(v - p for p, v in num.items()).most_common(1)[0]
        if n >= 0.6 * len(num):
            for p, v in num.items():
                if v - p != offset:
                    keep.pop(p, None)
        else:
            offset = None
    pages = {pg.number: pg for pg in doc.pages}
    for p, v in keep.items():
        if p in pages:
            pages[p].label = v
    agree = [p for p, v in num.items() if offset is not None and v - p == offset]
    if offset is not None and len(agree) >= 3:
        for p in range(min(agree), max(agree) + 1):
            pg = pages.get(p)
            if pg is not None and pg.label is None and p + offset > 0:
                pg.label = str(p + offset)
                pg.extra["label_inferred"] = True
ARXIV_STAMP = re.compile(r"arXiv:\s*([a-z\-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(v\d+)?", re.I)


def inline(text: str) -> str:
    text = slim_html(text or "")
    return re.sub(r"[ \t]+", " ", text).strip()


_REF_NUM = re.compile(r"^\s*(\d{1,3})\s*<su[bp]>([^<]{1,4})</su[bp]>")


def ref_text(text: str) -> str:
    """참고문헌 한 항목. AIP 위첨자 번호가 첫 저자 이니셜을 아래첨자로 끌고 간 '1<sub>I</sub>. Langmuir'를
    '[1] I. Langmuir'로."""
    t = inline(text)
    return _REF_NUM.sub(lambda m: f"[{m.group(1)}] {m.group(2)}", t, count=1)


def load_structured(zip_path: Path) -> dict:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            return json.loads(zf.read("structured_content.json"))
    except FileNotFoundError:
        raise MinerUOutputInvalid(f"MinerU zip이 없다: {zip_path}", path=str(zip_path)) from None
    except (KeyError, zipfile.BadZipFile, json.JSONDecodeError) as e:
        raise MinerUOutputInvalid(f"MinerU zip을 읽을 수 없다({e}): {zip_path}", path=str(zip_path)) from None


class _Builder:
    def __init__(self, doc: Document, source: str, zip_path: Path | None):
        self.doc = doc
        self.source = source
        self.zip = zip_path
        self.last_kind: str | None = None  # 마지막으로 내보낸 것의 종류(text면 다음 이어지는 문단이 붙는다)
        self.last: Block | None = None
        self.notes: list[Block] = []
        self.group = 0
        self.labels: dict[int, str] = {}  # PDF 쪽 → 인쇄된 쪽 번호(page_number 블록)
        self.edge_labels: dict[int, str] = {}  # 머리글·바닥글에 섞인 쪽 번호(page_number 블록이 없는 쪽에만 쓴다)

    def block(self, type_: str, content: str = "", *, page: int, bbox=None, **kw) -> Block:
        return Block(type_, content, page=page, bbox=list(bbox) if bbox else None, source=self.source, **kw)

    def put(self, b: Block, kind: str | None) -> Block:
        """블록을 넣는다. kind가 있으면 '내보낸 것'으로 친다(None이면 빈 블록)."""
        self.doc.add(b)
        if kind is not None:
            self.last_kind, self.last = kind, b
        return b

    def flush_notes(self) -> None:
        if self.notes:
            self.group += 1
            for n in self.notes:
                n.extra["group"] = self.group
                self.doc.add(n)
            self.last_kind, self.last = "footnote", self.notes[-1]
            self.notes = []

    def captions(self, b: dict, pno: int) -> tuple[list[Block], list[Block]]:
        top = b.get("bbox", [0, 0, 0, 0])[1]
        above, below = [], []
        for cap in b.get("captions") or []:
            text = inline(cap.get("content", ""))
            if not text:
                continue
            pos = "above" if cap.get("bbox", [0, 1])[1] < top else "below"
            blk = self.block("caption", text, page=pno, bbox=cap.get("bbox"), extra={"position": pos})
            (above if pos == "above" else below).append(blk)
        return above, below

    def notes_of(self, b: dict, pno: int) -> list[Block]:
        out = []
        for f in b.get("footnotes") or []:
            text = inline(f.get("content", ""))
            if text:
                out.append(self.block("caption", text, page=pno, bbox=f.get("bbox"),
                                      extra={"position": "below", "role": "note"}))
        return out

    def with_captions(self, main: Block, emitted: str | None, above: list[Block], below: list[Block],
                      after_main: list[tuple[Block, str]] = ()) -> None:
        for cap in above:
            self.put(cap, "caption")
        self.put(main, emitted)
        for blk, kind in after_main:
            self.put(blk, kind)
        for cap in below:
            self.put(cap, "caption")
        main_id = main.id
        for cap in above + below:
            cap.parent = main_id

    def page(self, page: dict) -> None:
        pno = page["page_idx"] + 1
        for b in page.get("blocks", []):
            t = b.get("type")
            raw = b.get("content") or ""
            c = raw.strip()
            bbox = b.get("bbox")
            if t in FURNITURE_TYPES:
                blk = self.block(FURNITURE_TYPES[t], inline(c), page=pno, bbox=bbox)
                if t == "page_number" and pno not in self.labels:
                    lab = page_label(c)
                    if lab:
                        self.labels[pno] = lab
                elif t in ("header", "footer") and pno not in self.edge_labels:
                    lab = edge_label(c)
                    if lab:
                        self.edge_labels[pno] = lab
                if t == "aside_text":
                    m = ARXIV_STAMP.search(c)
                    if m:
                        blk.extra["arxiv_id"] = m.group(1) + (m.group(2) or "")
                        self.doc.meta.arxiv_id = self.doc.meta.arxiv_id or blk.extra["arxiv_id"]
                self.doc.add(blk)
                continue
            if t == "ref_text":
                if c:
                    self.doc.references.append(Reference(ref_text(c), page=pno, bbox=list(bbox) if bbox else None,
                                                         source=self.source))
                continue
            if t == "page_footnote":
                if c:
                    self.notes.append(self.block("footnote", inline(c), page=pno, bbox=bbox))
                continue
            if t == "text" and b.get("continues_prev") and self.last_kind == "text" and c:
                prev = self.last
                if not prev.spans:
                    prev.spans = [Span(prev.page, prev.bbox, prev.content)]
                prev.spans.append(Span(pno, list(bbox) if bbox else None, inline(c)))
                prev.content = join_continued(prev.content, inline(c))
                continue
            self.flush_notes()
            if t == "doc_title":
                self.put(self.block("title", inline(c), page=pno, bbox=bbox, level=1), "title")
                if not self.doc.meta.title:
                    self.doc.meta.title = plain_title(inline(c)) or None
            elif t == "paragraph_title":
                level = min(6, max(2, int(b.get("level") or 2)))
                self.put(self.block("heading", inline(c), page=pno, bbox=bbox, level=level), "title")
            elif t == "text":
                self.put(self.block("paragraph", inline(c), page=pno, bbox=bbox), "text" if c else None)
            elif t == "equation":
                self.put(self.block("equation", c, page=pno, bbox=bbox), "equation" if c else None)
            elif t == "table":
                above, below = self.captions(b, pno)
                content = slim_html(c).strip() if c else ""
                main = self.block("table", content, page=pno, bbox=bbox, cells=grid(content) if content else None)
                if b.get("image_source"):
                    main.extra["image_source"] = b["image_source"]
                self.with_captions(main, "table" if c else None, above, below + self.notes_of(b, pno))
            elif t in ("image", "chart"):
                above, below = self.captions(b, pno)
                src = b.get("image_source") or ""
                main = self.block("figure", src, page=pno, bbox=bbox, extra={"mineru_type": t})
                if src and not self.doc.asset(src):
                    self.doc.assets.append(Asset(src, "image", path=str(self.zip) if self.zip else None, member=src))
                after = []
                if c:
                    body = slim_html(c).strip()
                    is_table = "<t" in c
                    inner = self.block("table" if is_table else "paragraph", body, page=pno, bbox=bbox,
                                       cells=grid(body) if is_table else None, extra={"role": "figure_content"})
                    after.append((inner, "table" if is_table else "text"))
                self.with_captions(main, "image" if src else None, above, below + self.notes_of(b, pno), after)
                for blk, _ in after:
                    blk.parent = main.id
            elif t == "code":
                above, below = self.captions(b, pno)
                main = self.block("code", c, page=pno, bbox=bbox)
                if b.get("sub_type"):
                    main.extra["sub_type"] = b["sub_type"]
                self.with_captions(main, "code" if c else None, above, below)
            else:
                blk = self.block("paragraph", inline(c), page=pno, bbox=bbox, extra={"mineru_type": t})
                self.put(blk, "text" if c else None)


def from_structured(sc: dict, *, zip_path: Path | None = None, pdf: Path | None = None,
                    input: str | None = None) -> Document:
    """structured_content.json(사전) → Document."""
    ext = (sc.get("extensions", {}) or {}).get("mineru", {}) or {}
    version = (sc.get("metadata", {}) or {}).get("producer", {}).get("version", "?")
    mode = ext.get("parse_mode")
    sizes = {p.get("page_idx"): p for p in ((sc.get("extensions", {}) or {}).get("docvortex_layout", {}) or {}).get("pages", [])}
    pages = sc.get("pages", [])
    pdfmeta = (sc.get("metadata", {}) or {}).get("document", {}) or {}
    doc = Document(meta=Meta(route="mineru", input=input, pdf=str(pdf) if pdf else None, pages=len(pages),
                             authors=list(pdfmeta.get("authors") or []),
                             tools={"mineru": {"version": version, **ext}},
                             extra={"pdf_metadata": pdfmeta} if pdfmeta else {}))
    for p in pages:
        s = sizes.get(p["page_idx"], {})
        doc.pages.append(Page(p["page_idx"] + 1, s.get("width_pt"), s.get("height_pt")))
    bld = _Builder(doc, f"mineru:{mode}" if mode else "mineru", zip_path)
    for p in pages:
        bld.page(p)
    bld.flush_notes()
    assign_page_labels(doc, {**bld.edge_labels, **bld.labels})
    return doc


@register("importer", label="PDF(MinerU)", kinds=("pdf", "pdf_dir", "mineru_zip"), extensions=[".pdf", ".zip"], tools=[],
          requires=["mineru"],
          description="PDF를 로컬 MinerU(standard)로 읽고 검사·재처리한다. MinerU 결과 zip이면 GPU 없이 다시 만든다",
          when="Default for PDFs without arXiv HTML/LaTeX; layout, tables and math via local GPU.")
class MinerUPdf:
    """MinerU zip(+ 원문 PDF) → Document."""

    name = "mineru_pdf"
    kinds = ("mineru_zip",)

    def load(self, zip_path: Path, *, pdf: Path | None = None, input: str | None = None,
             structured: dict | None = None) -> Document:
        sc = structured if structured is not None else load_structured(zip_path)
        return from_structured(sc, zip_path=zip_path, pdf=pdf, input=input)
