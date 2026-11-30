"""MinerU flash 결과(DOCX·PPTX·XLSX를 MinerU가 직접 읽은 것) → Document.

MinerU 4.2.3의 office 결과는 PDF와 같은 structured_content.json 꼴이다. 쪽(page) 하나가 문서 전체(DOCX), 슬라이드
하나(PPTX), 시트 하나(XLSX)이고, 위치(bbox)는 없다. mineru_pdf의 블록 만들기를 그대로 쓰고 다음을 고친다.
- 경로(route)는 mineru-office, meta.extra에 input_kind="office", file_suffix, 쪽 단위(page_unit: page|slide|sheet).
- 그림 블록의 내용이 캡션과 같으면(DOCX 대체 글) 덧붙은 문단을 지운다. 캡션의 *기울임* 표시는 벗긴다.
- 표 바로 앞의 'Table n: …' 문단은 그 표의 캡션으로 바꾼다.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..core.document import Document
from ..core.registry import register
from .mineru_pdf import from_structured, load_structured

OFFICE_EXTS = (".docx", ".pptx", ".xlsx")
UNITS = {"slide": "slide", "sheet": "sheet"}
_CAP = re.compile(r"^\*?\s*(Table|Tab\.|Figure|Fig\.)\s*\d+[.:]", re.I)


def _unstar(s: str) -> str:
    s = s.strip()
    return s[1:-1].strip() if len(s) > 2 and s.startswith("*") and s.endswith("*") and not s.startswith("**") else s


def is_office_zip(sc: dict) -> bool:
    return f".{(sc.get('metadata', {}) or {}).get('file_suffix', '')}".lower() in OFFICE_EXTS


def adapt(doc: Document, sc: dict) -> Document:
    md = sc.get("metadata", {}) or {}
    docmeta = md.get("document", {}) or {}
    unit = UNITS.get(docmeta.get("page_count_kind", ""), "page")
    doc.meta.route = "mineru-office"
    doc.meta.title = doc.meta.title or docmeta.get("title")
    doc.meta.extra.update(input_kind="office", file_suffix=md.get("file_suffix"), page_unit=unit)
    for p in doc.pages:
        p.extra["unit"] = unit
    drop = set()
    by_id = {b.id: b for b in doc.blocks}
    for b in doc.blocks:
        if b.type == "caption":
            b.content = _unstar(b.content)
    for b in doc.blocks:
        if b.extra.get("role") == "figure_content" and b.parent in by_id:
            caps = [c.content for c in doc.blocks if c.type == "caption" and c.parent == b.parent]
            if b.content.strip() in caps or not b.content.strip():
                drop.add(b.id)
    blocks = [b for b in doc.blocks if b.id not in drop]
    for i, b in enumerate(blocks[:-1]):
        nxt = blocks[i + 1]
        if b.type == "paragraph" and nxt.type == "table" and _CAP.match(b.content or "") and b.page == nxt.page:
            b.type, b.content, b.parent = "caption", _unstar(b.content), nxt.id
            b.extra["position"] = "above"
    doc.blocks = blocks
    return doc


@register("importer", label="Office 문서(MinerU)", kinds=("office",), extensions=list(OFFICE_EXTS), tools=[],
          requires=["mineru"],
          description="Word·PowerPoint·Excel 파일을 MinerU(flash, GPU 없이)로 읽는다. 쪽 = 문서/슬라이드/시트",
          when="Use for .docx/.pptx/.xlsx files; text, tables and Word equations come out directly, no OCR.")
class MinerUOffice:
    """MinerU office 결과 zip → Document."""

    name = "mineru_office"
    kinds = ("office",)

    def load(self, zip_path: Path, *, source: Path | None = None, input: str | None = None,
             structured: dict | None = None) -> Document:
        sc = structured if structured is not None else load_structured(zip_path)
        doc = from_structured(sc, zip_path=zip_path, pdf=None, input=input)
        if source is not None:
            doc.meta.extra["source_file"] = str(source)
        return adapt(doc, sc)
