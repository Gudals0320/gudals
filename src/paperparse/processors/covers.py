"""출판사가 앞에 붙이는 표지(IOP 등)를 찾아 그 쪽을 뺀다. 쪽은 Page.kind = "cover"로 남는다."""
from __future__ import annotations

import re

from ..core.document import Document
from ..core.registry import register

COVER_MARKERS = (("to cite this article", "you may also like"), ("to cite this article", "view the article online"))


def is_cover_text(text: str) -> bool:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).lower()  # [article online](url) → article online
    return any(all(m in text for m in group) for group in COVER_MARKERS)


def page_text(doc: Document, number: int) -> str:
    """쪽의 모든 블록 글(머리글 등 포함, 캡션 제외)과 참고문헌."""
    out = []
    for b in doc.blocks:
        if b.type == "caption":
            continue
        if b.spans:
            out += [s.content for s in b.spans if s.page == number]
        elif b.page == number:
            out.append(b.content)
    out += [r.text for r in doc.references if r.page == number]
    return " ".join(out)


def is_cover(doc: Document, number: int = 1) -> bool:
    return is_cover_text(page_text(doc, number))


@register("processor", "covers")
def drop_covers(doc: Document, ctx=None) -> Document:
    """첫 쪽이 출판사 표지면 뺀다."""
    first = doc.page(1)
    if first is not None and (first.kind == "cover" or is_cover(doc, 1)):
        first.kind = "cover"
        doc.remove_page(1)
    return doc
