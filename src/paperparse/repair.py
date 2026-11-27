"""MinerU 결과를 검사하고, 문제가 있는 쪽만 다른 OCR 모드로 다시 돌려 블록을 갈아 끼운다.

검사
- 표: 글자층에서 겹친 글자를 읽어 셀이 깨졌다(checks.table_is_garbled).
- 반복 환각: 같은 단위가 8번 이상 이어진다(checks.find_repetitions).
- 글자층 대조: 쪽의 글자층 낱말 회수율이 낮다(빠진 내용) 또는 정밀도가 낮다(지어낸 내용).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path

from . import checks, mineru
from .render import is_cover, render
from .util import overlap, prose, words

TEXTLIKE = {"text", "paragraph_title", "doc_title", "equation", "code", "ref_text", "page_footnote"}


@dataclass
class Issue:
    page: int  # page_idx (0부터)
    kind: str  # table | repeat | low_recall | low_precision
    block: int | None = None
    detail: str = ""


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    page_scores: dict[int, tuple[float, float]] = field(default_factory=dict)


def _page_text(page: dict) -> str:
    r = render({"pages": [page]}, page_anchors=False)
    return prose(r.markdown + "\n" + "\n".join(r.references))


def text_layer(pdf: Path) -> list[str]:
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return [p.get_text() for p in doc]


def page_score(page: dict, layer: str) -> tuple[float, float] | None:
    if len(layer.strip()) < 300:
        return None
    return overlap(words(layer), words(_page_text(page)))


def find_issues(sc: dict, layers: list[str] | None) -> Report:
    rep = Report()
    for page in sc.get("pages", []):
        pi = page["page_idx"]
        for bi, b in enumerate(page.get("blocks", [])):
            c = b.get("content") or ""
            if b.get("type") == "table":
                bad = checks.garbled_cells(c)
                if len(bad) >= 2:
                    rep.issues.append(Issue(pi, "table", bi, f"{len(bad)} cells, e.g. {bad[0][:30]!r}"))
            elif c:
                min_count = 20 if b.get("type") == "equation" else 8
                reps = checks.find_repetitions(c, min_count=min_count)
                if reps:
                    rep.issues.append(Issue(pi, "repeat", bi, f"{reps[0].unit[:20]!r}×{reps[0].count}"))
        if layers and pi < len(layers) and not (pi == 0 and is_cover(page)):
            s = page_score(page, layers[pi])
            if s:
                rep.page_scores[pi] = s
                if s[0] < 0.6:
                    rep.issues.append(Issue(pi, "low_recall", None, f"recall {s[0]:.2f}"))
                elif s[1] < 0.6:
                    rep.issues.append(Issue(pi, "low_precision", None, f"precision {s[1]:.2f}"))
    return rep


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _match(old: dict, cands: list[dict]) -> dict | None:
    group = {"table"} if old["type"] == "table" else TEXTLIKE
    best, score = None, 0.0
    for c in cands:
        if c.get("type") in group and old.get("bbox") and c.get("bbox"):
            s = _iou(old["bbox"], c["bbox"])
            if s > score:
                best, score = c, s
    return best if score >= 0.5 else None


def _tag_images(block: dict, zip_path: Path) -> dict:
    """다시 돌린 결과의 이미지 이름이 원래 결과와 겹치지 않게 바꾸고 출처 zip을 적는다."""
    block = copy.deepcopy(block)
    if block.get("image_source"):
        block["_zip"] = str(zip_path)
        block["_zip_name"] = block["image_source"]
        block["image_source"] = "images/fix_" + Path(block["image_source"]).name
    return block


def check_and_fix(pdf: Path, sc: dict, workdir: Path, *, exe: Path | None = None, fix: bool = True) -> tuple[dict, Report]:
    layers = text_layer(pdf)
    rep = find_issues(sc, layers)
    if not rep.issues:
        return sc, rep
    sc = copy.deepcopy(sc)
    pages = {p["page_idx"]: p for p in sc["pages"]}
    mode = (sc.get("extensions", {}).get("mineru", {}) or {}).get("parse_mode", "txt")
    alt = "ocr" if mode != "ocr" else "txt"
    rerun_kinds = {"table", "repeat"} | ({"low_recall", "low_precision"} if alt == "ocr" else set())
    flagged = sorted({i.page for i in rep.issues if i.kind in rerun_kinds})
    alt_pages = {}
    if fix and flagged:
        try:
            z = mineru.run([pdf], workdir / f"fix-{alt}", exe=exe, ocr_mode=alt,
                           pages=",".join(str(p + 1) for p in flagged), log_name="mineru-fix.log")[pdf]
            alt_pages = {p["page_idx"]: (p, z) for p in mineru.load(z).get("pages", [])}
        except mineru.MinerUError as e:
            rep.warnings.append(f"재처리 실패: {e}")
    for issue in rep.issues:
        page = pages[issue.page]
        alt_page, z = alt_pages.get(issue.page, (None, None))
        label = f"p.{issue.page + 1} {issue.kind} ({issue.detail})"
        if issue.kind in ("table", "repeat"):
            old = page["blocks"][issue.block]
            cand = _match(old, alt_page["blocks"]) if alt_page else None
            ok = cand is not None and (
                not checks.table_is_garbled(cand.get("content") or "") if issue.kind == "table"
                else not checks.find_repetitions(cand.get("content") or ""))
            if ok:
                page["blocks"][issue.block] = _tag_images(cand, z)
                rep.fixes.append(f"{label} → {alt} 모드 블록으로 교체")
            elif issue.kind == "repeat":
                old["content"], _ = checks.collapse_repetitions(old.get("content") or "")
                rep.warnings.append(f"{label} → 교체 실패, 반복 구간을 줄임")
            else:
                rep.warnings.append(f"{label} → 교체 실패, 표가 깨졌을 수 있음")
        elif alt != "ocr":
            # 스캔본(ocr 모드)의 글자층은 OCR 결과라 기준이 못 된다. txt 모드로 바꾸면 그 글자층을 그대로 베끼게 되므로
            # 글자층 대조 점수로 쪽을 바꾸지 않는다.
            rep.warnings.append(f"{label} → 스캔본이라 그대로 둠")
        else:
            before = rep.page_scores.get(issue.page, (0, 0))
            after = page_score(alt_page, layers[issue.page]) if alt_page else None
            better = after and (after[0] + after[1]) >= (before[0] + before[1]) + 0.1
            clean = alt_page and not find_issues({"pages": [alt_page]}, None).issues
            if better and clean:
                pages[issue.page]["blocks"] = [_tag_images(b, z) for b in alt_page["blocks"]]
                rep.fixes.append(f"{label} → {alt} 모드 쪽으로 교체 (회수 {after[0]:.2f}, 정밀 {after[1]:.2f})")
            else:
                rep.warnings.append(f"{label} → 그대로 둠")
    return sc, rep
