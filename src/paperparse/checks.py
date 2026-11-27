"""출력 품질 검사: 글자층에서 와 깨진 표 셀, VLM 반복 환각."""
from __future__ import annotations

import re
from dataclasses import dataclass

_CELL_HTML = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_SYMBOL_PAIR = re.compile(r"([^\w\s])\1")
_NUMERIC = re.compile(r"[\d.,%±+\-–\s()]+")
# 1–60자 단위가 공백을 사이에 두고 8번 이상 연달아 나온다.
_REPEAT = re.compile(r"(\S.{0,59}?)(?:\s*\1){7,}", re.S)


def table_cells(table: str) -> list[str]:
    """HTML 표나 파이프 표에서 셀 글자를 꺼낸다."""
    if "<t" in table.lower():
        return [re.sub(r"<[^>]+>", " ", c).strip() for c in _CELL_HTML.findall(table)]
    cells = []
    for line in table.splitlines():
        line = line.strip()
        if not line.startswith("|") or re.fullmatch(r"\|[\s:|\-]+\|?", line):
            continue
        cells += [c.strip() for c in line.strip("|").split("|")]
    return cells


def _pair_coverage(s: str) -> float:
    """연달아 같은 글자가 짝지어 나온 비율(겹치지 않게 센다)."""
    s = re.sub(r"\s", "", s)
    i = covered = 0
    while i < len(s) - 1:
        if s[i] == s[i + 1]:
            covered += 2
            i += 2
        else:
            i += 1
    return covered / len(s) if s else 0.0


def garbled_cell(cell: str) -> bool:
    """겹쳐 쌓인 글자를 글자층에서 읽어 '33××33,, 6644'처럼 글자가 짝지어 섞인 셀."""
    compact = re.sub(r"\s", "", cell)
    if len(compact) < 6 or _NUMERIC.fullmatch(cell):
        return False
    return _pair_coverage(cell) >= 0.5 and bool(_SYMBOL_PAIR.search(compact))


def garbled_cells(table: str) -> list[str]:
    return [c for c in table_cells(table) if garbled_cell(c)]


def table_is_garbled(table: str) -> bool:
    return len(garbled_cells(table)) >= 2


@dataclass
class Repetition:
    start: int
    end: int
    unit: str
    count: int


def find_repetitions(text: str, *, min_span: int = 40, min_count: int = 8) -> list[Repetition]:
    """같은 단위가 min_count번 이상 이어진 곳. 구두점만으로 된 단위(표 구분선 등)는 뺀다."""
    found = []
    for m in _REPEAT.finditer(text):
        unit = m.group(1)
        if not re.search(r"[^\W_]", unit) or m.end() - m.start() < min_span:
            continue
        count = len(re.findall(re.escape(unit), m.group(0)))
        if count >= min_count:
            found.append(Repetition(m.start(), m.end(), unit, count))
    return found


def collapse_repetitions(text: str, **kw) -> tuple[str, list[Repetition]]:
    """반복 구간을 단위 하나와 표시로 줄인다."""
    reps = find_repetitions(text, **kw)
    for r in reversed(reps):
        text = text[: r.start] + r.unit + f" [… repeated {r.count}× …]" + text[r.end :]
    return text, reps
