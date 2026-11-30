"""문서 중간 표현(Document IR).

입력기는 Document를 만들고, 처리기는 Document를 고치고, 출력기는 Document만 읽는다.

- 글(content)은 Markdown 인라인 + LaTeX 수식($…$). 수식 블록(equation)은 $$ 없이 LaTeX 본문만, 표는 HTML(속성 걷음) 또는 파이프 표와 셀 배열(cells).
- 위치: page는 1부터, bbox는 쪽 크기로 나눈 [x0, y0, x1, y1](0–1). 여러 쪽에 걸친 문단은 spans에 쪽마다의 조각을 둔다.
- 머리글·바닥글·쪽 번호·옆면 도장(header, footer, page_number, aside)도 블록으로 남긴다. 출력기는 FURNITURE를 건너뛴다.
- 그림 블록(figure)의 content는 그림 주소(자산 이름 images/… 또는 URL). 캡션은 따로 caption 블록이고 parent로 그림·표를 가리킨다.
- extra["md"]가 있으면 Markdown 출력기는 그 글을 그대로 쓴다(입력기가 이미 Markdown을 가진 경우, 예: arXiv 표시 수식 $$…$$ 한 줄).
"""
from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from ..errors import SchemaError

SCHEMA_VERSION = 1

BLOCK_TYPES = ("title", "heading", "paragraph", "equation", "table", "figure", "code", "caption", "footnote",
               "references", "header", "footer", "page_number", "aside")
FURNITURE = frozenset({"header", "footer", "page_number", "aside"})


def _clean(d: dict) -> dict:
    """None과 빈 목록·사전을 뺀다(JSON을 작게)."""
    return {k: v for k, v in d.items() if v is not None and v != [] and v != {}}


@dataclass
class Span:
    """여러 쪽(또는 단)에 걸친 블록의 조각 하나."""

    page: int | None
    bbox: list[float] | None = None
    content: str = ""

    def to_dict(self) -> dict:
        return _clean({"page": self.page, "bbox": self.bbox, "content": self.content})


@dataclass
class Block:
    type: str
    content: str = ""
    level: int | None = None
    page: int | None = None
    bbox: list[float] | None = None
    label: str | None = None
    source: str | None = None
    id: str = ""
    parent: str | None = None
    spans: list[Span] = field(default_factory=list)
    cells: list[list[dict]] | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {"id": self.id, "type": self.type, "content": self.content, "level": self.level, "page": self.page,
             "bbox": self.bbox, "label": self.label, "source": self.source, "parent": self.parent,
             "spans": [s.to_dict() for s in self.spans], "cells": self.cells, "extra": self.extra}
        out = _clean(d)
        out.setdefault("content", "")
        return out

    @classmethod
    def from_dict(cls, d: dict) -> "Block":
        d = dict(d)
        d["spans"] = [Span(**s) for s in d.get("spans", [])]
        return cls(**{k: v for k, v in d.items() if k in _FIELDS["Block"]})

    def pages(self) -> list[int]:
        """블록이 놓인 쪽들(조각이 있으면 조각의 쪽)."""
        if self.spans:
            return sorted({s.page for s in self.spans if s.page is not None})
        return [self.page] if self.page is not None else []


@dataclass
class Reference:
    text: str
    page: int | None = None
    bbox: list[float] | None = None
    label: str | None = None
    source: str | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _clean({"text": self.text, "page": self.page, "bbox": self.bbox, "label": self.label,
                       "source": self.source, "extra": self.extra}) | {"text": self.text}

    @classmethod
    def from_dict(cls, d: dict) -> "Reference":
        return cls(**{k: v for k, v in d.items() if k in _FIELDS["Reference"]})


@dataclass
class Asset:
    """그림 같은 딸린 파일. 내용은 data(메모리), path(파일), path+member(zip 안의 파일) 중 하나에서 읽는다.
    data는 JSON에 넣지 않는다."""

    name: str
    kind: str = "image"
    media_type: str | None = None
    path: str | None = None
    member: str | None = None
    data: bytes | None = None
    extra: dict = field(default_factory=dict)

    def read(self) -> bytes | None:
        if self.data is not None:
            return self.data
        if not self.path:
            return None
        p = Path(self.path)
        if self.member is not None:
            try:
                with zipfile.ZipFile(p) as zf:
                    return zf.read(self.member)
            except (KeyError, FileNotFoundError, zipfile.BadZipFile):
                return None
        return p.read_bytes() if p.exists() else None

    def to_dict(self) -> dict:
        return _clean({"name": self.name, "kind": self.kind, "media_type": self.media_type, "path": self.path,
                       "member": self.member, "extra": self.extra})

    @classmethod
    def from_dict(cls, d: dict) -> "Asset":
        return cls(**{k: v for k, v in d.items() if k in _FIELDS["Asset"]})


@dataclass
class Page:
    number: int  # 1부터(PDF 쪽 순서, 출판사 표지 포함)
    width: float | None = None  # pt
    height: float | None = None
    kind: str = "body"  # body | cover(출판사 표지, 출력에서 빠짐)
    label: str | None = None  # 인쇄된 쪽 번호(MinerU page_number 블록에서). extra.label_inferred면 앞뒤 쪽에서 메운 것
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _clean({"number": self.number, "width": self.width, "height": self.height, "kind": self.kind,
                       "label": self.label, "extra": self.extra})

    @classmethod
    def from_dict(cls, d: dict) -> "Page":
        return cls(**{k: v for k, v in d.items() if k in _FIELDS["Page"]})


@dataclass
class Meta:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    route: str | None = None  # mineru | arxiv-html
    input: str | None = None  # 사용자가 준 입력 그대로
    pdf: str | None = None
    arxiv_id: str | None = None
    pages: int | None = None  # 원문 쪽 수(PDF 경로만)
    tools: dict = field(default_factory=dict)  # {"mineru": {"version", "tier", "parse_mode"}, "latexml": {"errors"}}
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _clean({f.name: getattr(self, f.name) for f in fields(self)})

    @classmethod
    def from_dict(cls, d: dict) -> "Meta":
        return cls(**{k: v for k, v in d.items() if k in _FIELDS["Meta"]})


@dataclass
class Issue:
    """검사에서 찾은 문제. page는 1부터, block은 블록 id, span은 그 블록 조각 번호, ref는 참고문헌 번호."""

    page: int
    kind: str  # table | repeat | low_recall | low_precision
    detail: str = ""
    block: str | None = None
    span: int | None = None
    ref: int | None = None

    def to_dict(self) -> dict:
        return _clean({"page": self.page, "kind": self.kind, "detail": self.detail, "block": self.block,
                       "span": self.span, "ref": self.ref})

    @classmethod
    def from_dict(cls, d: dict) -> "Issue":
        return cls(**{k: v for k, v in d.items() if k in _FIELDS["Issue"]})

    def __str__(self) -> str:
        return f"p.{self.page} {self.kind}: {self.detail}"


@dataclass
class Document:
    meta: Meta = field(default_factory=Meta)
    blocks: list[Block] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    assets: list[Asset] = field(default_factory=list)
    pages: list[Page] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # 결과를 믿기 전에 볼 것(빠진 그림, 깨졌을 수 있는 표, 스캔 쪽 …)
    notes: list[str] = field(default_factory=list)  # 알림일 뿐 품질 문제가 아닌 것(걷어 낸 LaTeX 구문, 대조 못 함 …)
    page_scores: dict[int, tuple[float, float]] = field(default_factory=dict)  # 쪽 → (글자층 회수율, 정밀도)
    extra: dict = field(default_factory=dict)
    _next_id: int = field(default=0, repr=False, compare=False)

    # 블록 다루기 -----------------------------------------------------------
    def new_id(self) -> str:
        used = {b.id for b in self.blocks}
        while True:
            self._next_id += 1
            bid = f"b{self._next_id}"
            if bid not in used:
                return bid

    def add(self, block: Block, index: int | None = None) -> Block:
        if not block.id:
            block.id = self.new_id()
        if index is None:
            self.blocks.append(block)
        else:
            self.blocks.insert(index, block)
        return block

    def block(self, bid: str) -> Block | None:
        return next((b for b in self.blocks if b.id == bid), None)

    def asset(self, name: str) -> Asset | None:
        return next((a for a in self.assets if a.name == name), None)

    def page(self, number: int) -> Page | None:
        return next((p for p in self.pages if p.number == number), None)

    def prune_assets(self) -> None:
        """어느 블록도 쓰지 않는 그림 자산을 뺀다."""
        used = {b.content for b in self.blocks if b.type == "figure"}
        self.assets = [a for a in self.assets if a.kind != "image" or a.name in used]

    def remove_page(self, number: int, *, rejoin=None) -> int:
        """한 쪽의 블록·참고문헌을 뺀다. 여러 쪽에 걸친 블록은 그 쪽 조각만 빼고 남은 조각을 rejoin으로 다시 잇는다.
        뺀 자리(다른 블록을 넣을 위치)를 돌려준다."""
        from ..util import join_continued

        rejoin = rejoin or join_continued
        keep, at = [], None
        for b in self.blocks:
            if b.spans and any(s.page == number for s in b.spans):
                rest = [s for s in b.spans if s.page != number]
                if at is None:
                    at = len(keep)
                if not rest:
                    continue
                b.spans = rest if len(rest) > 1 else []
                b.page, b.bbox = rest[0].page, rest[0].bbox
                text = rest[0].content
                for s in rest[1:]:
                    text = rejoin(text, s.content)
                b.content = text
                keep.append(b)
            elif not b.spans and b.page == number:
                if at is None:
                    at = len(keep)
            else:
                keep.append(b)
        if at is None:
            at = next((i for i, b in enumerate(keep) if b.page is not None and b.page > number), len(keep))
        gone = {b.id for b in self.blocks} - {b.id for b in keep}
        for b in keep:
            if b.parent in gone:
                b.parent = None
        self.blocks = keep
        self.references = [r for r in self.references if r.page != number]
        self.prune_assets()
        return at

    # JSON ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "meta": self.meta.to_dict(),
            "pages": [p.to_dict() for p in self.pages],
            "blocks": [b.to_dict() for b in self.blocks],
            "references": [r.to_dict() for r in self.references],
            "assets": [a.to_dict() for a in self.assets],
            "issues": [i.to_dict() for i in self.issues],
            "fixes": list(self.fixes),
            "warnings": list(self.warnings),
            "notes": list(self.notes),
            "page_scores": {str(k): [round(a, 4), round(b, 4)] for k, (a, b) in self.page_scores.items()},
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Document":
        v = d.get("schema_version")
        if not isinstance(v, int) or v < 1 or v > SCHEMA_VERSION:
            raise SchemaError(f"document.json 스키마 버전 {v!r}을 읽을 수 없다(지원: 1–{SCHEMA_VERSION})", version=v)
        doc = cls(
            meta=Meta.from_dict(d.get("meta", {})),
            pages=[Page.from_dict(p) for p in d.get("pages", [])],
            blocks=[Block.from_dict(b) for b in d.get("blocks", [])],
            references=[Reference.from_dict(r) for r in d.get("references", [])],
            assets=[Asset.from_dict(a) for a in d.get("assets", [])],
            issues=[Issue.from_dict(i) for i in d.get("issues", [])],
            fixes=list(d.get("fixes", [])),
            warnings=list(d.get("warnings", [])),
            notes=list(d.get("notes", [])),
            page_scores={int(k): (v[0], v[1]) for k, v in d.get("page_scores", {}).items()},
            extra=d.get("extra", {}),
        )
        nums = [int(b.id[1:]) for b in doc.blocks if b.id[:1] == "b" and b.id[1:].isdigit()]
        doc._next_id = max(nums, default=0)
        return doc

    def to_json(self, **kw) -> str:
        kw.setdefault("ensure_ascii", False)
        return json.dumps(self.to_dict(), **kw)

    @classmethod
    def from_json(cls, text: str) -> "Document":
        return cls.from_dict(json.loads(text))


# 예전 판이 warnings에 넣던 알림(품질 문제가 아님). 예전 결과를 읽을 때 notes로 옮긴다.
NOTE_PREFIXES = ("걷어 낸 구문:", "원문 PDF가 없어 LaTeX 변환을 글자층과 대조하지 못함", "arXiv 원문 PDF를 받지 못했다",
                 "Crossref 조회를 멈췄다")


def split_notes(warnings: list[str], notes: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(진짜 경고, 알림). 예전 판이 경고로 적은 알림(NOTE_PREFIXES)을 알림으로 옮긴다."""
    from ..texsource import DROP_ENVS  # 예전 '걷어 낸 구문'에 그림 환경이 섞였으면 경고로 둔다(그림이 빠졌다)

    def is_note(w) -> bool:
        w = str(w)
        if not w.startswith(NOTE_PREFIXES):
            return False
        return not (w.startswith("걷어 낸 구문:") and any(f" {e} " in f" {w} " for e in DROP_ENVS))

    real = [w for w in warnings if not is_note(w)]
    moved = [w for w in warnings if is_note(w)]
    return real, list(notes or []) + [w for w in moved if w not in (notes or [])]


_FIELDS: dict[str, set[str]] = {c.__name__: {f.name for f in fields(c)} for c in (Block, Reference, Asset, Page, Meta, Issue)}


def jsonable(value: Any) -> Any:
    """경로 같은 값을 JSON에 넣을 수 있게 바꾼다."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value
