"""참고문헌 자리 잡기: 본문에 references 블록(안내 한 줄 또는 목록이 들어갈 자리)을 둔다.

참고문헌 제목(References, Bibliography, 참고 문헌 …) 바로 뒤에 두고, 제목이 없으면 끝에 '## References'와 함께 붙인다.
참고문헌 항목은 입력기가 모은다(MinerU ref_text, LaTeXML bibitem).
"""
from __future__ import annotations

import re

from ..core.document import Block, Document
from ..core.registry import register

REF_TITLE = re.compile(r"^\W*(references|bibliography|literature cited|works cited|참고\s*문헌)\W*$", re.I)


def is_ref_heading(b: Block) -> bool:
    return b.type == "heading" and bool(REF_TITLE.match(re.sub(r"[*_#\d.]", "", b.content)))


@register("processor", "references")
def place_references(doc: Document, ctx=None) -> Document:
    if not doc.references or any(b.type == "references" for b in doc.blocks):
        return doc
    for i, b in enumerate(doc.blocks):
        if is_ref_heading(b):
            doc.add(Block("references", page=b.page, source=b.source), i + 1)
            return doc
    doc.add(Block("heading", "References", level=2))
    doc.add(Block("references"))
    return doc
