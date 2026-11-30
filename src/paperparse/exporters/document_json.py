"""Document → document.json (스키마 버전 포함). 앱의 원문 대조 화면과 다른 출력기의 입력."""
from __future__ import annotations

from pathlib import Path

from ..core.document import Document
from ..core.registry import register


@register("exporter", "document_json")
def export(doc: Document, outdir: Path, ctx=None) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / "document.json"
    path.write_text(doc.to_json(), encoding="utf-8")
    return {"document_json": str(path)}
