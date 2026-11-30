r"""블록 글(Markdown 인라인 + LaTeX 수식 + MinerU의 HTML 인라인)을 작은 노드 나무로 푼다. LaTeX·Typst·HTML·docx 출력기가 함께 쓴다.

노드 종류(kind): text, math(display), strong, em, sup, sub, u, code, link(url), image(url), br, fnref(text=번호).
- 수식: $…$, $$…$$(display). \$는 글자.
- HTML: <sup> <sub> <strong>/<b> <em>/<i> <u> <br> <code> <a href>. 모르는 태그는 껍데기만 벗긴다. &amp; 같은 개체는 푼다.
- Markdown: **굵게**, *기울임*, _기울임_(낱말 경계), `코드`, [글](주소), ![](주소), <http://…>, [^n](각주 참조),
  pandoc의 ^위첨자^·~아래첨자~, [글]{.class}, 백슬래시 이스케이프.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)((?:\s[^<>]*)?)(/?)>")
_HREF = re.compile(r"""\bhref\s*=\s*["']?([^"'\s>]+)""", re.I)
_AUTOLINK = re.compile(r"<((?:https?|ftp)://[^<>\s]+)>")
_PUNCT = set(r"""!"#$%&'()*+,-./:;<=>?@[\]^_{|}~""") | {chr(96)}
_INLINE_TAGS = {"sup": "sup", "sub": "sub", "strong": "strong", "b": "strong", "em": "em", "i": "em", "u": "u",
                "code": "code", "a": "link"}
_FNREF = re.compile(r"\[\^([^\]\s]{1,20})\]")
_SPANATTR = re.compile(r"\{[.#][^{}]*\}")


@dataclass
class N:
    kind: str
    text: str = ""
    children: list["N"] = field(default_factory=list)
    url: str | None = None
    display: bool = False

    def __repr__(self) -> str:  # 시험에서 읽기 쉽게
        if self.kind == "text":
            return f"T({self.text!r})"
        if self.kind == "math":
            return f"M({self.text!r}{', display' if self.display else ''})"
        if self.kind in ("code", "fnref"):
            return f"{self.kind}({self.text!r})"
        inner = ", ".join(map(repr, self.children))
        return f"{self.kind}({inner}{', ' + repr(self.url) if self.url else ''})"


def clean(text: str) -> str:
    r"""제어 문자(글꼴이 깨진 PDF의 \x0f 같은 것)를 U+FFFD로, 탭을 빈칸으로."""
    return _CTRL.sub("�", text.replace("\r\n", "\n").replace("\t", " "))


def _unescape(s: str) -> str:
    return html.unescape(s) if "&" in s else s


class _P:
    def __init__(self, s: str):
        self.s = s

    def close_dollar(self, i: int, double: bool, end: int) -> int:
        """수식을 닫는 $(또는 $$) 위치, 없으면 -1. i는 여는 표시 다음."""
        s, j = self.s, i
        while j < end:
            c = s[j]
            if c == "\\":
                j += 2
                continue
            if c == "$":
                if double and s.startswith("$", j):
                    return j
                if not double and not s[j - 1:j].isspace():
                    return j
            j += 1
        return -1

    def match(self, i: int, end: int, open_: str = "[", close: str = "]") -> int:
        """s[i] == open_일 때 짝이 맞는 close의 위치, 없으면 -1. 이스케이프와 수식은 건너뛴다."""
        s, depth, j = self.s, 0, i
        while j < end:
            c = s[j]
            if c == "\\":
                j += 2
                continue
            if c == "$" and open_ == "[":
                k = self.close_dollar(j + 1, False, end)
                if k > 0:
                    j = k + 1
                    continue
            if c == open_:
                depth += 1
            elif c == close:
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return -1

    def parse(self, i: int, end: int, stop: str | None = None) -> tuple[list[N], int, bool]:
        """i부터 stop(닫는 표시)까지 읽는다. (노드들, 다음 위치, 닫혔는지)."""
        s = self.s
        out: list[N] = []
        buf: list[str] = []

        def flush():
            if buf:
                t = _unescape("".join(buf))
                if out and out[-1].kind == "text":
                    out[-1].text += t
                else:
                    out.append(N("text", t))
                buf.clear()

        def push(n: N):
            flush()
            out.append(n)

        while i < end:
            c = s[i]
            if stop is not None and s.startswith(stop, i):
                prev = s[i - 1] if i > 0 else " "
                nxt = s[i + len(stop)] if i + len(stop) < end else " "
                ok = not prev.isspace()
                if stop == "*" and s.startswith("**", i):
                    ok = False  # 굵게 여는 표시로 먼저 본다
                if stop in ("_", "__") and nxt.isalnum():
                    ok = False
                if ok:
                    flush()
                    return out, i + len(stop), True
            if c == "\\" and i + 1 < end and s[i + 1] in _PUNCT:
                buf.append(s[i + 1])
                i += 2
                continue
            if c == "\\" and i + 1 < end and s[i + 1] == "\n":
                push(N("br"))
                i += 2
                continue
            if c == "$":
                double = s.startswith("$$", i)
                start = i + (2 if double else 1)
                j = self.close_dollar(start, double, end)
                if j > 0 and s[start:j].strip():
                    push(N("math", s[start:j].strip(), display=double))
                    i = j + (2 if double else 1)
                    continue
                buf.append(c)
                i += 1
                continue
            if c == "<":
                m = _AUTOLINK.match(s, i)
                if m:
                    push(N("link", children=[N("text", m.group(1))], url=m.group(1)))
                    i = m.end()
                    continue
                m = _TAG.match(s, i)
                if m:
                    closing, name, attrs, selfclose = m.group(1), m.group(2).lower(), m.group(3), m.group(4)
                    i = m.end()
                    if name == "br":
                        push(N("br"))
                        continue
                    if closing or selfclose:
                        continue  # 짝 없는 닫는 태그·빈 태그는 버린다
                    kind = _INLINE_TAGS.get(name)
                    if kind is None:
                        continue  # 모르는 태그는 껍데기만 벗긴다
                    close = f"</{name}>"
                    k = s.lower().find(close, i, end)
                    if k < 0:
                        continue
                    if kind == "code":
                        push(N("code", _unescape(re.sub(r"<[^>]+>", "", s[i:k]))))
                    else:
                        kids, _, _ = self.parse(i, k)
                        href = _HREF.search(attrs or "")
                        if kind != "link":
                            push(N(kind, children=kids))
                        elif href:
                            push(N("link", children=kids, url=_unescape(href.group(1))))
                        else:
                            flush()
                            out.extend(kids)
                    i = k + len(close)
                    continue
                buf.append(c)
                i += 1
                continue
            if c == chr(96):
                k = s.find(c, i + 1, end)
                if k > i + 1:
                    push(N("code", s[i + 1:k]))
                    i = k + 1
                    continue
                buf.append(c)
                i += 1
                continue
            if c == "!" and s.startswith("![", i):
                k = self.match(i + 1, end)
                if k > 0 and s.startswith("(", k + 1):
                    e = self.match(k + 1, end, "(", ")")
                    if e > 0:
                        url = (s[k + 2:e].strip().split(" ") or [""])[0]
                        alt, _, _ = self.parse(i + 2, k)
                        push(N("image", children=alt, url=url))
                        i = e + 1
                        continue
            if c == "[":
                m = _FNREF.match(s, i, end)
                if m:
                    push(N("fnref", m.group(1)))
                    i = m.end()
                    continue
                k = self.match(i, end)
                if k > 0:
                    if s.startswith("(", k + 1):
                        e = self.match(k + 1, end, "(", ")")
                        url = s[k + 2:e].strip() if e > 0 else ""
                        if url and " " not in url:
                            kids, _, _ = self.parse(i + 1, k)
                            push(N("link", children=kids, url=_unescape(url)))
                            i = e + 1
                            continue
                    m = _SPANATTR.match(s, k + 1, end)
                    if m:
                        kids, _, _ = self.parse(i + 1, k)
                        flush()
                        out.extend(kids)
                        i = m.end()
                        continue
            if c in "*_":
                mark = c * 2 if s.startswith(c * 2, i) else c
                after = s[i + len(mark)] if i + len(mark) < end else " "
                before = s[i - 1] if i > 0 else " "
                opener = not after.isspace() and not (c == "_" and before.isalnum()) and after != c
                if opener:
                    kids, j, closed = self.parse(i + len(mark), end, mark)
                    if closed and kids:
                        push(N("strong" if len(mark) == 2 else "em", children=kids))
                        i = j
                        continue
                buf.append(mark)
                i += len(mark)
                continue
            if c in "^~" and stop != c:
                m = re.compile(r"\%s([^\s%s]{1,30})\%s" % (c, c, c)).match(s, i, end)
                if m:
                    kids, _, _ = self.parse(i + 1, m.end() - 1)
                    push(N("sup" if c == "^" else "sub", children=kids))
                    i = m.end()
                    continue
            buf.append(c)
            i += 1
        flush()
        return out, i, False


def parse(text: str) -> list[N]:
    """블록 글 → 노드 목록."""
    if not text:
        return []
    s = clean(text)
    nodes, _, _ = _P(s).parse(0, len(s))
    return nodes


def plain(nodes: list[N], *, math: str = "$") -> str:
    """노드 → 꾸밈 없는 글. 수식은 math 표시로 감싼다($…$). math=""이면 TeX만."""
    out = []
    for n in nodes:
        if n.kind == "text":
            out.append(n.text)
        elif n.kind == "math":
            d = math * (2 if n.display else 1)
            out.append(f"{d}{n.text}{d}")
        elif n.kind == "code":
            out.append(n.text)
        elif n.kind == "fnref":
            out.append(f"[{n.text}]")
        elif n.kind == "br":
            out.append(" ")
        else:
            out.append(plain(n.children, math=math))
    return "".join(out)


def walk(nodes: list[N]):
    """노드와 그 아래 노드를 모두 차례로."""
    for n in nodes:
        yield n
        yield from walk(n.children)
