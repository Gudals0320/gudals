"""입력(PDF, 폴더, arXiv ID/URL, MinerU zip)을 받아 논문마다 출력(paper.md, references.md, images/, document.json, meta.json)을 쓴다.

경로
1. arXiv ID가 있으면 arXiv HTML(LaTeXML)을 바꾼다. 변환 오류가 많거나 PDF 글자층과 크게 다르면 버린다.
2. 그 밖에는 MinerU(standard)를 한 번에 돌리고, 입력기(mineru_pdf) → 처리기 사슬(covers, repair, references) → 출력기.

라이브러리로 쓸 때: run(inputs, out, Options(...), progress=콜백) 또는 convert_mineru_zip(zip, out, pdf=...).
둘 다 문서마다 DocResult(JSON으로 옮길 수 있는 to_dict)를 돌려준다. 입력이 잘못되면 PaperparseError(code)를 던지고,
문서 하나의 실패는 DocResult.status == "failed"와 error {"code", "message"}로 남긴다.
"""
from __future__ import annotations

import json
import time
import traceback
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from . import __version__, arxiv, mineru
from .core.context import Context, text_layer
from .core.document import Document, jsonable
from .core.progress import ProgressFn, Reporter
from .core.registry import detect_input, exporter, exporter_info, importer, names, processor
from .core.registry import meta as _meta
from .errors import (ArxivUnavailable, ConversionError, InputNotFound, InvalidOption, MinerUFailed, PaperparseError,
                     UnsupportedInput)
from .exporters import markdown as md_exporter
from .processors import DEFAULT_CHAINS
from .util import count_tokens, overlap, prose, slugify, words

ARXIV_MAX_ERRORS = 20
ARXIV_MIN_RECALL = 0.8
DEFAULT_FORMATS = ("markdown", "document_json")


@dataclass
class Options:
    source: str = "auto"  # auto: arXiv HTML 먼저 / arxiv: arXiv HTML만 / pdf: 항상 MinerU
    fix: bool = True  # 문제 쪽 재처리(MinerU를 다시 돌림)
    ocr_mode: str = "auto"  # MinerU OCR 모드 auto|txt|ocr
    mineru_exe: Path | None = None
    cache: Path | None = None  # arXiv 내려받기 캐시(기본 <out>/.cache)
    formats: tuple[str, ...] = DEFAULT_FORMATS  # 출력기 이름들
    processors: dict[str, list[str]] | None = None  # 경로(route) → 처리기 사슬. 없으면 processors.DEFAULT_CHAINS
    export_options: dict[str, dict] | None = None  # 출력기 이름 → 옵션(예: {"latex": {"body_only": True}})

    def validate(self) -> "Options":
        if self.source not in ("auto", "arxiv", "pdf"):
            raise InvalidOption(f"source는 auto|arxiv|pdf: {self.source}", option="source")
        if self.ocr_mode not in ("auto", "txt", "ocr"):
            raise InvalidOption(f"ocr_mode는 auto|txt|ocr: {self.ocr_mode}", option="ocr_mode")
        if tuple(self.formats) == ("all",):
            self.formats = tuple(names("exporter"))
        for f in self.formats:
            exporter(f)
        for name, opts in (self.export_options or {}).items():
            exporter(name)
            known = exporter_meta(name).get("options", {})
            for k in opts:
                if k not in known:
                    raise InvalidOption(f"출력기 {name}에 옵션 {k}이 없다(있는 것: {', '.join(known) or '없음'})",
                                        option=f"{name}.{k}")
        for chain in (self.processors or {}).values():
            for p in chain:
                processor(p)
        return self

    def chain(self, route: str) -> list[str]:
        return list((self.processors or {}).get(route, DEFAULT_CHAINS.get(route, [])))

    def to_dict(self) -> dict:
        return jsonable({f.name: getattr(self, f.name) for f in fields(self)})


@dataclass
class DocResult:
    """문서 하나의 결과. to_dict()는 JSON으로 옮길 수 있다."""

    input: str
    slug: str
    status: str = "pending"  # ok | failed
    route: str | None = None  # arxiv-html | mineru
    arxiv_id: str | None = None
    pages: int | None = None
    outdir: str | None = None
    outputs: dict = field(default_factory=dict)  # paper, references, images, document_json, structured_content, meta
    tokens: dict = field(default_factory=dict)  # {"paper", "references"}
    issues: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    timings: dict = field(default_factory=dict)  # 초
    error: dict | None = None  # {"code", "message", "detail"?}
    meta: dict = field(default_factory=dict)  # meta.json 내용

    @property
    def done(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict:
        return jsonable({f.name: getattr(self, f.name) for f in fields(self)})


@dataclass
class Job:
    input: str
    pdf: Path | None
    arxiv_id: str | None
    slug: str
    result: DocResult = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.result is None:
            self.result = DocResult(self.input, self.slug, arxiv_id=self.arxiv_id)

    @property
    def meta(self) -> dict:
        return self.result.meta


def exporter_meta(name: str) -> dict:
    return _meta("exporter", name)


def make_jobs(inputs: list[str]) -> list[Job]:
    """입력을 문서 단위 작업으로 푼다. 잘못된 입력은 InputNotFound / UnsupportedInput."""
    jobs, seen = [], set()
    for raw in inputs:
        spec = detect_input(raw)
        if spec.kind == "pdf_dir":
            pdfs = sorted(spec.path.glob("*.pdf"))
            if not pdfs:
                raise UnsupportedInput(f"폴더에 PDF가 없다: {raw}", input=raw)
        elif spec.kind == "pdf":
            pdfs = [spec.path]
        elif spec.kind == "arxiv":
            jobs.append(Job(raw, None, spec.arxiv_id, slugify(spec.arxiv_id.replace("/", "_"))))
            continue
        else:
            raise UnsupportedInput(f"이 입력은 run이 아니라 다른 함수로 넣는다({spec.kind}): {raw}", input=raw, kind=spec.kind)
        for pdf in pdfs:
            jobs.append(Job(str(pdf), pdf.resolve(), arxiv.id_from_pdf(pdf), slugify(pdf.stem)))
    for j in jobs:
        base, n = j.slug, 2
        while j.slug in seen:
            j.slug = f"{base}-{n}"
            n += 1
        j.result.slug = j.slug
        seen.add(j.slug)
    return jobs


# 처리기 사슬과 출력기 -----------------------------------------------------------------

def process(doc: Document, route: str, ctx: Context, options: Options) -> Document:
    chain = options.chain(route)
    for i, name in enumerate(chain, 1):
        ctx.emit("process", level="debug", current=i, total=len(chain), processor=name)
        doc = processor(name)(doc, ctx)
    return doc


def export(doc: Document, outdir: Path, ctx: Context, options: Options) -> dict:
    outputs: dict[str, Any] = {}
    for i, name in enumerate(options.formats, 1):
        ctx.emit("export", level="debug", current=i, total=len(options.formats), exporter=name)
        outputs.update(exporter(name)(doc, outdir, ctx, **(options.export_options or {}).get(name, {})))
    return outputs


def _finish(job: Job, doc: Document, out: Path, ctx: Context, options: Options, meta_update: dict,
            extra_outputs: dict | None = None) -> None:
    """출력기를 돌리고 meta.json을 쓰고 결과를 채운다."""
    d = out / job.slug
    d.mkdir(parents=True, exist_ok=True)
    outputs = export(doc, d, ctx, options)
    outputs.update(extra_outputs or {})
    paper = md_exporter.paper(doc)
    refs = [r.text for r in doc.references]
    job.meta.update(meta_update)
    job.meta.update(tokens={"paper": count_tokens(paper), "references": count_tokens("\n".join(refs))},
                    references=len(refs), paperparse=__version__)
    (d / "meta.json").write_text(json.dumps(job.meta, ensure_ascii=False, indent=1), encoding="utf-8")
    outputs["meta"] = str(d / "meta.json")
    r = job.result
    r.status, r.route, r.arxiv_id, r.pages, r.outdir = "ok", doc.meta.route, doc.meta.arxiv_id, doc.meta.pages, str(d)
    r.outputs, r.tokens = outputs, job.meta["tokens"]
    r.issues, r.fixes, r.warnings = [str(i) for i in doc.issues], list(doc.fixes), list(doc.warnings)
    r.timings["seconds"] = job.meta.get("seconds")


def _fail(job: Job, out: Path, err: PaperparseError | dict, report: Reporter) -> None:
    e = err.to_dict() if isinstance(err, PaperparseError) else err
    job.meta["error"] = e["message"]
    job.meta["error_code"] = e["code"]
    d = out / job.slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps(job.meta, ensure_ascii=False, indent=1), encoding="utf-8")
    job.result.status, job.result.error = "failed", e
    job.result.outdir, job.result.outputs = str(d), {"meta": str(d / "meta.json")}
    report("failed", level="warning", doc=job.slug, error=e)


def _internal(e: Exception) -> dict:
    return {"code": "internal_error", "message": f"{type(e).__name__}: {e}",
            "detail": {"traceback": traceback.format_exc(limit=8)}}


# arXiv 경로 ---------------------------------------------------------------------------

def try_arxiv(job: Job, client: arxiv.Client, out: Path, options: Options, report: Reporter) -> PaperparseError | None:
    """arXiv HTML로 끝내면 None, 아니면 까닭(오류)을 돌려준다(PDF 경로로 넘긴다)."""
    t0 = time.perf_counter()
    ctx = Context(slug=job.slug, pdf=job.pdf, report=report)
    try:
        html = client.html(job.arxiv_id)
    except Exception as e:  # 네트워크 오류는 PDF 경로로 넘긴다
        job.meta.setdefault("arxiv_rejected", []).append(f"HTML 받기 실패: {e}")
        return ArxivUnavailable(f"arXiv HTML 받기 실패: {e}", arxiv_id=job.arxiv_id)
    if html is None:
        job.meta.setdefault("arxiv_rejected", []).append("arXiv HTML 없음")
        return ArxivUnavailable("arXiv HTML 없음", arxiv_id=job.arxiv_id)
    try:
        doc = importer("arxiv_html")().load(html, job.arxiv_id, input=job.input, pdf=job.pdf)
    except ConversionError as e:
        job.meta.setdefault("arxiv_rejected", []).append(str(e))
        return e
    errors = doc.meta.tools["latexml"]["errors"]
    reasons = []
    if errors > ARXIV_MAX_ERRORS:
        reasons.append(f"LaTeXML 오류 {errors}개")
    if job.pdf:
        ref = words(" ".join(text_layer(job.pdf)))
        body = md_exporter.body(doc, page_anchors=False)
        rec, prec = overlap(ref, words(prose(body + "\n".join(r.text for r in doc.references))))
        job.meta["arxiv_vs_pdf"] = {"recall": round(rec, 3), "precision": round(prec, 3)}
        if rec < ARXIV_MIN_RECALL:
            reasons.append(f"PDF 글자층 회수율 {rec:.2f}")
    if reasons:
        job.meta.setdefault("arxiv_rejected", []).extend(reasons)
        report("arxiv", f"  {job.slug}: arXiv HTML 버림 ({', '.join(reasons)})", doc=job.slug)
        return ArxivUnavailable("arXiv HTML 품질 미달: " + ", ".join(reasons), arxiv_id=job.arxiv_id)
    doc = process(doc, "arxiv-html", ctx, options)
    counts = doc.meta.extra.get("counts", {})
    _finish(job, doc, out, ctx, options, dict(
        route="arxiv-html", arxiv_id=job.arxiv_id, latexml_errors=errors, figures=counts.get("figures", 0),
        tables=counts.get("tables", 0), equations=counts.get("equations", 0),
        seconds=round(time.perf_counter() - t0, 2), warnings=list(doc.warnings), fixes=list(doc.fixes)))
    return None


# MinerU 경로 --------------------------------------------------------------------------

def _mineru_doc(job: Job, zip_path: Path, sc: dict, out: Path, work: Path, options: Options, report: Reporter,
                share_s: float = 0.0) -> None:
    t1 = time.perf_counter()
    ctx = Context(slug=job.slug, pdf=job.pdf, workdir=work / job.slug, mineru_exe=options.mineru_exe,
                  fix=options.fix, report=report)
    ctx.emit("import", level="debug", importer="mineru_pdf")
    doc = importer("mineru_pdf")().load(zip_path, pdf=job.pdf, input=job.input, structured=sc)
    doc.meta.arxiv_id = job.arxiv_id or doc.meta.arxiv_id
    doc = process(doc, "mineru", ctx, options)
    d = out / job.slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "structured_content.json").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
    pages = doc.meta.pages
    _finish(job, doc, out, ctx, options, dict(
        route="mineru", arxiv_id=doc.meta.arxiv_id, pages=pages, mineru=doc.meta.tools.get("mineru", {}),
        seconds=round(share_s + time.perf_counter() - t1, 2),
        issues=[str(i) for i in doc.issues], fixes=list(doc.fixes), warnings=list(doc.warnings),
        page_scores={str(k): [round(a, 3), round(b, 3)] for k, (a, b) in doc.page_scores.items()}),
        {"structured_content": str(d / "structured_content.json")})
    report("done", f"  {job.slug}: {pages}쪽, 문제 {len(doc.issues)}, 수정 {len(doc.fixes)}, 경고 {len(doc.warnings)}",
           doc=job.slug, result=job.result.to_dict())


def run_pdf_batch(jobs: list[Job], out: Path, work: Path, options: Options, report: Reporter) -> None:
    t0 = time.perf_counter()
    try:
        zips = mineru.run([j.pdf for j in jobs], work / "mineru", exe=options.mineru_exe, ocr_mode=options.ocr_mode)
    except MinerUFailed as e:
        for j in jobs:
            _fail(j, out, e, report)
        return
    batch_s = time.perf_counter() - t0
    report("mineru", level="debug", total=len(jobs), seconds=round(batch_s, 2))
    loaded = {}
    for j in jobs:
        if j.pdf in zips:
            try:
                loaded[j.slug] = mineru.load(zips[j.pdf])
            except PaperparseError as e:
                _fail(j, out, e, report)
    total_pages = sum(len(sc.get("pages", [])) for sc in loaded.values())
    for i, j in enumerate(jobs, 1):
        if j.result.status == "failed":
            continue
        z = zips.get(j.pdf)
        if not z:
            _fail(j, out, MinerUFailed("MinerU 결과 없음", pdf=str(j.pdf)), report)
            continue
        sc = loaded[j.slug]
        share = batch_s * len(sc.get("pages", [])) / max(1, total_pages)
        try:
            _mineru_doc(j, z, sc, out, work, options, report, share)
        except PaperparseError as e:
            _fail(j, out, e, report)
        except Exception as e:  # 문서 하나가 나머지를 막지 않게
            _fail(j, out, _internal(e), report)


# 공개 함수 ----------------------------------------------------------------------------

def _options(options: Options | None, kw: dict) -> Options:
    options = options or Options()
    if "exe" in kw:
        kw["mineru_exe"] = kw.pop("exe")
    for k, v in kw.items():
        if not hasattr(options, k):
            raise InvalidOption(f"알 수 없는 옵션: {k}", option=k)
        setattr(options, k, v)
    if isinstance(options.formats, str):
        options.formats = tuple(f for f in options.formats.split(",") if f)
    return options.validate()


def run(inputs: list[str], out: Path, options: Options | None = None, *, progress: ProgressFn | None = None,
        **kw) -> list[DocResult]:
    """입력들을 처리한다. kw는 Options 필드(source=, fix=, ocr_mode=, mineru_exe= 또는 exe=, cache=, formats=)."""
    options = _options(options, kw)
    report = Reporter(progress)
    out = Path(out)
    jobs = make_jobs(list(inputs))
    report("plan", level="debug", total=len(jobs), options=options.to_dict(),
           jobs=[{"input": j.input, "slug": j.slug, "arxiv_id": j.arxiv_id} for j in jobs])
    out.mkdir(parents=True, exist_ok=True)
    cache = options.cache or out / ".cache"
    work = out / ".work"
    client = arxiv.Client(cache)
    pending = []
    for n, j in enumerate(jobs, 1):
        j.meta.update(input=j.input)
        why = None
        if options.source != "pdf" and j.arxiv_id:
            report("arxiv", f"{j.slug}: arXiv {j.arxiv_id} HTML 시도", doc=j.slug, current=n, total=len(jobs))
            try:
                why = try_arxiv(j, client, out, options, report)
            except PaperparseError as e:
                why = e
            except Exception as e:
                _fail(j, out, _internal(e), report)
                continue
            if why is None:
                report("done", doc=j.slug, current=n, total=len(jobs), result=j.result.to_dict())
                continue
        if options.source == "arxiv":
            err = why.to_dict() if why else ArxivUnavailable("arXiv ID가 없다").to_dict()
            err = {**err, "message": "arXiv 경로만 허용(--source arxiv): " + err["message"]}
            _fail(j, out, err, report)
            continue
        if j.pdf is None and j.arxiv_id:
            try:
                j.pdf = client.pdf(j.arxiv_id)
            except Exception as e:
                j.meta.setdefault("arxiv_rejected", []).append(f"PDF 받기 실패: {e}")
        if j.pdf is None:
            _fail(j, out, ArxivUnavailable("PDF 없음", arxiv_id=j.arxiv_id), report)
            continue
        pending.append(j)
    if pending:
        report("mineru", f"MinerU: PDF {len(pending)}편", total=len(pending))
        run_pdf_batch(pending, out, work, options, report)
    results = [j.result for j in jobs]
    report("finish", level="debug", total=len(results), ok=sum(r.done for r in results))
    return results


def convert_mineru_zip(zip_path: Path, out: Path, *, pdf: Path | None = None, options: Options | None = None,
                       progress: ProgressFn | None = None, slug: str | None = None, **kw) -> DocResult:
    """이미 있는 MinerU zip에서 다시 만든다(GPU 없이). pdf가 있으면 글자층 검사와 재처리(fix)에 쓴다."""
    options = _options(options, kw)
    report = Reporter(progress)
    zip_path, out = Path(zip_path), Path(out)
    if not zip_path.exists():
        raise InputNotFound(f"MinerU zip이 없다: {zip_path}", input=str(zip_path))
    if pdf is not None and not Path(pdf).exists():
        raise InputNotFound(f"PDF가 없다: {pdf}", input=str(pdf))
    pdf = Path(pdf).resolve() if pdf else None
    name = pdf.stem if pdf else zip_path.stem
    job = Job(str(pdf) if pdf else str(zip_path), pdf, arxiv.id_from_pdf(pdf) if pdf else None, slug or slugify(name))
    job.meta.update(input=job.input)
    report("plan", level="debug", total=1, options=options.to_dict(), jobs=[{"input": job.input, "slug": job.slug}])
    try:
        sc = mineru.load(zip_path)
        _mineru_doc(job, zip_path, sc, out, out / ".work", options, report)
    except PaperparseError as e:
        _fail(job, out, e, report)
    except Exception as e:
        _fail(job, out, _internal(e), report)
    report("finish", level="debug", total=1, ok=int(job.result.done))
    return job.result


def components() -> dict:
    """등록된 입력기·처리기·출력기 이름(도움말·에이전트용)."""
    return {"importers": names("importer"), "processors": names("processor"), "exporters": names("exporter"),
            "default_chains": DEFAULT_CHAINS, "default_formats": list(DEFAULT_FORMATS), "exporter_info": exporter_info()}
