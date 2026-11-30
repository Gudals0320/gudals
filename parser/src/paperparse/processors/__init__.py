"""처리기: Document를 고친다. fn(doc, ctx) -> Document. 불러오면 등록부에 이름이 올라간다.

경로별 기본 사슬은 DEFAULT_CHAINS. pipeline의 Options.processors로 바꿀 수 있다.
"""
from . import covers, crossref, references, repair  # noqa: F401

DEFAULT_CHAINS = {
    "mineru": ["covers", "repair", "references"],
    "arxiv-html": ["references"],
    "latex": ["references"],
    "mineru-office": ["references"],
}
