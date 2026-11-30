"""Pick parts of paper.md for 'parse-cli read': page ranges (<!-- p.N --> anchors), a section, an outline, and
token-bounded slices with an explicit continuation marker."""
from __future__ import annotations

import re

from .contract import CliError

ANCHOR = re.compile(r"^<!-- p\.(\d+)(?: printed=(\S+))? -->\s*$")  # p.N = PDF page index; printed = page label
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^(~~~|\x60\x60\x60)")


def split_front(text: str) -> tuple[str, str]:
    """('---\n…\n---\n', body). Front matter is kept whole: it is short and says title, source, pages, warnings."""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[: end + 5], text[end + 5:].lstrip("\n")
    return "", text


def _scan(lines: list[str]):
    """Yield (index, page, heading(level, title) | None) for each line; headings inside code fences are ignored.
    Lines before the first page marker count as the first marker's page."""
    page = None
    fenced = False
    first = next((int(m.group(1)) for ln in lines if (m := ANCHOR.match(ln))), None)
    for i, ln in enumerate(lines):
        if FENCE.match(ln):
            fenced = not fenced
        m = ANCHOR.match(ln)
        if m:
            page = int(m.group(1))
        h = None
        if not fenced:
            hm = HEADING.match(ln)
            if hm:
                h = (len(hm.group(1)), hm.group(2))
        yield i, page if page is not None else first, h


def printed_labels(lines: list[str]) -> dict[int, str]:
    """PDF page -> printed page label, from <!-- p.N printed=M --> anchors."""
    return {int(m.group(1)): m.group(2) for ln in lines if (m := ANCHOR.match(ln)) and m.group(2)}


def pages_of(lines: list[str]) -> list[int]:
    return sorted({int(m.group(1)) for ln in lines if (m := ANCHOR.match(ln))})


def tokens(text: str) -> int:
    from ..util import count_tokens

    return count_tokens(text)


def outline(body: str, *, with_tokens: bool = True) -> list[dict]:
    """Headings: {line (1-based), level, title, page, tokens (section up to the next heading of the same or higher level)}."""
    lines = body.split("\n")
    labels = printed_labels(lines)
    heads = [(i, p, h) for i, p, h in _scan(lines) if h]
    out = []
    for n, (i, p, (level, title)) in enumerate(heads):
        end = next((j for j, _, (lv, _) in heads[n + 1:] if lv <= level), len(lines))
        item = {"line": i + 1, "level": level, "title": title, "page": p}
        if p is not None and labels.get(p):
            item["printed"] = labels[p]
        if with_tokens:
            item["tokens"] = tokens("\n".join(lines[i:end]))
        out.append(item)
    return out


def parse_pages(spec: str) -> tuple[int, int | None]:
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d*)\s*)?", spec or "")
    if not m:
        raise CliError("usage_error", f"--pages must look like 3, 3-5 or 3- (got {spec!r})",
                       hint="Examples: --pages 2   --pages 2-4   --pages 5-")
    a = int(m.group(1))
    if "-" not in spec:
        return a, a
    b = int(m.group(2)) if m.group(2) else None
    if b is not None and b < a:
        raise CliError("usage_error", f"--pages range is reversed: {spec}", hint=f"Use --pages {b}-{a}")
    return a, b


def select_pages(body: str, spec: str) -> str:
    lines = body.split("\n")
    pages = pages_of(lines)
    if not pages:
        raise CliError("no_page_anchors", "This document has no <!-- p.N --> page markers")
    a, b = parse_pages(spec)
    hi = b if b is not None else pages[-1]
    keep = [lines[i] for i, p, _ in _scan(lines) if p is not None and a <= p <= hi]
    if not any(ANCHOR.match(ln) for ln in keep):
        raise CliError("pages_out_of_range", f"No pages {spec} (document pages {pages[0]}-{pages[-1]})",
                       hint=f"Use --pages within {pages[0]}-{pages[-1]}.", pages=[pages[0], pages[-1]])
    return "\n".join(keep).strip("\n") + "\n"


def _norm(s: str) -> str:
    s = re.sub(r"[*_\x60$\\]", "", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _bare(s: str) -> str:
    """Heading text without its numbering ('3.2 Method' / 'III. METHOD' -> 'method')."""
    return re.sub(r"^(?:[ivxlc]+|\d+(?:\.\d+)*|[a-z])[.):]?\s+", "", _norm(s))


def select_section(body: str, name: str) -> tuple[str, dict]:
    """The best-matching heading and its content up to the next heading of the same or higher level.
    Match order: exact, exact without numbering, prefix, substring (case-insensitive)."""
    lines = body.split("\n")
    heads = outline(body, with_tokens=False)
    want = _norm(name)
    if not want:
        raise CliError("usage_error", "--section needs a heading name", hint="Run 'parse-cli read <doc> --toc'.")
    tests = (lambda h: _norm(h) == want, lambda h: _bare(h) == _bare(name),
             lambda h: _norm(h).startswith(want) or _bare(h).startswith(want), lambda h: want in _norm(h))
    hit = next((h for t in tests for h in heads if t(h["title"])), None)
    if hit is None:
        titles = [h["title"] for h in heads][:40]
        raise CliError("section_not_found", f"No heading matches {name!r}",
                       hint="Pass one of these headings to --section (or run --toc): " + "; ".join(titles),
                       headings=titles)
    start = hit["line"] - 1
    end = next((h["line"] - 1 for h in heads if h["line"] > hit["line"] and h["level"] <= hit["level"]), len(lines))
    part = lines[start:end]
    while part and (not part[-1].strip() or ANCHOR.match(part[-1])):  # a trailing marker belongs to the next part
        part.pop()
    if hit["page"] is not None:  # say which page the section starts on
        lab = hit.get("printed") or printed_labels(lines).get(hit["page"])
        part = [f"<!-- p.{hit['page']}" + (f" printed={lab}" if lab else "") + " -->", ""] + part
    return "\n".join(part).strip("\n") + "\n", hit


def slice_tokens(body: str, *, max_tokens: int | None, from_line: int = 1) -> dict:
    """Lines from from_line (1-based) until max_tokens. Cuts only at line ends; at least one line is shown.
    {text, first_line, last_line, total_lines, tokens, truncated}"""
    lines = body.rstrip("\n").split("\n")
    total = len(lines)
    if from_line < 1:
        raise CliError("usage_error", "--from-line starts at 1", hint="Use --from-line 1 or more.")
    if from_line > total:
        raise CliError("usage_error", f"--from-line {from_line} is past the end ({total} lines)",
                       hint=f"Use --from-line between 1 and {total}.", lines=total)
    shown, used = [], 0
    for ln in lines[from_line - 1:]:
        t = tokens(ln) + 1
        if max_tokens is not None and shown and used + t > max_tokens:
            break
        shown.append(ln)
        used += t
    last = from_line - 1 + len(shown)
    return {"text": "\n".join(shown) + "\n", "first_line": from_line, "last_line": last, "total_lines": total,
            "tokens": used, "truncated": last < total}
