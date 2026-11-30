"""여러 모듈이 함께 쓰는 문자열 도구: 토큰 수, 낱말 겹침, HTML 군더더기 제거."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

_ENC = None

# $$..$$, \[..\], \(..\), 한 줄 안의 $..$
MATH_RE = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|(?<![\\$])\$(?!\$)([^\n$]+?)(?<![\\$])\$(?!\$)", re.S)
TAG_RE = re.compile(r"</?[a-zA-Z][^<>\n]*>")
IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_OPEN_TAG = re.compile(r"<([a-zA-Z][a-zA-Z0-9]*)(\s[^<>]*)?(/?)>")
_SPAN_ATTR = re.compile(r'\b(colspan|rowspan)\s*=\s*"?(\d+)"?')
# 내용은 두고 껍데기만 벗길 태그
_UNWRAP = {"span", "small", "font", "div", "tbody", "thead", "tfoot", "colgroup", "col", "center"}


def count_tokens(text: str) -> int:
    """tiktoken o200k_base 토큰 수(Claude 토크나이저의 대용)."""
    global _ENC
    if _ENC is None:
        import tiktoken

        _ENC = tiktoken.get_encoding("o200k_base")
    return len(_ENC.encode(text, disallowed_special=()))


def slim_html(text: str) -> str:
    """HTML 태그의 속성을 지운다(colspan/rowspan만 남김). span·small 같은 껍데기 태그는 벗긴다."""

    def open_tag(m: re.Match) -> str:
        name = m.group(1).lower()
        if name in _UNWRAP:
            return ""
        spans = [f'{k}="{v}"' for k, v in _SPAN_ATTR.findall(m.group(2) or "") if v != "1"]
        return "<" + name + ("" if not spans else " " + " ".join(spans)) + m.group(3) + ">"

    text = _OPEN_TAG.sub(open_tag, text)
    text = re.sub(r"</(" + "|".join(_UNWRAP) + r")\s*>", "", text, flags=re.I)
    return text


def prose(md: str) -> str:
    """수식, 태그, 이미지 링크를 뺀 글."""
    md = IMG_RE.sub(" ", md)
    md = MATH_RE.sub(" ", md)
    return TAG_RE.sub(" ", md)


def words(text: str) -> Counter:
    """라틴 낱말(3자 이상)과 한글 음절 2-gram. 한글은 띄어쓰기를 무시한다(글자층에 띄어쓰기가 없는 PDF가 있다)."""
    text = unicodedata.normalize("NFKC", text).lower()
    out = Counter(re.findall(r"[a-z]{3,}", text))
    for run in re.findall(r"[가-힣]+(?:\s+[가-힣]+)*", text):
        run = re.sub(r"\s+", "", run)
        out.update(run[i : i + 2] for i in range(len(run) - 1))
    return out


def overlap(ref: Counter, out: Counter) -> tuple[float, float]:
    """(회수율, 정밀도). ref가 비면 (1, 1)."""
    inter = sum((ref & out).values())
    rec = inter / sum(ref.values()) if ref else 1.0
    prec = inter / sum(out.values()) if out else 1.0
    return rec, prec


def join_continued(prev: str, nxt: str) -> str:
    """다음 쪽(단)으로 이어진 문단을 잇는다. 줄 끝 하이픈 뒤에 소문자가 오면 하이픈을 지운다."""
    if re.search(r"[A-Za-z]-$", prev) and re.match(r"[a-z]", nxt):
        return prev[:-1] + nxt
    return prev + " " + nxt


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[^\w.\-가-힣]+", "-", text).strip("-.")
    return text[:80] or "paper"


def plain_title(text: str) -> str:
    """문서 제목을 꾸밈 없는 글로: [글](주소) → 글, HTML 태그와 **굵게**·__굵게__ 표시를 걷는다."""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text or "")
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"(\*\*|__)(.+?)\1", r"\2", s)
    return re.sub(r"\s+", " ", s).strip()
