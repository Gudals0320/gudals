"""입력(PDF, 폴더, arXiv ID/URL, MinerU zip, DOCX·PPTX·XLSX, 그림, LaTeX 원본)을 받아 문서마다 출력(paper.md,
references.md, images/, document.json, meta.json)을 쓴다.

경로
1. arXiv ID가 있으면 arXiv HTML(LaTeXML)을 바꾼다. 변환 오류가 많거나 PDF 글자층과 크게 다르면 버린다.
2. 버렸거나 HTML이 없으면(Options.arxiv_latex) arXiv e-print LaTeX 원본을 pandoc으로 바꾼다. PDF 글자층 회수율 0.85 미만,
   원본 표시 수식의 90% 미만, pandoc 실패면 버린다.
3. 그 밖에는 MinerU(standard)를 한 번에 돌리고, 입력기(mineru_pdf) → 처리기 사슬(covers, repair, references) → 출력기.
- DOCX·PPTX·XLSX는 MinerU flash(GPU 모델 없이)로 한 번에, 입력기 mineru_office.
- 그림은 PDF로 감싸(importers.image) 3의 PDF와 함께 MinerU로.
- 로컬 LaTeX(.tex, 폴더, zip, tar.gz)는 latex_source로(옆에 같은 이름 PDF가 있으면 회수율을 재어 경고만).

라이브러리로 쓸 때: run(inputs, out, Options(...), progress=콜백) 또는 convert_mineru_zip(zip, out, pdf=...).
둘 다 문서마다 DocResult(JSON으로 옮길 수 있는 to_dict)를 돌려준다. 입력이 잘못되면 PaperparseError(code)를 던지고,
문서 하나의 실패는 DocResult.status == "failed"와 error {"code", "message"}로 남긴다.
"""
from __future__ import annotations

import json
import shutil
import time
import traceback
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from . import __version__, arxiv, mineru, texsource
from .core.context import Context, text_layer
from .core.document import Document, jsonable
from .core.progress import ProgressFn, Reporter
from .core.registry import detect_input, exporter, exporter_info, importer, names, processor
from .core.registry import meta as _meta
from .errors import (ArxivUnavailable, ConversionError, InputNotFound, InvalidOption, MinerUFailed, PaperparseError,
                     UnsupportedInput)
from .importers.mineru_office import is_office_zip
from .exporters import markdown as md_exporter
from .processors import DEFAULT_CHAINS
from .util import count_tokens, overlap, prose, slugify, words

ARXIV_MAX_ERRORS = 20
ARXIV_MIN_RECALL = 0.8
LATEX_MIN_RECALL = 0.85  # arXiv LaTeX 원본 경로의 PDF 글자층 회수율 문턱
LATEX_MIN_DISPLAY = 0.9  # 원본 표시 수식 중 살아남아야 하는 몫
DEFAULT_FORMATS = ("markdown", "document_json")
NEW_KINDS = ("office", "image", "latex")  # meta.json에 input_kind를 적는 입력(예전 입력의 출력은 그대로 둔다)


@dataclass
class Options:
    source: str = "auto"  # auto: arXiv HTML → arXiv LaTeX → MinerU / arxiv: arXiv HTML만 / latex: arXiv LaTeX만 / pdf: 항상 MinerU
    arxiv_latex: bool = True  # auto에서 arXiv HTML이 없거나 버려지면 e-print LaTeX 원본을 쓴다
    fix: bool = True  # 문제 쪽 재처리(MinerU를 다시 돌림)
    ocr_mode: str = "auto"  # MinerU OCR 모드 auto|txt|ocr
    mineru_exe: Path | None = None
    cache: Path | None = None  # arXiv 내려받기 캐시(기본 <out>/.cache)
    formats: tuple[str, ...] = DEFAULT_FORMATS  # 출력기 이름들
    processors: dict[str, list[str]] | None = None  # 경로(route) → 처리기 사슬. 없으면 processors.DEFAULT_CHAINS
    export_options: dict[str, dict] | None = None  # 출력기 이름 → 옵션(예: {"latex": {"body_only": True}})

    def validate(self) -> "Options":
        if self.source not in ("auto", "arxiv", "latex", "pdf"):
            raise InvalidOption(f"source는 auto|arxiv|latex|pdf: {self.source}", option="source")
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
    route: str | None = None  # arxiv-html | latex | mineru | mineru-office
    input_kind: str | None = None  # pdf | arxiv | office | image | latex | mineru_zip
    arxiv_id: str | None = None
    pages: int | None = None
    outdir: str | None = None
    outputs: dict = field(default_factory=dict)  # paper, references, images, document_json, structured_content, meta
    tokens: dict = field(default_factory=dict)  # {"paper", "references"}
    issues: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # 믿기 전에 볼 것
    notes: list[str] = field(default_factory=list)  # 알림(품질 문제 아님)
    timings: dict = field(default_factory=dict)  # 초
    error: dict | None = None  # {"code", "message", "detail"?}
    meta: dict = field(default_factory=dict)  # meta.json 내용
    sources: dict = field(default_factory=dict)  # 원본 파일 경로: original(받은 파일), pdf, mineru_zip, latex(arXiv e-print)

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
    kind: str = "pdf"  # pdf | arxiv | office | image | latex
    src: Path | None = None  # 받은 파일(office·image·latex)
    staged: Path | None = None  # MinerU에 넣는 사본(office) 또는 그림을 감싼 PDF는 pdf에

    def __post_init__(self):
        if self.result is None:
            self.result = DocResult(self.input, self.slug, arxiv_id=self.arxiv_id, input_kind=self.kind)
        if self.src is not None:
            self.result.sources["original"] = str(self.src)

    @property
    def mineru_input(self) -> Path | None:
        return self.staged or self.pdf

    @property
    def meta(self) -> dict:
        return self.result.meta


def exporter_meta(name: str) -> dict:
    return _meta("exporter", name)


def _stem(p: Path) -> str:
    """입력 파일·폴더의 이름(.tar.gz 같은 두 겹 확장자도 뗌)."""
    if p.is_dir():
        return p.name
    low = p.name.lower()
    for suf in (".tar.gz", ".tgz", ".tar", ".gz"):
        if low.endswith(suf):
            return p.name[: -len(suf)]
    return p.stem


def _sibling_pdf(p: Path) -> Path | None:
    """LaTeX 입력 옆의 같은 이름 PDF(컴파일된 것). 품질 대조와 원문 보기에 쓴다."""
    cands = []
    if p.is_dir():
        main = texsource.find_main(p)
        if main:
            cands.append(main.with_suffix(".pdf"))
    cands.append(p.with_name(_stem(p) + ".pdf"))
    for c in cands:
        if c.is_file():
            return c.resolve()
    return None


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
            jobs.append(Job(raw, None, spec.arxiv_id, slugify(spec.arxiv_id.replace("/", "_")), kind="arxiv"))
            continue
        elif spec.kind in ("office", "image", "latex"):
            p = spec.path.resolve()
            sibling = _sibling_pdf(p) if spec.kind == "latex" else None
            jobs.append(Job(raw, sibling, spec.arxiv_id if spec.kind == "latex" else None, slugify(_stem(p)),
                            kind=spec.kind, src=p))
            continue
        else:
            raise UnsupportedInput(f"이 입력은 run이 아니라 다른 함수로 넣는다({spec.kind}): {raw}", input=raw, kind=spec.kind)
        for pdf in pdfs:
            jobs.append(Job(str(pdf), pdf.resolve(), arxiv.id_from_pdf(pdf), slugify(pdf.stem), kind="pdf"))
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
        t0 = time.perf_counter()
        doc = processor(name)(doc, ctx)
        doc.extra.setdefault("timings", {})[name] = round(time.perf_counter() - t0, 2)  # meta.json timings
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
    if doc.extra.get("timings"):  # 단계별 초: mineru(일괄 처리 몫), 처리기마다(repair는 MinerU 재처리 포함, crossref는 네트워크)
        job.meta["timings"] = dict(doc.extra["timings"])
    job.meta["warnings"] = list(doc.warnings)
    if doc.notes:
        job.meta["notes"] = list(doc.notes)
    job.meta.update(tokens={"paper": count_tokens(paper), "references": count_tokens("\n".join(refs))},
                    references=len(refs), paperparse=__version__)
    (d / "meta.json").write_text(json.dumps(job.meta, ensure_ascii=False, indent=1), encoding="utf-8")
    outputs["meta"] = str(d / "meta.json")
    r = job.result
    r.status, r.route, r.arxiv_id, r.pages, r.outdir = "ok", doc.meta.route, doc.meta.arxiv_id, doc.meta.pages, str(d)
    r.outputs, r.tokens = outputs, job.meta["tokens"]
    r.issues, r.fixes, r.warnings = [str(i) for i in doc.issues], list(doc.fixes), list(doc.warnings)
    r.notes = list(doc.notes)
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


# LaTeX 원본 경로 ---------------------------------------------------------------------

def latex_gate(doc: Document, pdf: Path | None, job: Job) -> list[str]:
    """LaTeX 원본 변환 결과의 품질 문턱. 못 넘은 까닭들(비면 통과). 대조 수치는 job.meta["latex_vs_pdf"]에."""
    reasons = []
    counts = doc.meta.extra.get("counts", {})
    src_display = doc.meta.tools.get("latex", {}).get("display_envs", 0)
    eqs = counts.get("equations", 0)
    stats: dict[str, Any] = {"display_equations": eqs, "display_in_source": src_display}
    if src_display and eqs < LATEX_MIN_DISPLAY * src_display:
        reasons.append(f"표시 수식 {eqs}/{src_display}")
    if not any(b.type == "paragraph" and b.content for b in doc.blocks):
        reasons.append("본문 문단 없음")
    if pdf:
        ref = words(" ".join(text_layer(pdf)))
        body = md_exporter.body(doc, page_anchors=False)
        rec, prec = overlap(ref, words(prose(body + "\n".join(r.text for r in doc.references))))
        stats.update(recall=round(rec, 3), precision=round(prec, 3))
        if rec < LATEX_MIN_RECALL:
            reasons.append(f"PDF 글자층 회수율 {rec:.2f}")
    job.meta["latex_vs_pdf"] = stats
    return reasons


def _latex_finish(job: Job, doc: Document, out: Path, ctx: Context, options: Options, t0: float) -> None:
    doc = process(doc, "latex", ctx, options)
    counts = doc.meta.extra.get("counts", {})
    _finish(job, doc, out, ctx, options, dict(
        route="latex", arxiv_id=doc.meta.arxiv_id, figures=counts.get("figures", 0), tables=counts.get("tables", 0),
        equations=counts.get("equations", 0), latex=doc.meta.tools.get("latex", {}),
        pandoc=doc.meta.tools.get("pandoc", {}), seconds=round(time.perf_counter() - t0, 2),
        warnings=list(doc.warnings), fixes=list(doc.fixes)))


def try_arxiv_latex(job: Job, client: arxiv.Client, out: Path, work: Path, options: Options,
                    report: Reporter) -> PaperparseError | None:
    """arXiv e-print LaTeX 원본으로 끝내면 None, 아니면 까닭(오류)을 돌려준다."""
    t0 = time.perf_counter()
    rejected = job.meta.setdefault("latex_rejected", [])
    try:
        src = client.eprint(job.arxiv_id)
    except Exception as e:  # noqa: BLE001  네트워크 오류는 다음 경로로
        rejected.append(f"e-print 받기 실패: {e}")
        return ArxivUnavailable(f"arXiv e-print 받기 실패: {e}", arxiv_id=job.arxiv_id)
    if src is None:
        rejected.append("e-print 없음(LaTeX 원본을 올리지 않은 논문)")
        return ArxivUnavailable("arXiv LaTeX 원본 없음", arxiv_id=job.arxiv_id)
    if job.pdf is None:
        try:
            job.pdf = client.pdf(job.arxiv_id)
        except Exception as e:  # noqa: BLE001
            job.meta.setdefault("arxiv_rejected", []).append(f"PDF 받기 실패: {e}")
    ctx = Context(slug=job.slug, pdf=job.pdf, workdir=work / "latex" / job.slug, report=report)
    ctx.emit("import", level="debug", importer="latex_source")
    try:
        doc = importer("latex_source")().load(src, workdir=ctx.workdir, input=job.input, arxiv_id=job.arxiv_id,
                                              pdf=job.pdf)
    except PaperparseError as e:
        rejected.append(str(e))
        return e
    reasons = latex_gate(doc, job.pdf, job)
    if job.pdf is None:
        doc.notes.append("원문 PDF가 없어 LaTeX 변환을 글자층과 대조하지 못함")
    if reasons:
        rejected.extend(reasons)
        report("arxiv", f"  {job.slug}: arXiv LaTeX 버림 ({', '.join(reasons)})", doc=job.slug)
        return ArxivUnavailable("arXiv LaTeX 품질 미달: " + ", ".join(reasons), arxiv_id=job.arxiv_id)
    if not rejected:
        job.meta.pop("latex_rejected", None)
    job.result.sources["latex"] = str(src)
    _latex_finish(job, doc, out, ctx, options, t0)
    return None


def run_latex(job: Job, out: Path, work: Path, options: Options, report: Reporter) -> None:
    """로컬 LaTeX 원본(.tex, 폴더, zip, tar.gz). 같은 이름 PDF가 옆에 있으면 대조해 문턱 미달을 경고로 남긴다."""
    t0 = time.perf_counter()
    ctx = Context(slug=job.slug, pdf=job.pdf, workdir=work / "latex" / job.slug, report=report)
    ctx.emit("import", f"{job.slug}: LaTeX 원본 변환", importer="latex_source")
    try:
        doc = importer("latex_source")().load(job.src, workdir=ctx.workdir, input=job.input, arxiv_id=job.arxiv_id,
                                              pdf=job.pdf)
        for r in latex_gate(doc, job.pdf, job):
            doc.warnings.append(f"품질 문턱 미달: {r}")
        _latex_finish(job, doc, out, ctx, options, t0)
        report("done", f"  {job.slug}: LaTeX 원본, 수식 {doc.meta.extra.get('counts', {}).get('equations', 0)}",
               doc=job.slug, result=job.result.to_dict())
    except PaperparseError as e:
        _fail(job, out, e, report)
    except Exception as e:  # noqa: BLE001
        _fail(job, out, _internal(e), report)


# MinerU 경로 --------------------------------------------------------------------------

def _mineru_doc(job: Job, zip_path: Path, sc: dict, out: Path, work: Path, options: Options, report: Reporter,
                share_s: float = 0.0) -> None:
    t1 = time.perf_counter()
    ctx = Context(slug=job.slug, pdf=job.pdf, workdir=work / job.slug, mineru_exe=options.mineru_exe,
                  fix=options.fix, report=report)
    if job.kind == "office" or is_office_zip(sc):
        job.kind = job.result.input_kind = "office" if job.kind != "mineru_zip" else job.kind
        ctx.pdf = None
        ctx.emit("import", level="debug", importer="mineru_office")
        doc = importer("mineru_office")().load(zip_path, source=job.src, input=job.input, structured=sc)
    elif job.kind == "image":
        ctx.emit("import", level="debug", importer="image")
        doc = importer("image")().load(zip_path, pdf=job.pdf, source=job.src, input=job.input, structured=sc)
    else:
        ctx.emit("import", level="debug", importer="mineru_pdf")
        doc = importer("mineru_pdf")().load(zip_path, pdf=job.pdf, input=job.input, structured=sc)
    doc.meta.arxiv_id = job.arxiv_id or doc.meta.arxiv_id
    if share_s:
        doc.extra.setdefault("timings", {})["mineru"] = round(share_s, 2)
    job.result.sources["mineru_zip"] = str(zip_path)
    if job.pdf is not None:
        job.result.sources["pdf"] = str(job.pdf)
    doc = process(doc, doc.meta.route or "mineru", ctx, options)
    d = out / job.slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "structured_content.json").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
    pages = doc.meta.pages
    _finish(job, doc, out, ctx, options, dict(
        route=doc.meta.route or "mineru", arxiv_id=doc.meta.arxiv_id, pages=pages, mineru=doc.meta.tools.get("mineru", {}),
        **({"input_kind": job.result.input_kind} if job.result.input_kind in NEW_KINDS else {}),
        seconds=round(share_s + time.perf_counter() - t1, 2),
        issues=[str(i) for i in doc.issues], fixes=list(doc.fixes), warnings=list(doc.warnings),
        page_scores={str(k): [round(a, 3), round(b, 3)] for k, (a, b) in doc.page_scores.items()}),
        {"structured_content": str(d / "structured_content.json")})
    report("done", f"  {job.slug}: {pages}쪽, 문제 {len(doc.issues)}, 수정 {len(doc.fixes)}, 경고 {len(doc.warnings)}",
           doc=job.slug, result=job.result.to_dict())


def _call_done(on_done, job: Job) -> None:
    """문서 하나가 끝나면 바로 알린다(앱이 묶음 전체를 기다리지 않고 서재에 넣게). 알리는 쪽의 실패는 삼킨다."""
    if on_done is not None and job.result.status == "ok":
        try:
            on_done(job.result)
        except Exception:  # noqa: BLE001  끝에 한 번 더 넣으므로 결과는 잃지 않는다
            traceback.print_exc()


def run_pdf_batch(jobs: list[Job], out: Path, work: Path, options: Options, report: Reporter,
                  tier: str = "standard", on_done=None) -> None:
    """MinerU를 한 프로세스로 돌린다(PDF·그림 PDF는 standard, office는 flash)."""
    t0 = time.perf_counter()

    def tick(d: dict) -> None:  # 오래 걸리는 MinerU 동안의 진행(앱 진행 막대·parse-cli 진행 줄). 취소는 여기서 던져진다
        report("mineru", level="debug", total=len(jobs), tier=tier, **d)

    try:
        zips = mineru.run([j.mineru_input for j in jobs], work / ("mineru" if tier == "standard" else f"mineru-{tier}"),
                          exe=options.mineru_exe, tier=tier, ocr_mode=options.ocr_mode if tier != "flash" else "auto",
                          on_tick=tick)
    except MinerUFailed as e:
        for j in jobs:
            _fail(j, out, e, report)
        return
    batch_s = time.perf_counter() - t0
    report("mineru", level="debug", total=len(jobs), seconds=round(batch_s, 2))
    loaded = {}
    for j in jobs:
        if j.mineru_input in zips:
            try:
                loaded[j.slug] = mineru.load(zips[j.mineru_input])
            except PaperparseError as e:
                _fail(j, out, e, report)
    total_pages = sum(len(sc.get("pages", [])) for sc in loaded.values())
    for i, j in enumerate(jobs, 1):
        if j.result.status == "failed":
            continue
        z = zips.get(j.mineru_input)
        if not z:
            _fail(j, out, MinerUFailed("MinerU 결과 없음", pdf=str(j.mineru_input)), report)
            continue
        sc = loaded[j.slug]
        share = batch_s * len(sc.get("pages", [])) / max(1, total_pages)
        try:
            _mineru_doc(j, z, sc, out, work, options, report, share)
        except PaperparseError as e:
            _fail(j, out, e, report)
        except Exception as e:  # 문서 하나가 나머지를 막지 않게
            _fail(j, out, _internal(e), report)
        _call_done(on_done, j)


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
        on_done=None, **kw) -> list[DocResult]:
    """입력들을 처리한다. kw는 Options 필드(source=, fix=, ocr_mode=, mineru_exe= 또는 exe=, cache=, formats=).
    on_done(DocResult): 문서 하나가 성공하면 바로 부른다(나머지가 도는 동안 out/<slug>를 옮겨도 된다)."""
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
    pending, office = [], []
    for n, j in enumerate(jobs, 1):
        j.meta.update(input=j.input)
        if j.kind in NEW_KINDS:
            j.meta["input_kind"] = j.kind
        if j.kind == "latex":
            run_latex(j, out, work, options, report)
            _call_done(on_done, j)
            continue
        if j.kind == "office":
            j.staged = work / "inputs" / f"{j.slug}{j.src.suffix.lower()}"
            j.staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(j.src, j.staged)
            office.append(j)
            continue
        if j.kind == "image":
            try:
                j.pdf, npages = importer("image")().prepare(j.src, work / "inputs" / f"{j.slug}.pdf")
                report("import", f"{j.slug}: 그림 {npages}쪽을 PDF로 감쌈", level="debug", doc=j.slug)
            except PaperparseError as e:
                _fail(j, out, e, report)
                continue
            pending.append(j)
            continue
        why = None
        if options.source not in ("pdf", "latex") and j.arxiv_id:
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
                _call_done(on_done, j)
                continue
        if j.arxiv_id and (options.source == "latex" or (options.source == "auto" and options.arxiv_latex)):
            report("arxiv", f"{j.slug}: arXiv {j.arxiv_id} LaTeX 원본 시도", doc=j.slug, current=n, total=len(jobs))
            try:
                why = try_arxiv_latex(j, client, out, work, options, report)
            except PaperparseError as e:
                why = e
            except Exception as e:  # noqa: BLE001
                _fail(j, out, _internal(e), report)
                continue
            if why is None:
                report("done", doc=j.slug, current=n, total=len(jobs), result=j.result.to_dict())
                _call_done(on_done, j)
                continue
        if options.source == "latex":
            err = why.to_dict() if why else ArxivUnavailable("arXiv ID가 없다").to_dict()
            _fail(j, out, {**err, "message": "arXiv LaTeX 경로만 허용(--source latex): " + err["message"]}, report)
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
    if office:
        report("mineru", f"MinerU(flash): 문서 {len(office)}개", total=len(office))
        run_pdf_batch(office, out, work, options, report, tier="flash", on_done=on_done)
    if pending:
        report("mineru", f"MinerU: PDF {len(pending)}편", total=len(pending))
        run_pdf_batch(pending, out, work, options, report, on_done=on_done)
    results = [j.result for j in jobs]
    report("finish", level="debug", total=len(results), ok=sum(r.done for r in results))
    return results


def convert_mineru_zip(zip_path: Path, out: Path, *, pdf: Path | None = None, options: Options | None = None,
                       progress: ProgressFn | None = None, slug: str | None = None, input: str | None = None,
                       **kw) -> DocResult:
    """이미 있는 MinerU zip에서 다시 만든다(GPU 없이). pdf가 있으면 글자층 검사와 재처리(fix)에 쓴다.
    input: 처음 받은 입력(서재에서 다시 만들 때 원래 파일 이름을 지킨다. 없으면 pdf 또는 zip 경로)."""
    options = _options(options, kw)
    report = Reporter(progress)
    zip_path, out = Path(zip_path), Path(out)
    if not zip_path.exists():
        raise InputNotFound(f"MinerU zip이 없다: {zip_path}", input=str(zip_path))
    if pdf is not None and not Path(pdf).exists():
        raise InputNotFound(f"PDF가 없다: {pdf}", input=str(pdf))
    pdf = Path(pdf).resolve() if pdf else None
    name = pdf.stem if pdf else zip_path.stem
    job = Job(input or (str(pdf) if pdf else str(zip_path)), pdf, arxiv.id_from_pdf(pdf) if pdf else None,
              slug or slugify(name), kind="mineru_zip")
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
