"""입력기·처리기·출력기 등록부와 입력 형식 판별.

- 입력기: load(...) -> Document 를 가진 객체(이름, 받는 입력 형식 kinds).
- 처리기: fn(doc, ctx) -> Document.
- 출력기: fn(doc, outdir, ctx, **옵션) -> {출력 이름: 경로 또는 경로 목록}.

register(kind, name, **meta)의 meta는 UI·에이전트가 보는 설명이다. 출력기는 label(한국어), extensions, description(한국어 한 줄),
when(형식을 고르는 에이전트를 위한 한 줄), tools(꼭 있어야 하는 외부 도구), optional_tools(있으면 쓰는 도구, 예: 컴파일),
options({이름: {"type", "default", "description"}})를 둔다. exporter_info()가 도구가 있는지와 함께 돌려준다.
"""
from __future__ import annotations

import importlib
import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..errors import InputNotFound, UnknownComponent, UnsupportedInput

KINDS = ("importer", "processor", "exporter")
_REG: dict[str, dict[str, Any]] = {k: {} for k in KINDS}
_META: dict[str, dict[str, dict]] = {k: {} for k in KINDS}
_PACKAGES = {"importer": "paperparse.importers", "processor": "paperparse.processors", "exporter": "paperparse.exporters"}


def register(kind: str, name: str | None = None, **meta: Any) -> Callable:
    if kind not in KINDS:
        raise ValueError(kind)

    def deco(obj):
        n = name or getattr(obj, "name", None) or obj.__name__
        _REG[kind][n] = obj
        if meta:
            _META[kind][n] = meta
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


def meta(kind: str, name: str) -> dict:
    """등록할 때 준 설명(없으면 빈 사전)."""
    get(kind, name)
    return dict(_META[kind].get(name, {}))


def tool_path(tool: str) -> str | None:
    """외부 도구의 실행 파일 경로(PATH에서), 없으면 None."""
    return shutil.which(tool)


def exporter_info(name: str | None = None) -> list[dict]:
    """출력기 목록과 설명. 도구마다 있는지 보고 available(꼭 필요한 도구가 모두 있음)과 missing_tools를 붙인다. JSON으로 옮길 수 있다."""
    out = []
    for n in ([name] if name else names("exporter")):
        m = meta("exporter", n)
        tools = list(m.get("tools", []))
        optional = list(m.get("optional_tools", []))
        found = {t: tool_path(t) for t in tools + optional}
        out.append({
            "name": n,
            "label": m.get("label", n),
            "extensions": list(m.get("extensions", [])),
            "description": m.get("description", ""),
            "when": m.get("when", ""),
            "tools": tools,
            "optional_tools": optional,
            "options": m.get("options", {}),
            "outputs": list(m.get("outputs", [])),
            "tools_found": found,
            "missing_tools": [t for t in tools if not found[t]],
            "available": all(found[t] for t in tools),
        })
    return out


def importer_info(name: str | None = None) -> list[dict]:
    """입력기 목록과 설명(받는 입력 종류 kinds, 확장자, 꼭 필요한 외부 도구, MinerU가 필요한지). JSON으로 옮길 수 있다."""
    out = []
    for n in ([name] if name else names("importer")):
        m = meta("importer", n)
        obj = get("importer", n)
        tools = list(m.get("tools", []))
        found = {t: tool_path(t) for t in tools}
        out.append({
            "name": n,
            "label": m.get("label", n),
            "kinds": list(m.get("kinds", getattr(obj, "kinds", ()))),
            "extensions": list(m.get("extensions", [])),
            "description": m.get("description", ""),
            "when": m.get("when", ""),
            "tools": tools,
            "requires": list(m.get("requires", [])),
            "tools_found": found,
            "missing_tools": [t for t in tools if not found[t]],
            "available": all(found[t] for t in tools),
        })
    return out


def input_extensions() -> list[str]:
    """받는 파일 확장자(입력기 메타데이터에서, 겹침 없이 차례대로)."""
    seen: list[str] = []
    for info in importer_info():
        for e in info["extensions"]:
            if e not in seen:
                seen.append(e)
    return seen


def importer(name: str):
    return get("importer", name)


def processor(name: str):
    return get("processor", name)


def exporter(name: str):
    return get("exporter", name)


OFFICE_EXTS = (".docx", ".pptx", ".xlsx")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".gif")
TEX_EXTS = (".tex", ".ltx", ".latex")
# 입력 종류 → 그 입력을 Document로 만드는 입력기
KIND_IMPORTER = {"pdf": "mineru_pdf", "pdf_dir": "mineru_pdf", "mineru_zip": "mineru_pdf", "arxiv": "arxiv_html",
                 "arxiv_html": "arxiv_html", "office": "mineru_office", "image": "image", "latex": "latex_source"}


@dataclass
class InputSpec:
    """판별한 입력 하나. kind: pdf | pdf_dir | arxiv | mineru_zip | arxiv_html | office | image | latex"""

    kind: str
    raw: str
    path: Path | None = None
    arxiv_id: str | None = None


def detect_input(raw: str) -> InputSpec:
    """입력 문자열의 형식을 판별한다. 알 수 없으면 InputNotFound(경로 꼴인데 없음) 또는 UnsupportedInput."""
    from ..arxiv import parse_id

    from .. import texsource

    p = Path(raw)
    if p.exists():
        if p.is_dir():
            if not any(p.glob("*.pdf")) and texsource.has_main_tex(p):
                return InputSpec("latex", raw, p)
            return InputSpec("pdf_dir", raw, p)
        suf = p.suffix.lower()
        name = p.name.lower()
        if suf == ".pdf":
            return InputSpec("pdf", raw, p)
        if suf == ".zip":
            try:
                with zipfile.ZipFile(p) as zf:
                    names_ = zf.namelist()
            except zipfile.BadZipFile:
                names_ = []
            if "structured_content.json" in names_:
                return InputSpec("mineru_zip", raw, p)
            if any(n.lower().endswith(TEX_EXTS) for n in names_):
                return InputSpec("latex", raw, p)
            raise UnsupportedInput(f"MinerU 결과 zip도 LaTeX 묶음도 아니다(structured_content.json·.tex 없음): {raw}",
                                   input=raw)
        if suf in OFFICE_EXTS:
            return InputSpec("office", raw, p)
        if suf in IMAGE_EXTS:
            return InputSpec("image", raw, p)
        if suf in TEX_EXTS:
            return InputSpec("latex", raw, p)
        if texsource.archive_name(name):
            if texsource.is_latex_archive(p):
                return InputSpec("latex", raw, p, parse_id(re.sub(r"^arxiv-", "", p.name.split(".tar")[0].removesuffix(".tgz").removesuffix(".gz"), flags=re.I)))
            raise UnsupportedInput(f"LaTeX가 든 묶음이 아니다: {raw}", input=raw)
        if suf in (".html", ".htm"):
            return InputSpec("arxiv_html", raw, p, parse_id(p.stem.replace("_", "/")))
        raise UnsupportedInput(f"지원하지 않는 파일 형식: {raw} (받는 것: {', '.join(input_extensions())})", input=raw)
    aid = parse_id(raw)
    if aid:
        return InputSpec("arxiv", raw, None, aid)
    if p.suffix or "/" in raw or "\\" in raw:
        raise InputNotFound(f"입력 파일이 없다: {raw}", input=raw)
    raise UnsupportedInput(f"입력을 알 수 없다(PDF·문서·그림·LaTeX 경로, 폴더, arXiv ID/URL이 아님): {raw}", input=raw)
