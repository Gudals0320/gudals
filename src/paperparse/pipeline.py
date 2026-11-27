"""입력(PDF, 폴더, arXiv ID/URL)을 받아 논문마다 paper.md, references.md, images/, meta.json을 쓴다.

경로
1. arXiv ID가 있으면 arXiv HTML(LaTeXML)을 바꾼다. 변환 오류가 많거나 PDF 글자층과 크게 다르면 버린다.
2. 그 밖에는 MinerU(standard)를 한 번에 돌리고, 검사·재처리(repair) 뒤 Markdown을 만든다.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, arxiv, latexml, mineru, repair
from .render import render
from .util import count_tokens, overlap, prose, slugify, words

ARXIV_MAX_ERRORS = 20
ARXIV_MIN_RECALL = 0.8


@dataclass
class Job:
    input: str
    pdf: Path | None
    arxiv_id: str | None
    slug: str
    meta: dict = field(default_factory=dict)
    done: bool = False


def make_jobs(inputs: list[str]) -> list[Job]:
    jobs, seen = [], set()
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            pdfs = sorted(p.glob("*.pdf"))
        elif p.suffix.lower() == ".pdf" and p.exists():
            pdfs = [p]
        else:
            pdfs = []
        if pdfs:
            for pdf in pdfs:
                jobs.append(Job(str(pdf), pdf.resolve(), arxiv.id_from_pdf(pdf), slugify(pdf.stem)))
            continue
        aid = arxiv.parse_id(raw)
        if not aid:
            raise SystemExit(f"입력을 알 수 없다(PDF 경로, 폴더, arXiv ID/URL이 아님): {raw}")
        jobs.append(Job(raw, None, aid, slugify(aid.replace("/", "_"))))
    for j in jobs:
        base, n = j.slug, 2
        while j.slug in seen:
            j.slug = f"{base}-{n}"
            n += 1
        seen.add(j.slug)
    return jobs


def _front_matter(title: str | None, source: str, pages: int | None, n_refs: int, warnings: int) -> str:
    lines = ["---"]
    if title:
        lines.append("title: " + json.dumps(title, ensure_ascii=False))
    lines.append(f"source: {source}")
    if pages:
        lines.append(f"pages: {pages}")
    if n_refs:
        lines.append(f"references: references.md ({n_refs})")
    if warnings:
        lines.append(f"warnings: {warnings} (meta.json)")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def _write(job: Job, out: Path, body: str, refs: list[str], front: str) -> None:
    d = out / job.slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "paper.md").write_text(front + body, encoding="utf-8")
    if refs:
        (d / "references.md").write_text("# References\n\n" + "\n".join(f"- {r}" for r in refs) + "\n", encoding="utf-8")
    elif (d / "references.md").exists():
        (d / "references.md").unlink()
    job.meta.update(tokens={"paper": count_tokens(front + body), "references": count_tokens("\n".join(refs))},
                    references=len(refs), paperparse=__version__)
    (d / "meta.json").write_text(json.dumps(job.meta, ensure_ascii=False, indent=1), encoding="utf-8")
    job.done = True


def try_arxiv(job: Job, client: arxiv.Client, out: Path, log) -> bool:
    t0 = time.perf_counter()
    try:
        html = client.html(job.arxiv_id)
    except Exception as e:  # 네트워크 오류는 PDF 경로로 넘긴다
        job.meta.setdefault("arxiv_rejected", []).append(f"HTML 받기 실패: {e}")
        return False
    if html is None:
        job.meta.setdefault("arxiv_rejected", []).append("arXiv HTML 없음")
        return False
    try:
        conv = latexml.convert(html, job.arxiv_id)
    except latexml.ConversionError as e:
        job.meta.setdefault("arxiv_rejected", []).append(str(e))
        return False
    reasons = []
    if conv.errors > ARXIV_MAX_ERRORS:
        reasons.append(f"LaTeXML 오류 {conv.errors}개")
    if job.pdf:
        ref = words(" ".join(repair.text_layer(job.pdf)))
        rec, prec = overlap(ref, words(prose(conv.markdown + "\n".join(conv.references))))
        job.meta["arxiv_vs_pdf"] = {"recall": round(rec, 3), "precision": round(prec, 3)}
        if rec < ARXIV_MIN_RECALL:
            reasons.append(f"PDF 글자층 회수율 {rec:.2f}")
    if reasons:
        job.meta.setdefault("arxiv_rejected", []).extend(reasons)
        log(f"  {job.slug}: arXiv HTML 버림 ({', '.join(reasons)})")
        return False
    job.meta.update(route="arxiv-html", arxiv_id=job.arxiv_id, latexml_errors=conv.errors,
                    figures=conv.figures, tables=conv.tables, equations=conv.equations,
                    seconds=round(time.perf_counter() - t0, 2), warnings=[], fixes=[])
    front = _front_matter(conv.title, f"arXiv {job.arxiv_id} (arXiv HTML/LaTeXML)", None, len(conv.references), 0)
    _write(job, out, conv.markdown, conv.references, front)
    return True


def run_pdf_batch(jobs: list[Job], out: Path, work: Path, *, exe=None, fix=True, ocr_mode="auto", log=print) -> None:
    t0 = time.perf_counter()
    zips = mineru.run([j.pdf for j in jobs], work / "mineru", exe=exe, ocr_mode=ocr_mode)
    batch_s = time.perf_counter() - t0
    loaded = {j.slug: mineru.load(zips[j.pdf]) for j in jobs if j.pdf in zips}
    total_pages = sum(len(sc.get("pages", [])) for sc in loaded.values())
    for j in jobs:
        z = zips.get(j.pdf)
        if not z:
            j.meta["error"] = "MinerU 결과 없음"
            continue
        t1 = time.perf_counter()
        sc, rep = repair.check_and_fix(j.pdf, loaded[j.slug], work / j.slug, exe=exe, fix=fix)
        r = render(sc)
        d = out / j.slug
        d.mkdir(parents=True, exist_ok=True)
        src_zip = {}
        for page in sc.get("pages", []):
            for b in page.get("blocks", []):
                if b.get("image_source"):
                    src_zip[b["image_source"]] = (Path(b.get("_zip", z)), b.get("_zip_name", b["image_source"]))
        for src in r.images:
            zp, name = src_zip.get(src, (z, src))
            data = mineru.read_image(zp, name)
            if data:
                (d / src).parent.mkdir(parents=True, exist_ok=True)
                (d / src).write_bytes(data)
        (d / "structured_content.json").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        ext = sc.get("extensions", {}).get("mineru", {})
        version = sc.get("metadata", {}).get("producer", {}).get("version", "?")
        pages = len(sc.get("pages", []))
        j.meta.update(route="mineru", arxiv_id=j.arxiv_id or r.arxiv_id, pages=pages,
                      mineru={"version": version, **ext},
                      seconds=round(batch_s * pages / max(1, total_pages) + time.perf_counter() - t1, 2),
                      issues=[f"p.{i.page + 1} {i.kind}: {i.detail}" for i in rep.issues],
                      fixes=rep.fixes, warnings=rep.warnings,
                      page_scores={str(k + 1): [round(a, 3), round(b, 3)] for k, (a, b) in rep.page_scores.items()})
        front = _front_matter(r.title, f"{j.pdf.name} (MinerU {version} {ext.get('tier', '')}, {ext.get('parse_mode', '')})",
                              pages, len(r.references), len(rep.warnings))
        _write(j, out, r.markdown, r.references, front)
        log(f"  {j.slug}: {pages}쪽, 문제 {len(rep.issues)}, 수정 {len(rep.fixes)}, 경고 {len(rep.warnings)}")


def run(inputs: list[str], out: Path, *, source: str = "auto", fix: bool = True, exe=None,
        cache: Path | None = None, ocr_mode: str = "auto", log=print) -> list[Job]:
    out.mkdir(parents=True, exist_ok=True)
    cache = cache or out / ".cache"
    work = out / ".work"
    jobs = make_jobs(inputs)
    client = arxiv.Client(cache)
    pending = []
    for j in jobs:
        j.meta.update(input=j.input)
        if source != "pdf" and j.arxiv_id:
            log(f"{j.slug}: arXiv {j.arxiv_id} HTML 시도")
            if try_arxiv(j, client, out, log):
                continue
        if source == "arxiv":
            j.meta["error"] = "arXiv 경로만 허용(--source arxiv)"
            continue
        if j.pdf is None and j.arxiv_id:
            j.pdf = client.pdf(j.arxiv_id)
        if j.pdf is None:
            j.meta["error"] = "PDF 없음"
            continue
        pending.append(j)
    if pending:
        log(f"MinerU: PDF {len(pending)}편")
        run_pdf_batch(pending, out, work, exe=exe, fix=fix, ocr_mode=ocr_mode, log=log)
    for j in jobs:
        if not j.done:
            d = out / j.slug
            d.mkdir(parents=True, exist_ok=True)
            (d / "meta.json").write_text(json.dumps(j.meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return jobs
