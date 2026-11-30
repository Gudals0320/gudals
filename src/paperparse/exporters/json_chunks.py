"""Document → chunks.jsonl (RAG용 조각, 한 줄에 JSON 하나).

- 절(제목) 안에서 블록을 차례로 모아 max_tokens(tiktoken o200k_base)를 넘기 전에 끊는다. 제목이 바뀌면 새 조각.
- 블록 하나가 max_tokens보다 길면 문단 → 줄 → 문장 → 낱말 순으로 겹침 없이 나눈다.
- 블록 글은 paper.md와 같은 Markdown(수식 $…$/$$…$$, 표 HTML/파이프). 머리글·바닥글·쪽 번호는 뺀다. 그림 블록은 캡션만 남는다.
- 조각마다: id, kind(body|references), title, heading_path, text, tokens, page_start, page_end, bboxes[{page, bbox, block}],
  blocks(블록 id), types(블록 종류).
- references=True면 참고문헌을 따로 조각으로(kind="references").
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..core.document import FURNITURE, Block, Document
from ..core.registry import register
from ..processors.references import is_ref_heading
from ..util import count_tokens
from .markdown import render_block

_SENT = re.compile(r"(?<=[.!?。])\s+(?=[\"'(\[A-Z0-9가-힣$\\])")


def _pieces(text: str, max_tokens: int, seps=("\n\n", "\n", "SENT", " ")) -> list[str]:
    """text를 max_tokens 이하 조각들로(겹침 없이, 나눈 자리의 빈칸만 빠짐)."""
    if count_tokens(text) <= max_tokens:
        return [text]
    if not seps:
        # 낱말 하나가 너무 길다: 글자 단위로 자른다
        out, cur = [], ""
        for ch in text:
            if count_tokens(cur + ch) > max_tokens and cur:
                out.append(cur)
                cur = ""
            cur += ch
        return out + ([cur] if cur else [])
    sep, rest = seps[0], seps[1:]
    parts = _SENT.split(text) if sep == "SENT" else text.split(sep)
    joiner = " " if sep == "SENT" else sep
    if len(parts) == 1:
        return _pieces(text, max_tokens, rest)
    out, cur = [], ""
    for p in parts:
        if not p.strip():
            continue
        cand = (cur + joiner + p) if cur else p
        if count_tokens(cand) <= max_tokens:
            cur = cand
            continue
        if cur:
            out.append(cur)
        if count_tokens(p) > max_tokens:
            out.extend(_pieces(p, max_tokens, rest))
            cur = ""
        else:
            cur = p
    if cur:
        out.append(cur)
    return out


def _boxes(b: Block) -> list[dict]:
    if b.spans:
        return [{"page": s.page, "bbox": s.bbox, "block": b.id} for s in b.spans if s.page is not None]
    if b.page is not None:
        return [{"page": b.page, "bbox": b.bbox, "block": b.id}]
    return []


class _Chunker:
    def __init__(self, title: str | None, max_tokens: int):
        self.title, self.max = title, max_tokens
        self.chunks: list[dict] = []
        self.cur: list[tuple[Block | None, str, list[dict]]] = []
        self.path: list[str] = []
        self.kind = "body"

    def flush(self):
        if not self.cur:
            return
        text = "\n\n".join(t for _, t, _ in self.cur)
        boxes = [x for _, _, bx in self.cur for x in bx]
        pages = [x["page"] for x in boxes if x.get("page") is not None]
        blocks = []
        for b, _, _ in self.cur:
            if b is not None and b.id not in blocks:
                blocks.append(b.id)
        types = []
        for b, _, _ in self.cur:
            t = b.type if b is not None else "reference"
            if t not in types:
                types.append(t)
        self.chunks.append({
            "id": f"c{len(self.chunks) + 1:04d}", "kind": self.kind, "title": self.title,
            "heading_path": list(self.path), "text": text, "tokens": count_tokens(text),
            "page_start": min(pages) if pages else None, "page_end": max(pages) if pages else None,
            "bboxes": boxes, "blocks": blocks, "types": types,
        })
        self.cur = []

    def add(self, b: Block | None, text: str, boxes: list[dict]):
        for piece in _pieces(text, self.max):
            cand = "\n\n".join([t for _, t, _ in self.cur] + [piece])
            if self.cur and count_tokens(cand) > self.max:
                self.flush()
            self.cur.append((b, piece, boxes))


def chunks(doc: Document, *, max_tokens: int = 512, references: bool = True) -> list[dict]:
    """Document → 조각 사전 목록."""
    if max_tokens < 16:
        raise ValueError("max_tokens는 16 이상")
    title = doc.meta.title
    ch = _Chunker(title, max_tokens)
    stack: list[tuple[int, str]] = []
    ref_heading = None
    for b in doc.blocks:
        if b.type in FURNITURE or b.type == "references":
            continue
        if b.type == "title":
            if not title:
                ch.title = title = b.content
            continue
        if b.type == "heading":
            ch.flush()
            if references and doc.references and is_ref_heading(b):
                ref_heading = b.content
            lvl = b.level or 2
            stack = [(l, t) for l, t in stack if l < lvl] + [(lvl, b.content)]
            ch.path = [t for _, t in stack]
            continue
        if b.type == "figure":
            continue
        text = render_block(b, doc).strip()
        if not text:
            continue
        ch.add(b, text, _boxes(b))
    ch.flush()
    if references and doc.references:
        ch.kind = "references"
        ch.path = [ref_heading or "References"]
        for r in doc.references:
            box = [{"page": r.page, "bbox": r.bbox, "block": None}] if r.page is not None else []
            ch.add(None, r.text, box)
        ch.flush()
    for c in ch.chunks:
        c["bboxes"] = [{k: v for k, v in x.items() if v is not None} for x in c["bboxes"]]
    return ch.chunks


@register("exporter", "json_chunks", label="RAG 조각(JSONL)", extensions=[".jsonl"],
          description="절·문단 단위 조각 chunks.jsonl(제목 경로, 쪽 범위, 좌표, o200k 토큰 수, 최대 토큰 이하로 겹침 없이 나눔)",
          when="Use to index the paper for retrieval/embedding (RAG); each line is a self-describing chunk with page and bbox provenance.",
          tools=[], optional_tools=[], outputs=["chunks"],
          options={"max_tokens": {"type": "int", "default": 512, "description": "조각 최대 토큰(o200k_base)"},
                   "references": {"type": "bool", "default": True, "description": "참고문헌을 따로 조각으로"}})
def export(doc: Document, outdir: Path, ctx=None, *, max_tokens: int = 512, references: bool = True) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / "chunks.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for c in chunks(doc, max_tokens=int(max_tokens), references=bool(references)):
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    return {"chunks": str(path)}
