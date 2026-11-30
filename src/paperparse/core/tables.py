"""표 글(HTML 또는 파이프 표)에서 셀 배열을 뽑는다. 나중의 CSV·LaTeX 출력기가 쓴다.

셀 배열: 행의 목록, 행은 셀의 목록, 셀은 {"text": …}와 1이 아닐 때만 "colspan"/"rowspan".
"""
from __future__ import annotations

import re

_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.S | re.I)
_CELL = re.compile(r"<(t[dh])\b([^>]*)>(.*?)</t[dh]\s*>", re.S | re.I)
_SPAN = re.compile(r'\b(colspan|rowspan)\s*=\s*["\']?(\d+)', re.I)
_TAG = re.compile(r"<[^>]+>")
_SEP = re.compile(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?")


def _cell(text: str, attrs: str = "", header: bool = False) -> dict:
    c = {"text": " ".join(_TAG.sub(" ", text).split()) if "<" in text else text.strip()}
    for k, v in _SPAN.findall(attrs):
        if int(v) != 1:
            c[k.lower()] = int(v)
    if header:
        c["header"] = True
    return c


def from_html(html: str) -> list[list[dict]] | None:
    rows = []
    for row in _ROW.findall(html):
        cells = [_cell(body, attrs, tag.lower() == "th") for tag, attrs, body in _CELL.findall(row)]
        if cells:
            rows.append(cells)
    return rows or None


def _split_pipe(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", line)]


def from_pipe(md: str) -> list[list[dict]] | None:
    rows = []
    for line in md.splitlines():
        if not line.strip().startswith("|"):
            continue
        if _SEP.fullmatch(line.strip()):
            if rows:
                for c in rows[-1]:
                    c["header"] = True
            continue
        rows.append([{"text": t} for t in _split_pipe(line)])
    return rows or None


def grid(content: str) -> list[list[dict]] | None:
    """표 글에서 셀 배열을 뽑는다. 표가 아니면 None."""
    if "<t" in content.lower():
        return from_html(content)
    if content.lstrip().startswith("|"):
        return from_pipe(content)
    return None
