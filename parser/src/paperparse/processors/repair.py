"""MinerU 결과를 검사하고, 문제가 있는 쪽만 다른 OCR 모드로 다시 돌려 블록을 갈아 끼운다(Document 위에서).

검사
- 표: 글자층에서 겹친 글자를 읽어 셀이 깨졌다(checks.table_is_garbled).
- 반복 환각: 같은 단위가 8번 이상 이어진다(checks.find_repetitions, 수식은 20번).
- 글자층 대조: 쪽의 글자층 낱말 회수율이 낮다(빠진 내용) 또는 정밀도가 낮다(지어낸 내용).

고침: 문제 쪽만 MinerU를 다른 모드로 다시 돌리고(ctx.fix), 위치(bbox IoU ≥ 0.5)가 맞는 블록으로 바꾼다.
글자층 대조가 나쁜 쪽은 OCR 모드 쪽 전체가 낫고 깨끗하면 쪽째 바꾼다. 바꾸지 못하면 경고를 남긴다.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import checks, mineru
from ..core.document import FURNITURE, Asset, Block, Document, Issue
from ..core.registry import register
from ..errors import PaperparseError
from ..util import join_continued, overlap, prose, words

TEXTLIKE = {"paragraph", "heading", "title", "equation", "code", "footnote"}
SKIP_TYPES = FURNITURE | {"caption", "references", "figure"}


@dataclass
class Unit:
    """검사 단위: 블록 하나, 여러 쪽 블록의 조각 하나, 또는 참고문헌 하나."""

    page: int | None
    type: str
    content: str
    bbox: list[float] | None
    block: Block | None = None
    span: int | None = None
    ref: int | None = None


def units(doc: Document) -> list[Unit]:
    out = []
    for b in doc.blocks:
        if b.type in SKIP_TYPES:
            continue
        if b.spans:
            out += [Unit(s.page, b.type, s.content, s.bbox, b, i) for i, s in enumerate(b.spans)]
        else:
            out.append(Unit(b.page, b.type, b.content, b.bbox, b))
    out += [Unit(r.page, "reference", r.text, r.bbox, ref=i) for i, r in enumerate(doc.references)]
    return out


def page_text(doc: Document, number: int) -> str:
    """쪽 하나만 그린 Markdown(쪽 표시 없음)과 그 쪽 참고문헌에서 수식·태그·그림을 뺀 글."""
    from ..exporters.markdown import render_block
    from .references import is_ref_heading

    parts, marker = [], False
    for b in doc.blocks:
        if b.type in FURNITURE or b.type == "references":
            continue
        if b.spans:
            pieces = [s.content for s in b.spans if s.page == number]
            if not pieces:
                continue
            text = pieces[0]
            for p in pieces[1:]:
                text = join_continued(text, p)
            parts.append(render_block(b, doc, text))
        elif b.page == number:
            parts.append(render_block(b, doc))
            marker = marker or is_ref_heading(b)
    refs = [r.text for r in doc.references if r.page == number]
    if refs:
        ptr = f"*References: {len(refs)} entries in references.md*"
        parts.append(ptr if marker else "## References\n\n" + ptr)
    md = "\n\n".join(p for p in parts if p).strip() + "\n"
    return prose(md + "\n" + "\n".join(refs))


def page_score(doc: Document, number: int, layer: str) -> tuple[float, float] | None:
    if len(layer.strip()) < 300:
        return None
    return overlap(words(layer), words(page_text(doc, number)))


def _page_numbers(doc: Document) -> list[int]:
    if doc.pages:
        return [p.number for p in doc.pages]
    return sorted({u.page for u in units(doc) if u.page is not None})


def find_issues(doc: Document, layers: list[str] | None) -> tuple[list[Issue], dict[int, tuple[float, float]]]:
    issues, scores = [], {}
    by_page: dict[int, list[Unit]] = {}
    for u in units(doc):
        by_page.setdefault(u.page, []).append(u)
    for p in _page_numbers(doc):
        for u in by_page.get(p, []):
            ident = dict(block=u.block.id if u.block else None, span=u.span, ref=u.ref)
            if u.type == "table" and u.block.extra.get("role") != "figure_content":
                bad = checks.garbled_cells(u.content)
                if len(bad) >= 2:
                    issues.append(Issue(p, "table", f"{len(bad)} cells, e.g. {bad[0][:30]!r}", **ident))
            elif u.content:
                reps = checks.find_repetitions(u.content, min_count=20 if u.type == "equation" else 8)
                if reps:
                    issues.append(Issue(p, "repeat", f"{reps[0].unit[:20]!r}×{reps[0].count}", **ident))
        page = doc.page(p)
        if layers and 0 < p <= len(layers) and not (page and page.kind == "cover"):
            s = page_score(doc, p, layers[p - 1])
            if s:
                scores[p] = s
                if s[0] < 0.6:
                    issues.append(Issue(p, "low_recall", f"recall {s[0]:.2f}"))
                elif s[1] < 0.6:
                    issues.append(Issue(p, "low_precision", f"precision {s[1]:.2f}"))
    return issues, scores


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _match(old: Unit, cands: list[Unit]) -> Unit | None:
    if old.type == "reference":
        group = {"reference"}
    else:
        group = {"table"} if old.type == "table" else TEXTLIKE
    best, score = None, 0.0
    for c in cands:
        if c.type in group and old.bbox and c.bbox:
            s = _iou(old.bbox, c.bbox)
            if s > score:
                best, score = c, s
    return best if score >= 0.5 else None


def _target(doc: Document, issue: Issue) -> Unit | None:
    for u in units(doc):
        if issue.ref is not None:
            if u.ref == issue.ref:
                return u
        elif u.block is not None and u.block.id == issue.block and u.span == issue.span:
            return u
    return None


def _set_content(doc: Document, u: Unit, text: str) -> None:
    if u.ref is not None:
        doc.references[u.ref].text = text
    elif u.span is not None:
        b = u.block
        b.spans[u.span].content = text
        joined = b.spans[0].content
        for s in b.spans[1:]:
            joined = join_continued(joined, s.content)
        b.content = joined
    else:
        u.block.content = text


def _replace(doc: Document, u: Unit, cand: Unit, source: str) -> None:
    if u.ref is not None or u.span is not None or cand.span is not None or cand.block is None:
        _set_content(doc, u, cand.content)
        return
    b, c = u.block, cand.block
    keep = {k: b.extra[k] for k in ("group", "role", "position") if k in b.extra}
    b.type, b.content, b.level, b.label, b.cells = c.type, c.content, c.level, c.label, c.cells
    b.extra = {k: v for k, v in c.extra.items() if k != "group"} | keep
    b.source = source


def _alt_pages(sc: dict, zip_path: Path) -> dict[int, Document]:
    """다시 돌린 결과를 쪽마다 따로 Document로. 그림 이름은 원래 결과와 겹치지 않게 images/fix_… 로 바꾼다."""
    from ..importers.mineru_pdf import from_structured

    out = {}
    for page in sc.get("pages", []):
        one = from_structured({"pages": [page], "extensions": sc.get("extensions", {}), "metadata": sc.get("metadata", {})},
                              zip_path=zip_path)
        renames = {}
        for a in one.assets:
            renames[a.name] = "images/fix_" + Path(a.name).name
            a.name = renames[a.name]
        for b in one.blocks:
            if b.type == "figure" and b.content in renames:
                b.content = renames[b.content]
        out[page["page_idx"] + 1] = one
    return out


def _replace_page(doc: Document, number: int, alt: Document) -> None:
    at = doc.remove_page(number)
    ids = {}
    for b in alt.blocks:
        old = b.id
        b.id = ""
        doc.add(b, at)
        ids[old] = b.id
        at += 1
        if "group" in b.extra:
            b.extra["group"] = f"fix{number}-{b.extra['group']}"
    for b in alt.blocks:
        if b.parent:
            b.parent = ids.get(b.parent)
    ri = next((i for i, r in enumerate(doc.references) if r.page is not None and r.page > number), len(doc.references))
    doc.references[ri:ri] = alt.references
    for a in alt.assets:
        if not doc.asset(a.name):
            doc.assets.append(a)
    page = doc.page(number)
    if page is not None:
        page.extra["replaced_by"] = alt.blocks[0].source if alt.blocks else "mineru"


@register("processor", "repair")
def repair(doc: Document, ctx) -> Document:
    layers = ctx.text_layer() if ctx is not None else None
    issues, scores = find_issues(doc, layers)
    doc.issues += issues
    doc.page_scores.update(scores)
    if not issues:
        return doc
    mode = doc.meta.tools.get("mineru", {}).get("parse_mode", "txt")
    alt = "ocr" if mode != "ocr" else "txt"
    rerun_kinds = {"table", "repeat"} | ({"low_recall", "low_precision"} if alt == "ocr" else set())
    flagged = sorted({i.page for i in issues if i.kind in rerun_kinds})
    alt_pages: dict[int, Document] = {}
    if ctx is not None and ctx.fix and flagged and ctx.pdf is not None:
        ctx.emit("process", f"  {ctx.slug}: {len(flagged)}쪽({', '.join(map(str, flagged))}) {alt} 모드로 재처리(MinerU 다시)",
                 processor="repair", pages=flagged)

        def tick(d: dict) -> None:  # 재처리도 MinerU라 오래 걸린다: 같은 진행 틱(쪽 수는 다시 읽는 쪽만)
            ctx.emit("mineru", level="debug", processor="repair", **{**d, "pages_total": len(flagged)})

        try:
            z = mineru.run([ctx.pdf], ctx.workdir / f"fix-{alt}", exe=ctx.mineru_exe, ocr_mode=alt,
                           pages=",".join(str(p) for p in flagged), log_name="mineru-fix.log", on_tick=tick)[ctx.pdf]
            alt_pages = _alt_pages(mineru.load(z), z)
        except PaperparseError as e:
            doc.warnings.append(f"재처리 실패: {e}")
    source = f"mineru:{alt}"
    for issue in issues:
        alt_doc = alt_pages.get(issue.page)
        label = f"p.{issue.page} {issue.kind} ({issue.detail})"
        if issue.kind in ("table", "repeat"):
            u = _target(doc, issue)
            if u is None:
                continue
            cand = _match(u, [c for c in units(alt_doc) if c.page == issue.page]) if alt_doc else None
            ok = cand is not None and (
                not checks.table_is_garbled(cand.content) if issue.kind == "table"
                else not checks.find_repetitions(cand.content))
            if ok:
                _replace(doc, u, cand, source)
                if cand.block is not None and cand.block.type == "figure":
                    for a in alt_doc.assets:
                        if not doc.asset(a.name):
                            doc.assets.append(a)
                doc.fixes.append(f"{label} → {alt} 모드 블록으로 교체")
            elif issue.kind == "repeat":
                _set_content(doc, u, checks.collapse_repetitions(u.content)[0])
                doc.warnings.append(f"{label} → 교체 실패, 반복 구간을 줄임")
            else:
                doc.warnings.append(f"{label} → 교체 실패, 표가 깨졌을 수 있음")
        elif alt != "ocr":
            # 스캔본(ocr 모드)의 글자층은 OCR 결과라 기준이 못 된다. txt 모드로 바꾸면 그 글자층을 그대로 베끼게 되므로
            # 글자층 대조 점수로 쪽을 바꾸지 않는다.
            doc.warnings.append(f"{label} → 스캔본이라 그대로 둠")
        else:
            before = doc.page_scores.get(issue.page, (0, 0))
            after = page_score(alt_doc, issue.page, layers[issue.page - 1]) if alt_doc else None
            better = after and (after[0] + after[1]) >= (before[0] + before[1]) + 0.1
            clean = alt_doc is not None and not find_issues(alt_doc, None)[0]
            if better and clean:
                _replace_page(doc, issue.page, alt_doc)
                doc.fixes.append(f"{label} → {alt} 모드 쪽으로 교체 (회수 {after[0]:.2f}, 정밀 {after[1]:.2f})")
            else:
                doc.warnings.append(f"{label} → 그대로 둠")
    return doc
