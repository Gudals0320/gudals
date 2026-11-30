"""처리기·출력기가 함께 쓰는 맥락: 원문 PDF, 작업 폴더, MinerU, 진행 알림."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .progress import Reporter


def text_layer(pdf: Path) -> list[str]:
    """PDF 쪽마다의 글자층."""
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return [p.get_text() for p in doc]


@dataclass
class Context:
    slug: str = ""
    pdf: Path | None = None
    workdir: Path | None = None
    mineru_exe: Path | None = None
    fix: bool = True  # 문제 쪽을 MinerU로 다시 돌린다
    report: Reporter = field(default_factory=Reporter)
    _layers: list[str] | None = field(default=None, repr=False)

    def text_layer(self) -> list[str] | None:
        if self._layers is None and self.pdf is not None:
            self._layers = text_layer(self.pdf)
        return self._layers

    def emit(self, stage: str, message: str = "", **kw) -> None:
        kw.setdefault("doc", self.slug or None)
        self.report(stage, message, **kw)
