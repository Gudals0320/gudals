"""출판사가 앞에 붙이는 표지(IOP, AIP Publishing)를 찾아 그 쪽을 뺀다. 쪽은 Page.kind = "cover"로 남는다.
표지의 제목(AIP의 'RESEARCH ARTICLE | 날짜' 등)을 문서 제목으로 잡았으면 남은 첫 제목으로 바꾼다."""
from __future__ import annotations

import re

from ..core.document import Document
from ..core.registry import register

COVER_MARKERS = (("to cite this article", "you may also like"), ("to cite this article", "view the article online"))
# AIP Publishing(Phys. Plasmas, J. Appl. Phys., Rev. Sci. Instrum., APL …) 내려받기 표지
AIP_MARKER = "articles you may be interested in"
AIP_ALSO = ("check for updates", "view online", "export citation", "aip publishing", "american institute of physics",
            "doi.org/10.1063")


def is_cover_text(text: str) -> bool:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).lower()  # [article online](url) → article online
    if any(all(m in text for m in group) for group in COVER_MARKERS):
        return True
    return AIP_MARKER in text and any(m in text for m in AIP_ALSO)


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
        cover_titles = {b.content for b in doc.blocks if b.type == "title" and b.page == 1}
        doc.remove_page(1)
        if doc.meta.title is None or doc.meta.title in cover_titles:
            t = next((b.content for b in doc.blocks if b.type == "title" and b.content), None)
            if t is None:
                t = next((b.content for b in doc.blocks if b.type == "heading" and b.content), None)
            doc.meta.title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t).strip() if t else doc.meta.title
    return doc
