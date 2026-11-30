"""MinerU structured_content.json → Markdown.

- 쪽마다 <!-- p.N --> 표시를 둔다(인용할 때 원문 쪽을 찾게).
- 쪽 번호, 머리글, 바닥글, arXiv 옆면 도장은 버린다.
- 참고문헌 항목(ref_text)은 따로 모은다. 각주는 그 쪽 끝에 인용 블록으로 둔다.
- 표 HTML의 속성을 걷어 내고, 캡션은 위치(위/아래)대로 붙인다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .util import slim_html

SKIP = {"page_number", "header", "footer", "aside_text"}
REF_TITLE = re.compile(r"^\W*(references|bibliography|literature cited|works cited|참고\s*문헌)\W*$", re.I)
# 출판사가 앞에 붙이는 표지(IOP 등): 본문이 아니다.
COVER_MARKERS = (("to cite this article", "you may also like"), ("to cite this article", "view the article online"))
ARXIV_STAMP = re.compile(r"arXiv:\s*([a-z\-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(v\d+)?", re.I)


@dataclass
class Rendered:
    markdown: str
    references: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    title: str | None = None
    arxiv_id: str | None = None
    pages: int = 0


def _inline(text: str) -> str:
    text = slim_html(text or "")
    return re.sub(r"[ \t]+", " ", text).strip()


def _captions(block: dict) -> tuple[list[str], list[str]]:
    """블록 위 캡션과 아래 캡션."""
    top = block.get("bbox", [0, 0, 0, 0])[1]
    above, below = [], []
    for cap in block.get("captions") or []:
        text = _inline(cap.get("content", ""))
        if not text:
            continue
        (above if cap.get("bbox", [0, 1])[1] < top else below).append(text)
    return above, below


def _join_continued(prev: str, nxt: str) -> str:
    if re.search(r"[A-Za-z]-$", prev) and re.match(r"[a-z]", nxt):
        return prev[:-1] + nxt
    return prev + " " + nxt


def is_cover(page: dict) -> bool:
    text = " ".join((b.get("content") or "") for b in page.get("blocks", []))
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).lower()  # [article online](url) → article online
    return any(all(m in text for m in group) for group in COVER_MARKERS)


def render(sc: dict, *, page_anchors: bool = True) -> Rendered:
    parts: list[str] = []
    kinds: list[str] = []
    out = Rendered(markdown="", pages=len(sc.get("pages", [])))
    ref_marker = None
    # 각주는 다음 쪽으로 이어지는 문단이 끝난 뒤에 내보낸다(문단 합치기를 막지 않게).
    notes: list[str] = []

    def emit(text: str, kind: str = "block") -> None:
        parts.append(text)
        kinds.append(kind)

    def flush_notes() -> None:
        if notes:
            parts.append("\n".join(f"> {n}" for n in notes))
            kinds.append("footnote")
            notes.clear()

    for page in sc.get("pages", []):
        if page["page_idx"] == 0 and is_cover(page):
            continue
        pno = page["page_idx"] + 1
        anchor = page_anchors
        for b in page.get("blocks", []):
            t = b.get("type")
            c = (b.get("content") or "").strip()
            if t == "aside_text":
                m = ARXIV_STAMP.search(c)
                if m and not out.arxiv_id:
                    out.arxiv_id = m.group(1) + (m.group(2) or "")
                continue
            if t in SKIP:
                continue
            if t == "ref_text":
                if c:
                    out.references.append(_inline(c))
                continue
            if t == "page_footnote":
                if c:
                    notes.append(_inline(c))
                continue
            if t == "text" and b.get("continues_prev") and kinds and kinds[-1] == "text" and c:
                parts[-1] = _join_continued(parts[-1], _inline(c))
                continue
            flush_notes()
            if anchor:
                emit(f"<!-- p.{pno} -->", "anchor")
                anchor = False
            if t == "doc_title":
                out.title = out.title or _inline(c)
                emit("# " + _inline(c), "title")
            elif t == "paragraph_title":
                level = min(6, max(2, int(b.get("level") or 2)))
                emit("#" * level + " " + _inline(c), "title")
                if REF_TITLE.match(re.sub(r"[*_#\d.]", "", c)) and ref_marker is None:
                    ref_marker = len(parts)
                    emit("", "refmark")
            elif t == "text":
                if c:
                    emit(_inline(c), "text")
            elif t == "equation":
                if c:
                    emit(f"$$\n{c}\n$$", "equation")
            elif t == "table":
                above, below = _captions(b)
                for cap in above:
                    emit(cap, "caption")
                if c:
                    emit(slim_html(c).strip(), "table")
                for cap in below + [_inline(f.get("content", "")) for f in b.get("footnotes") or []]:
                    if cap:
                        emit(cap, "caption")
            elif t in ("image", "chart"):
                above, below = _captions(b)
                for cap in above:
                    emit(cap, "caption")
                src = b.get("image_source")
                if src:
                    out.images.append(src)
                    emit(f"![]({src})", "image")
                if c:
                    emit(slim_html(c).strip(), "table" if "<t" in c else "text")
                for cap in below + [_inline(f.get("content", "")) for f in b.get("footnotes") or []]:
                    if cap:
                        emit(cap, "caption")
            elif t == "code":
                above, below = _captions(b)
                for cap in above:
                    emit(cap, "caption")
                if c:
                    emit(c if b.get("sub_type") == "algorithm" else f"~~~\n{c}\n~~~", "code")
                for cap in below:
                    emit(cap, "caption")
            elif c:
                emit(_inline(c), "text")
    flush_notes()

    if out.references:
        pointer = f"*References: {len(out.references)} entries in references.md*"
        if ref_marker is not None:
            parts[ref_marker] = pointer
        else:
            parts.append("## References\n\n" + pointer)
    parts = [p for p in parts if p]
    out.markdown = "\n\n".join(parts).strip() + "\n"
    return out
