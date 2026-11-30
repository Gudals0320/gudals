"""작업 하나를 파이프라인으로 돌리고 결과를 서재(<home>/docs/<doc_id>/)에 넣는다.

작업 입력(inputs)은 사전 목록이다.
  {"kind": "pdf", "value": PDF 경로, "name": 보여 줄 이름}
  {"kind": "arxiv", "value": arXiv ID 또는 URL}
  {"kind": "mineru_zip", "value": MinerU zip 경로, "pdf": 원문 PDF 경로(없어도 됨)}  GPU 없이 다시 만든다
  {"kind": "office" | "image" | "latex", "value": 파일(LaTeX는 폴더도) 경로, "name": 보여 줄 이름}
작업 선택(options): formats, source, fix, ocr_mode(pipeline.Options와 같다), fetch_pdf(arXiv 경로의 원문 PDF를 받아 둔다, 기본 참),
network_lookups(참고문헌 DOI를 Crossref로 찾는다: 처리기 사슬 끝에 crossref), watch(감시 폴더가 넣은 작업의 출처, 서재에는 남기지 않음).

문서 폴더: 출력기 결과 + meta.json + source/original.pdf(원문) + source/mineru.zip(MinerU 결과, 다시 만들기용).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .. import arxiv, pipeline
from ..core.registry import detect_input
from ..errors import PaperparseError
from ..util import slugify
from .queue import JobContext
from .store import new_id

PIPELINE_OPTIONS = ("source", "fix", "ocr_mode", "formats", "mineru_exe", "arxiv_latex")
PLAIN_KINDS = ("pdf", "arxiv", "office", "image", "latex")  # pipeline.run이 받는 입력 종류
JOB_OPTIONS = PIPELINE_OPTIONS + ("fetch_pdf", "network_lookups")


def make_options(opts: dict, home: Path) -> pipeline.Options:
    o = pipeline.Options(cache=Path(home) / "cache")
    for k in PIPELINE_OPTIONS:
        if opts.get(k) is not None:
            setattr(o, k, opts[k])
    if isinstance(o.formats, str):
        o.formats = tuple(f.strip() for f in o.formats.split(",") if f.strip())
    o.formats = tuple(o.formats) or pipeline.DEFAULT_FORMATS
    o.fix = bool(o.fix)
    o.arxiv_latex = bool(o.arxiv_latex)
    if o.mineru_exe:
        o.mineru_exe = Path(o.mineru_exe)
    if opts.get("network_lookups"):
        o.processors = with_crossref(o.processors)
    return o.validate()


def with_crossref(processors: dict | None) -> dict:
    """경로마다 처리기 사슬 끝에 crossref(참고문헌 DOI 찾기)를 붙인다."""
    from ..processors import DEFAULT_CHAINS

    base = processors or DEFAULT_CHAINS
    return {route: [p for p in chain if p != "crossref"] + ["crossref"] for route, chain in base.items()}


def _rel(v, base: Path):
    if isinstance(v, (list, tuple)):
        return [_rel(x, base) for x in v]
    try:
        return Path(v).resolve().relative_to(base.resolve()).as_posix()
    except (ValueError, TypeError, OSError):
        return v


def _unique(slug: str, used: set[str]) -> str:
    base, n = slug, 2
    while slug in used:
        slug, n = f"{base}-{n}", n + 1
    used.add(slug)
    return slug


def _add_note(docdir: Path, note: str) -> None:
    """이미 쓴 meta.json·document.json에 알림 한 줄을 더한다."""
    for name in ("meta.json", "document.json"):
        p = docdir / name
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d.setdefault("notes", []).append(note)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1 if name == "meta.json" else None), encoding="utf-8")


NOTES_MARK = ".notes-v1"  # 서재를 한 번 훑어 예전 경고 속 알림을 notes로 옮겼다는 표시


def migrate_notes(store, home: Path) -> int:
    """예전 판이 warnings에 넣은 알림(core.document.NOTE_PREFIXES)을 서재 문서마다 notes로 옮긴다(한 번만).
    meta.json·document.json·paper.md 머리말의 경고 수와 문서 기록의 counts를 고친다. 옮긴 문서 수."""
    import re

    from ..core.document import split_notes

    mark = Path(home) / NOTES_MARK
    if mark.exists():
        return 0
    n = 0
    for rec in store.list_documents(limit=100000):
        d = Path(rec["out_dir"])
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        real, notes = split_notes(meta.get("warnings") or [], meta.get("notes"))
        counts = dict(rec.get("counts") or {}, warnings=len(real), notes=len(notes))
        if len(real) == len(meta.get("warnings") or []):
            if counts != (rec.get("counts") or {}) and rec.get("counts") is not None:
                store.put_document(dict(rec, counts=counts))  # 파일은 이미 옮겼는데 기록 수가 예전 그대로
                n += 1
            continue
        meta.update(warnings=real, notes=notes)
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        dj = d / "document.json"
        if dj.exists():
            try:
                doc = json.loads(dj.read_text(encoding="utf-8"))
                doc["warnings"], doc["notes"] = split_notes(doc.get("warnings") or [], doc.get("notes"))
                dj.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            except (OSError, ValueError):
                pass
        md = d / "paper.md"
        if md.exists():
            text = md.read_text(encoding="utf-8")
            line = f"warnings: {len(real)} (meta.json)\n" if real else ""
            new = re.sub(r"(?m)^warnings: \d+ \(meta\.json\)\n", lambda _m: line, text, count=1)
            if new != text:
                md.write_text(new, encoding="utf-8")
        store.put_document(dict(rec, counts=counts))
        n += 1
    try:
        mark.write_text("notes moved out of warnings\n", encoding="utf-8")
    except OSError:
        pass
    return n


def _store_doc(r: pipeline.DocResult, zip_path: Path | None, out: Path, ctx: JobContext, opts: dict) -> dict:
    """스테이지 폴더(out/<slug>)의 결과를 <home>/docs/<doc_id>로 옮기고 문서 기록을 돌려준다."""
    job, home = ctx.job, ctx.home
    src = out / r.slug
    did = job.get("replace_doc") or new_id("d")
    final = home / "docs" / did
    docjson = src / "document.json"
    dmeta = {}
    if docjson.exists():
        dmeta = json.loads(docjson.read_text(encoding="utf-8")).get("meta", {})
    pdf = Path(dmeta["pdf"]) if dmeta.get("pdf") else None
    if pdf is None and r.input.lower().endswith(".pdf"):
        pdf = Path(r.input)
    if zip_path is None and r.sources.get("mineru_zip"):
        zip_path = Path(r.sources["mineru_zip"])
    if zip_path is None and r.route == "mineru" and pdf is not None:
        zip_path = out / ".work" / "mineru" / f"{pdf.stem}.zip"
    if (pdf is None or not pdf.exists()) and r.arxiv_id and opts.get("fetch_pdf", True):
        ctx.report("source", f"{r.slug}: arXiv 원문 PDF 받는 중", doc=r.slug)
        try:
            pdf = arxiv.Client(home / "cache").pdf(r.arxiv_id)
        except Exception as e:  # noqa: BLE001  원문이 없어도 결과는 쓴다(원문 보기만 없다): 알림
            r.notes.append(f"arXiv 원문 PDF를 받지 못했다: {e}")
            _add_note(src, r.notes[-1])
            pdf = None
    sdir = src / "source"
    sdir.mkdir(parents=True, exist_ok=True)
    source: dict = {"input": r.input, "arxiv_id": r.arxiv_id, "pdf": None, "mineru_zip": None}
    if r.input_kind in ("office", "image", "latex"):
        source["input_kind"] = r.input_kind
        orig = Path(r.sources.get("original") or "")
        if orig.is_file():  # 받은 파일 사본(처음부터 다시 돌리기용). LaTeX 폴더는 남기지 않는다
            low = orig.name.lower()
            suf = next((s for s in (".tar.gz",) if low.endswith(s)), orig.suffix.lower())
            shutil.copy2(orig, sdir / f"original{suf}")
            source["original"] = f"source/original{suf}"
    if pdf is not None and pdf.exists():
        shutil.copy2(pdf, sdir / "original.pdf")
        source["pdf"] = "source/original.pdf"
    if zip_path is not None and zip_path.exists():
        shutil.copy2(zip_path, sdir / "mineru.zip")
        source["mineru_zip"] = "source/mineru.zip"
    if docjson.exists() and source["mineru_zip"]:  # 그림 자산이 지워질 스테이지 zip을 가리키지 않게
        d = json.loads(docjson.read_text(encoding="utf-8"))
        for a in d.get("assets", []):
            if a.get("member") is not None and a.get("path"):
                a["path"] = str(final / "source" / "mineru.zip")
        docjson.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    outputs = {k: _rel(v, src) for k, v in r.outputs.items()}
    if final.exists() and not source.get("original"):  # 다시 만들기: 앞 문서가 남긴 원본 사본을 이어받는다
        for old in sorted((final / "source").glob("original.*")):
            if old.name == "original.pdf":
                continue
            shutil.copy2(old, sdir / old.name)
            source["original"] = f"source/{old.name}"
            try:
                source["input_kind"] = detect_input(str(sdir / old.name)).kind
            except PaperparseError:
                pass
            break
    if final.exists():
        shutil.rmtree(final)
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(final))
    return {
        "id": did, "slug": r.slug, "title": dmeta.get("title") or r.slug, "route": r.route, "pages": r.pages,
        "tokens": r.tokens, "out_dir": str(final), "source_input": r.input, "job_id": job["id"], "source": source,
        "outputs": outputs, "options": {k: opts.get(k) for k in JOB_OPTIONS if opts.get(k) is not None},
        "counts": {"issues": len(r.issues), "fixes": len(r.fixes), "warnings": len(r.warnings), "notes": len(r.notes)},
    }


def run_job(job: dict, ctx: JobContext) -> dict:
    opts = dict(job.get("options") or {})
    options = make_options(opts, ctx.home)
    stage = ctx.workdir
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    out = stage / "out"
    out.mkdir(parents=True, exist_ok=True)
    inputs = job["inputs"]
    pairs: list[tuple[pipeline.DocResult, Path | None]] = []
    plain = [i for i in inputs if i["kind"] in PLAIN_KINDS]
    stored = ctx.data.setdefault("documents", [])
    early: dict[str, dict] = {}  # slug → 문서 기록(끝나는 대로 서재에 넣은 것)

    def on_done(r: pipeline.DocResult) -> None:
        """묶음의 다른 문서(MinerU 등)를 기다리지 않고 끝난 문서를 바로 서재에 넣는다."""
        if job.get("replace_doc") or ctx.publish is None:
            return
        ctx.report("source", f"{r.slug}: 서재에 넣는 중", level="debug", doc=r.slug)
        rec = _store_doc(r, None, out, ctx, opts)
        early[r.slug] = rec
        stored.append(rec)
        ctx.publish(rec)

    if plain:
        pairs += [(r, None) for r in pipeline.run([i["value"] for i in plain], out, options, progress=ctx.emit,
                                                  on_done=on_done)]
    used = {r.slug for r, _ in pairs}
    for z in (i for i in inputs if i["kind"] == "mineru_zip"):
        name = z.get("name") or Path(z.get("pdf") or z["value"]).stem
        slug = _unique(slugify(Path(name).stem), used)
        r = pipeline.convert_mineru_zip(z["value"], out, pdf=z.get("pdf"), options=options, progress=ctx.emit,
                                        slug=slug, input=z.get("input"))
        pairs.append((r, Path(z["value"])))
    docs: list[dict] = []
    ctx.data["partial"] = {"docs": docs}
    for r, zp in pairs:
        row = {"slug": r.slug, "input": r.input, "status": r.status, "route": r.route, "pages": r.pages}
        if r.status != "ok":
            row["error"] = r.error
            docs.append(row)
            continue
        rec = early.get(r.slug)
        if rec is None:
            ctx.report("source", f"{r.slug}: 서재에 넣는 중", level="debug", doc=r.slug)
            rec = _store_doc(r, zp, out, ctx, opts)
            stored.append(rec)
        row.update(doc_id=rec["id"], title=rec["title"], tokens=r.tokens, counts=rec["counts"])
        docs.append(row)
    ok = [d for d in docs if d["status"] == "ok"]
    bad = [d for d in docs if d["status"] != "ok"]
    error = None
    if bad:
        first = bad[0].get("error") or {"code": "internal_error", "message": "알 수 없는 실패"}
        error = first if not ok else {"code": "partial", "message": f"{len(bad)}편 실패: {first.get('message', '')}",
                                      "detail": {"first": first}}
    if not bad:
        shutil.rmtree(stage, ignore_errors=True)
    return {"status": "done" if ok else "failed", "error": error, "docs": docs}
