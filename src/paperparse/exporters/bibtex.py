"""Document → references.bib (+ references.json): 참고문헌 글을 간단한 규칙으로 풀어 BibTeX 항목으로.

- 꼬리표([12], 12., [BCV13], 'Bernstein et al. [1987]')를 떼고 DOI·arXiv ID·URL·연도를 찾는다.
- IEEE 꼴(저자, “제목,” 실린 곳, 연도)과 ML 꼴(저자. 제목. In 실린 곳, 연도.)을 나눠 저자·제목·실린 곳을 얻는다.
- 원문 글은 note에 두고, 어느 정도 믿을 만한지 confidence(high|medium|low)를 단다.
- 보강 고리: ENRICHERS(또는 export(enrich=…))에 fn(entry, reference) -> entry를 넣으면 각 항목에 차례로 부른다
  (예: 나중의 Crossref 조회). 기본은 비어 있어 네트워크를 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Callable

from ..core.document import Document, Reference
from ..core.registry import register
from . import _inline

ENRICHERS: list[Callable[[dict, Reference], dict]] = []

_LEAD = re.compile(r"^\s*(?:\[([^\]]{1,16})\]|(\d{1,4})[.)]|(\d{1,4})(?=\s+[A-Z])|\$\^\{?\s*(\w{1,4})\s*\}?\$)\s*")
_AIP = re.compile(r"^(?P<a>[^,]+(?:,\s*[^,]+?)*?),\s*(?P<j>[A-Z][A-Za-z.\s&]+?)\s+(?P<v>\d+[A-Z]?),\s*(?P<p>[\dA-Z\-–]+)\s*\((?P<y>(?:19|20)\d{2})\)")
_HARVARD = re.compile(r"^(?P<a>(?:[A-Z][\w'\-]+\s+[A-Z][A-Z\-. ]*,?\s*(?:and\s+)?)+?)\s*(?P<y>(?:19|20)\d{2}[a-z]?)\s+(?P<rest>.+)$")
_AUTHOR_YEAR = re.compile(r"^(.{2,80}?)\s*\[((?:19|20)\d{2}[a-z]?)\]\s+")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s,;\"<>\]\)]+[^\s,;\"<>\]\).])", re.I)
_ARXIV = re.compile(r"(?:arXiv:\s*|arxiv\.org/(?:abs|pdf)/)([a-z\-]+/\d{7}|\d{4}\.\d{4,5})(v\d+)?", re.I)
_URL = re.compile(r"https?://[^\s<>\)\]]+[^\s<>\)\].,]")
_YEAR = re.compile(r"(?<![\d./-])((?:19|20)\d{2})[a-z]?(?![\d/])")
_QUOTED = re.compile(r"[“\"](.+?)[,.]?[”\"]")
_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_PROC = re.compile(r"\b(Proc\.|[Pp]roceedings|Conf\.|[Cc]onference|Symp\.|[Ss]ymposium|[Ww]orkshop|Meeting|IEDM|NeurIPS|NIPS|ICML|ICLR|CVPR|ECCV|ICCV|BMVC|AAAI|IJCAI|ACL|EMNLP)(?![a-z])")
_JOURNAL = re.compile(r"\b(Trans\.|Transactions|J\.|Journal|Lett\.|Letters|Rev\.|Review|vol\.|Vol\.|\d+\s*\(\d+\)\s*:)")
_BOOK = re.compile(r"\b(Press|Springer|Wiley|Elsevier|Publishers?|Addison-Wesley|McGraw-Hill|Prentice|Book)\b")


def _plain(text: str) -> str:
    return " ".join(_inline.plain(_inline.parse(text)).split())


def _split_authors(s: str) -> list[str]:
    others = bool(re.search(r"\bet al\b", s))
    s = re.sub(r"\bet al\.?", "", s).strip(" ,.;")
    parts = re.split(r",\s*(?:and\s+)?|\s+and\s+|\s*&\s*|;\s*", s)
    out = [p.strip(" .,") for p in parts if p.strip(" .,")]
    out = [a for a in out if len(a) > 1 and not re.fullmatch(r"[A-Z]\.?", a)][:50]
    return out + ["others"] if others and out else out


def _ml_split(rest: str) -> tuple[str | None, str | None, str | None]:
    """'저자. 제목. 나머지' → (저자, 제목, 나머지). 이니셜(A. B.)에서는 끊지 않는다."""
    cuts = [m.end() for m in re.finditer(r"(?<=[a-z\u00c0-\u024f\uac00-\ud7af)\]])\.\s+(?=\S)", rest)]
    cuts = [c for c in cuts if not re.search(r"\b(?:e\.g|i\.e|vs|Jr|Sr)\.\s+$", rest[:c])]
    if len(cuts) < 1:
        return None, None, None
    authors = rest[:cuts[0]].strip().rstrip(".")
    if len(cuts) >= 2:
        title, venue = rest[cuts[0]:cuts[1]].strip().rstrip("."), rest[cuts[1]:].strip()
    else:
        title, venue = rest[cuts[0]:].strip().rstrip("."), ""
    return authors, title, venue


def parse(r: Reference) -> dict:
    """참고문헌 하나 → 필드 사전(type, key 없이). 원문은 raw."""
    raw = _plain(r.text)
    text = re.sub(r"\s+([.,;:])", r"\1", raw)  # LaTeXML 글의 ' .' ' ,'
    label = r.label
    m = _LEAD.match(text)
    if m:
        label = label or m.group(1) or m.group(2) or m.group(3) or m.group(4)
        text = text[m.end():]
    ay = _AUTHOR_YEAR.match(text)
    if ay:
        text = text[ay.end():]
    f: dict = {"raw": raw, "label": label}
    if (m := _DOI.search(text)):
        f["doi"] = m.group(1).rstrip(".")
    if (m := _ARXIV.search(text)):
        f["eprint"] = m.group(1) + (m.group(2) or "")
        f["archiveprefix"] = "arXiv"
    if (m := _URL.search(text)):
        if "doi.org" not in m.group(0) or "doi" not in f:
            f["url"] = m.group(0)
    clean = _URL.sub(" ", text)
    clean = _DOI.sub(" ", clean)
    years = [y for y in _YEAR.findall(clean)]
    if years:
        f["year"] = years[-1]
    q = _QUOTED.search(clean)
    if q:  # IEEE 꼴
        authors = clean[:q.start()].strip(" ,")
        f["title"] = q.group(1).strip(" ,.")
        venue = clean[q.end():].strip(" ,.")
        venue = re.sub(r"^in\s+", "", venue, flags=re.I)
        venue = re.split(r",\s*(?:vol\.|no\.|pp\.|" + _MONTHS + r"|(?:19|20)\d{2}|doi)", venue, maxsplit=1)[0].strip(" ,.")
        f["authors"] = _split_authors(authors)
        if venue:
            f["venue"] = venue
        vol = re.search(r"\bvol\.\s*(\w+)", clean)
        num = re.search(r"\bno\.\s*(\w+)", clean)
        pages = re.search(r"\bpp?\.\s*([\w.]+(?:\s*[–-]\s*[\w.]+)?)", clean)
        if vol:
            f["volume"] = vol.group(1)
        if num:
            f["number"] = num.group(1)
        if pages:
            f["pages"] = pages.group(1).replace("–", "--").replace(" ", "").rstrip(".")
    elif (aip := _AIP.match(clean)) and len(aip.group("j")) < 40:  # 물리 학술지 꼴(제목 없음)
        f["authors"] = _split_authors(aip.group("a"))
        f["venue"], f["volume"], f["pages"] = aip.group("j").strip(), aip.group("v"), aip.group("p").replace("–", "--")
        f["year"] = aip.group("y")
    elif (hv := _HARVARD.match(clean)):  # IOP 꼴: 저자 연도 제목 학술지(제목과 학술지는 나누지 않음)
        f["authors"] = _split_authors(hv.group("a"))
        f["year"] = hv.group("y")[:4]
    else:
        authors, title, venue = _ml_split(clean)
        if ay and not authors:
            authors = ay.group(1)
        if authors and title and len(title) > 8:
            f["authors"] = _split_authors(ay.group(1) if ay and len(_split_authors(authors)) == 0 else authors)
            f["title"] = title
            if venue:
                v = re.sub(r"^In\s+", "", venue).strip()
                v = re.split(r",\s*(?:pages|pp\.|vol\.|(?:19|20)\d{2})|\s+\d+\s*\(\d+\)\s*:", v, maxsplit=1)[0].strip(" ,.")
                if v and not re.fullmatch(r"(?:19|20)\d{2}", v):
                    f["venue"] = v
            vn = re.search(r"\b(\d+)\s*\((\d+)\)\s*:", clean)
            if vn:
                f["volume"], f["number"] = vn.group(1), vn.group(2)
            pages = re.search(r"\bpages\s+([\d]+\s*[–-]+\s*[\d]+)|:\s*(\d+\s*[–-]+\s*\d+)", clean)
            if pages:
                f["pages"] = (pages.group(1) or pages.group(2)).replace("–", "--").replace(" ", "")
        elif authors:
            f["authors"] = _split_authors(authors)
    venue = f.get("venue", "") + " " + clean
    if f.get("eprint") and not f.get("venue") or "arXiv preprint" in clean:
        f["type"] = "misc"
    elif re.search(r"(?:^|[.,]\s)In\s", clean) or _PROC.search(venue):
        f["type"] = "inproceedings"
    elif _JOURNAL.search(venue):
        f["type"] = "article"
    elif _BOOK.search(clean):
        f["type"] = "book"
    else:
        f["type"] = "misc"
    got = sum(bool(f.get(k)) for k in ("authors", "title", "year"))
    f["confidence"] = "high" if got == 3 and (q or f.get("venue")) else "medium" if got >= 2 else "low"
    return f


def _key(f: dict, used: set[str], n: int) -> str:
    first = (f.get("authors") or [""])[0]
    toks = first.split()
    last = toks[-1] if toks else ""
    if len(toks) > 1 and re.fullmatch(r"[A-Z][A-Z.\-]{0,5}", last):  # 'Bang J-Y' 꼴(성 이니셜)
        last = toks[0]
    last = unicodedata.normalize("NFKD", last).encode("ascii", "ignore").decode().lower()
    last = re.sub(r"[^a-z]", "", last)
    word = ""
    for w in re.findall(r"[A-Za-z]+", f.get("title", "")):
        if w.lower() not in {"a", "an", "the", "on", "of", "for", "and", "in", "to", "with"}:
            word = w.lower()
            break
    base = (last + f.get("year", "") + word) or f"ref{n}"
    key, i = base, 0
    while key in used:
        i += 1
        key = base + "abcdefghijklmnopqrstuvwxyz"[(i - 1) % 26] * (1 + (i - 1) // 26)
    used.add(key)
    return key


def _bib(s: str) -> str:
    """BibTeX 값: 중괄호 짝을 맞추고 특수 문자를 이스케이프(수식 $…$는 그대로)."""
    s = s.replace("\\", "\\textbackslash{}") if "$" not in s else s
    s = re.sub(r"(?<!\\)([&%#])", r"\\\1", s)
    depth = 0
    out = []
    for c in s:
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0:
                continue
            depth -= 1
        out.append(c)
    return "".join(out) + "}" * depth


def from_extra(f: dict, r: Reference) -> dict:
    """처리기(crossref)가 Reference.extra에 남긴 doi·arxiv_id를 항목에 넣고 어디서 왔는지(doi_source) 적는다."""
    ex = r.extra or {}
    via = (ex.get("resolved") or {}).get("via")
    if f.get("doi"):
        f["doi_source"] = "text"
    elif ex.get("doi"):
        f["doi"], f["doi_source"] = ex["doi"], via or "extra"
        if (ex.get("resolved") or {}).get("score") is not None:
            f["crossref_score"] = ex["resolved"]["score"]
    if ex.get("arxiv_id") and not f.get("eprint"):
        f["eprint"], f["archiveprefix"] = ex["arxiv_id"], "arXiv"
    return f


def entries(doc: Document, enrich: Callable[[dict, Reference], dict] | None = None) -> list[dict]:
    used: set[str] = set()
    out = []
    for n, r in enumerate(doc.references, 1):
        f = from_extra(parse(r), r)
        for fn in list(ENRICHERS) + ([enrich] if enrich else []):
            f = fn(f, r) or f
        f["key"] = _key(f, used, n)
        out.append(f)
    return out


FIELD_ORDER = ["author", "title", "booktitle", "journal", "howpublished", "year", "volume", "number", "pages", "doi",
               "doi_source", "eprint", "archiveprefix", "url", "note", "confidence"]


def to_bibtex(e: dict) -> str:
    t = e.get("type", "misc")
    fields = {}
    if e.get("authors"):
        fields["author"] = " and ".join(e["authors"])
    if e.get("title"):
        fields["title"] = e["title"]
    if e.get("venue"):
        fields[{"inproceedings": "booktitle", "article": "journal"}.get(t, "howpublished")] = e["venue"]
    for k in ("year", "volume", "number", "pages", "doi", "eprint", "archiveprefix", "url"):
        if e.get(k):
            fields[k] = e[k]
    if e.get("doi") and e.get("doi_source") not in (None, "text"):
        fields["doi_source"] = e["doi_source"]
    fields["note"] = e["raw"]
    fields["confidence"] = e["confidence"]
    lines = [f"@{t}{{{e['key']},"]
    for k in FIELD_ORDER:
        if k in fields:
            lines.append(f"  {k} = {{{_bib(str(fields[k]))}}},")
    lines.append("}")
    return "\n".join(lines)


@register("exporter", "bibtex", label="BibTeX", extensions=[".bib", ".json"],
          description="참고문헌 → references.bib와 references.json(저자·제목·연도·실린 곳·DOI·arXiv, 원문 note, confidence)",
          when="Use to import the paper's reference list into a reference manager or LaTeX; check confidence before trusting fields.",
          tools=[], optional_tools=[], outputs=["bibtex", "bibtex_json"],
          options={"enrich": {"type": "callable|null", "default": None,
                              "description": "항목 보강 함수 fn(entry, reference) -> entry(라이브러리 전용, 예: Crossref)"}})
def export(doc: Document, outdir: Path, ctx=None, *, enrich: Callable | None = None) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    es = entries(doc, enrich)
    bib = outdir / "references.bib"
    bib.write_text("\n\n".join(to_bibtex(e) for e in es) + ("\n" if es else ""), encoding="utf-8")
    js = outdir / "references.json"
    js.write_text(json.dumps(es, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"bibtex": str(bib), "bibtex_json": str(js)}
