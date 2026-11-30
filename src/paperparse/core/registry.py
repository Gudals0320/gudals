"""입력기·처리기·출력기 등록부와 입력 형식 판별.

- 입력기: load(...) -> Document 를 가진 객체(이름, 받는 입력 형식 kinds).
- 처리기: fn(doc, ctx) -> Document.
- 출력기: fn(doc, outdir, ctx) -> {출력 이름: 경로 또는 경로 목록}.
"""
from __future__ import annotations

import importlib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..errors import InputNotFound, UnknownComponent, UnsupportedInput

KINDS = ("importer", "processor", "exporter")
_REG: dict[str, dict[str, Any]] = {k: {} for k in KINDS}
_PACKAGES = {"importer": "paperparse.importers", "processor": "paperparse.processors", "exporter": "paperparse.exporters"}


def register(kind: str, name: str | None = None) -> Callable:
    if kind not in KINDS:
        raise ValueError(kind)

    def deco(obj):
        _REG[kind][name or getattr(obj, "name", None) or obj.__name__] = obj
        return obj

    return deco


def _load(kind: str) -> None:
    importlib.import_module(_PACKAGES[kind])


def get(kind: str, name: str) -> Any:
    _load(kind)
    try:
        return _REG[kind][name]
    except KeyError:
        raise UnknownComponent(f"{kind} '{name}'이 없다(있는 것: {', '.join(names(kind))})", kind=kind, name=name) from None


def names(kind: str) -> list[str]:
    _load(kind)
    return sorted(_REG[kind])


def importer(name: str):
    return get("importer", name)


def processor(name: str):
    return get("processor", name)


def exporter(name: str):
    return get("exporter", name)


@dataclass
class InputSpec:
    """판별한 입력 하나. kind: pdf | pdf_dir | arxiv | mineru_zip | arxiv_html"""

    kind: str
    raw: str
    path: Path | None = None
    arxiv_id: str | None = None


def detect_input(raw: str) -> InputSpec:
    """입력 문자열의 형식을 판별한다. 알 수 없으면 InputNotFound(경로 꼴인데 없음) 또는 UnsupportedInput."""
    from ..arxiv import parse_id

    p = Path(raw)
    if p.exists():
        if p.is_dir():
            return InputSpec("pdf_dir", raw, p)
        suf = p.suffix.lower()
        if suf == ".pdf":
            return InputSpec("pdf", raw, p)
        if suf == ".zip":
            try:
                with zipfile.ZipFile(p) as zf:
                    if "structured_content.json" in zf.namelist():
                        return InputSpec("mineru_zip", raw, p)
            except zipfile.BadZipFile:
                pass
            raise UnsupportedInput(f"MinerU 결과 zip이 아니다(structured_content.json 없음): {raw}", input=raw)
        if suf in (".html", ".htm"):
            return InputSpec("arxiv_html", raw, p, parse_id(p.stem.replace("_", "/")))
        raise UnsupportedInput(f"지원하지 않는 파일 형식: {raw}", input=raw)
    aid = parse_id(raw)
    if aid:
        return InputSpec("arxiv", raw, None, aid)
    if p.suffix or "/" in raw or "\\" in raw:
        raise InputNotFound(f"입력 파일이 없다: {raw}", input=raw)
    raise UnsupportedInput(f"입력을 알 수 없다(PDF 경로, 폴더, arXiv ID/URL이 아님): {raw}", input=raw)
