"""참고문헌 DOI 찾기(Crossref, 네트워크). 기본 사슬에는 없다: 앱 설정 network_lookups나 CLI --crossref가 사슬 끝에 붙인다.

각 Reference.extra에 doi, arxiv_id, resolved{via: crossref|text|None, score, title, year}를 남긴다(bibtex 출력기가 읽는다).
조회가 네트워크 문제로 실패하면 남은 항목은 건너뛰고 알림(notes) 한 줄을 남긴다(본문 품질과는 상관없다). 캐시: <home>/cache/crossref.
"""
from __future__ import annotations

from ..core.document import Document
from ..core.registry import register


@register("processor", "crossref")
def lookup(doc: Document, ctx=None) -> Document:
    from ..library import crossref

    if not doc.references:
        return doc

    def progress(i: int, n: int) -> None:
        if ctx is not None and (i == 1 or i % 10 == 0):
            ctx.emit("process", f"참고문헌 DOI 찾기(Crossref) {i}/{n}", level="debug", current=i, total=n,
                     processor="crossref")

    stats = crossref.resolve_references(doc, crossref.Client(), progress=progress)
    doc.extra["crossref"] = stats
    if stats.get("error"):
        doc.notes.append(f"Crossref 조회를 멈췄다: {stats['error']}")
    return doc
