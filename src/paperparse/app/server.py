"""로컬 웹앱 서버(FastAPI + uvicorn). 명령: paperparse serve [--host 127.0.0.1] [--port 8765] [--open]

API는 모두 JSON이고, 오류는 {"ok": false, "error": {"code", "message", "detail"?}}와 4xx 상태 번호다.
기본은 이 컴퓨터(127.0.0.1)에서만 열린다. Host 머리글이 localhost가 아니거나, 다른 사이트에서 보낸 POST/DELETE는 막는다.

  GET  /api                         끝점 목록
  GET  /api/health                  판, MinerU·pandoc 찾음, GPU 잠금, 대기열 수
  GET  /api/formats                 출력 형식(출력기 등록부)
  GET  /api/inputs                  받는 입력(입력기 등록부: 종류, 확장자, 설명, 도구 유무)과 파일 고르기 accept 목록
  POST /api/jobs                    작업 넣기: multipart(files=PDF·MinerU zip·DOCX·PPTX·XLSX·그림·LaTeX(.tex, zip, tar.gz) 여러 개, arxiv=ID/URL 줄마다,
                                    formats, source, fix, ocr_mode) 또는 JSON {"inputs": [...], "options": {...}, "replace_doc"?}
  GET  /api/jobs[?status=&limit=]   작업 목록      GET /api/jobs/{id}   작업 하나
  GET  /api/jobs/{id}/events        진행 알림(SSE: job, progress, end)
  POST /api/jobs/{id}/cancel        취소           POST /api/jobs/{id}/rerun   같은 입력으로 다시
  DELETE /api/jobs/{id}             끝난 작업을 목록에서 지운다
  GET  /api/docs                    서재(문서 목록)  GET /api/docs/{id}   문서 정보 + meta.json + document.json
  GET  /api/docs/{id}/files/{path}  출력 파일      GET /api/docs/{id}/zip  출력 묶음   GET /api/docs/{id}/pdf  원문
  POST /api/docs/{id}/rerun         다시 만들기(기본: 남겨 둔 MinerU zip으로, GPU 없이)  DELETE /api/docs/{id}
  GET/PUT /api/settings             설정(JSON)     POST /api/shutdown  서버 끄기(이 컴퓨터에서만)
  서재 검색·인용·감시 폴더: app/library_api.py(/api/search, /api/docs/{id}/citations, /api/graph, /api/watch …)
  설정 network_lookups(참고문헌 DOI를 Crossref로 찾기, 기본 켬. 환경 변수 PAPERPARSE_OFFLINE=1이면 기본 끔)
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import mimetypes
import os
import platform
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, gpu, mineru, pipeline
from ..arxiv import parse_id
from ..core.registry import exporter_info
from .. import texsource
from ..core.registry import IMAGE_EXTS, OFFICE_EXTS, TEX_EXTS, detect_input, exporter_info, importer_info, input_extensions, names
from ..errors import InputNotFound, PaperparseError, UnsupportedInput
from ..home import home as default_home
from ..jobs.queue import STAGE_LABELS, JobQueue
from ..jobs.runner import make_options
from ..jobs.store import FINAL, Store, new_id, now

WEB = Path(__file__).parent / "web"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
API_OPTIONS = ("formats", "source", "fix", "ocr_mode", "fetch_pdf", "network_lookups", "arxiv_latex")
FILE_KINDS = ("pdf", "mineru_zip", "office", "image", "latex")  # 파일로 받는 입력 종류
MAX_UPLOAD = 512 * 1024 * 1024


for ext, mt in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"), (".md", "text/markdown"),
                (".json", "application/json"), (".svg", "image/svg+xml"), (".woff2", "font/woff2"),
                (".woff", "font/woff"), (".ttf", "font/ttf"), (".wasm", "application/wasm"), (".bib", "text/plain"),
                (".tex", "text/plain"), (".typ", "text/plain")):
    mimetypes.add_type(mt, ext)  # Windows 레지스트리의 잘못된 값(.js → text/plain)을 덮는다


class ApiError(Exception):
    def __init__(self, http_status: int, code: str, message: str, **detail):
        super().__init__(message)
        self.status, self.code, self.message, self.detail = http_status, code, message, detail

    def to_dict(self) -> dict:
        d = {"code": self.code, "message": self.message}
        if self.detail:
            d["detail"] = self.detail
        return d


def _error(status: int, err: dict) -> JSONResponse:
    return JSONResponse({"ok": False, "error": err}, status_code=status)


def _media(path: Path) -> str:
    mt = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return mt + "; charset=utf-8" if mt.startswith("text/") or mt == "application/json" else mt


def _bool(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on", "y")


def safe_name(name: str, default: str = "file") -> str:
    name = Path(str(name).replace("\\", "/")).name
    stem, suf = os.path.splitext(name)
    stem = re.sub(r"[^\w.\-]+", "_", stem, flags=re.UNICODE).strip("._") or default
    suf = re.sub(r"[^\w.]", "", suf.lower())
    return stem[:150] + suf


def _host(request: Request) -> str:
    h = (request.headers.get("host") or "").strip()
    if h.startswith("["):
        return h[1:h.find("]")]
    return h.split(":")[0].lower()


def tool_state() -> dict:
    exe = mineru.default_exe()
    found = exe.exists() or bool(shutil.which(str(exe)))
    pandoc = shutil.which("pandoc")
    return {"mineru": {"path": str(exe), "found": found}, "pandoc": {"path": pandoc, "found": bool(pandoc)}}


FORMAT_ORDER = ("markdown", "document_json", "latex", "typst", "html", "docx", "json_chunks", "assets", "bibtex")


def formats() -> list[dict]:
    """출력기 등록부(exporter_info): label, extensions, description, when, tools, available, missing_tools, options."""
    out = []
    for e in exporter_info():
        e = dict(e)
        e["options"] = {k: v for k, v in (e.get("options") or {}).items() if "callable" not in str(v.get("type"))}
        e["extension"] = e["extensions"][0] if e["extensions"] else None
        e["default"] = e["name"] in pipeline.DEFAULT_FORMATS
        out.append(e)
    rank = {n: i for i, n in enumerate(FORMAT_ORDER)}
    return sorted(out, key=lambda e: (rank.get(e["name"], len(rank)), e["name"]))


def offline_default() -> bool:
    return os.environ.get("PAPERPARSE_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on")


def create_app(home: Path | None = None, *, runner=None, start_worker: bool = True,
               allow_remote: bool = False, watch_interval: float = 3.0, watch_settle: float = 2.0) -> FastAPI:
    from ..library import LibraryIndex
    from ..watch import WatchService
    from .library_api import mount as mount_library

    home = Path(home or default_home()).resolve()
    for sub in ("uploads", "docs", "jobs", "cache"):
        (home / sub).mkdir(parents=True, exist_ok=True)
    store = Store(home / "paperparse.sqlite")
    try:
        from ..jobs.runner import migrate_notes

        migrate_notes(store, home)  # 예전 판이 경고로 적은 알림을 notes로(한 번만)
    except Exception:  # noqa: BLE001  옮기지 못해도 서버는 뜬다
        traceback.print_exc()
    queue = JobQueue(store, home, runner)
    index = LibraryIndex(home / "library.sqlite")
    started = now()

    def lookups_enabled() -> bool:
        v = store.settings().get("network_lookups")
        return (not offline_default()) if v is None else bool(v)

    watch = WatchService(home, store, queue, interval=watch_interval, settle=watch_settle,
                         lookups_default=lookups_enabled)
    queue.listeners.append(lambda kind, data: index.index_record(data) if kind == "document" else None)
    queue.listeners.append(watch.on_queue_event)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            app.state.index_sync = index.sync(store.list_documents())  # 예전 문서도 색인(바뀐 것만)
        except Exception as e:  # noqa: BLE001
            app.state.index_sync = {"error": f"{type(e).__name__}: {e}"}
        if start_worker:
            queue.start()
            watch.start()
        yield
        watch.stop()
        queue.stop()
        watch.close()
        index.close()
        store.close()

    app = FastAPI(title="paperparse", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.state.home, app.state.store, app.state.queue, app.state.server = home, store, queue, None
    app.state.index, app.state.watch = index, watch
    app.state.shutdown_requested = False

    # 오류와 지킴 ------------------------------------------------------------
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError):
        return _error(e.status, e.to_dict())

    @app.exception_handler(PaperparseError)
    async def _pp_error(request: Request, e: PaperparseError):
        return _error(404 if isinstance(e, InputNotFound) else 400, e.to_dict())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not allow_remote and _host(request) not in LOCAL_HOSTS:
            return _error(403, {"code": "forbidden_host", "message": "이 앱은 이 컴퓨터(localhost)에서만 연다"})
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin, site = request.headers.get("origin"), request.headers.get("sec-fetch-site")
            if site == "cross-site" or (origin and origin != "null" and urlsplit(origin).netloc != request.headers.get("host")):
                return _error(403, {"code": "cross_origin", "message": "다른 사이트에서 보낸 요청은 받지 않는다"})
        resp = await call_next(request)
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/static/") and "/vendor/" not in request.url.path:
            resp.headers.setdefault("Cache-Control", "no-cache")  # 앱 파일은 매번 확인(바뀐 판을 바로 쓰게)
        return resp

    # 도움 ------------------------------------------------------------------
    def job_or_404(jid: str) -> dict:
        job = store.get_job(jid)
        if job is None:
            raise ApiError(404, "job_not_found", f"작업이 없다: {jid}", job=jid)
        if queue.is_cancelling(jid):
            job["cancel_requested"] = True
        return job

    def doc_or_404(did: str) -> dict:
        doc = store.get_document(did)
        if doc is None:
            raise ApiError(404, "doc_not_found", f"문서가 없다: {did}", doc=did)
        return doc

    def doc_dir(doc: dict) -> Path:
        return Path(doc["out_dir"])

    def parse_options(raw: dict) -> dict:
        unknown = sorted(set(raw) - set(API_OPTIONS))
        if unknown:
            raise ApiError(400, "invalid_option", f"알 수 없는 선택: {', '.join(unknown)}", options=unknown)
        o: dict = {}
        if raw.get("formats") not in (None, "", []):
            f = raw["formats"]
            o["formats"] = [x.strip() for x in (f.split(",") if isinstance(f, str) else f) if str(x).strip()]
        for k in ("source", "ocr_mode"):
            if raw.get(k) not in (None, ""):
                o[k] = str(raw[k])
        for k in ("fix", "fetch_pdf", "network_lookups", "arxiv_latex"):
            if raw.get(k) not in (None, ""):
                o[k] = _bool(raw[k])
        make_options(o, home)  # 검사만(InvalidOption, UnknownComponent → 400)
        return o

    def json_inputs(items: list) -> list[dict]:
        out = []
        for it in items:
            if isinstance(it, str):
                it = {"value": it}
            if not isinstance(it, dict) or not it.get("value"):
                raise ApiError(400, "unsupported_input", f"입력 꼴이 잘못됐다: {it!r}")
            kind, value = it.get("kind"), str(it["value"])
            if kind in (None, "arxiv") and not Path(value).exists():
                aid = parse_id(value)
                if aid:
                    out.append({"kind": "arxiv", "value": aid, "name": aid})
                    continue
                if kind == "arxiv":
                    raise UnsupportedInput(f"arXiv ID/URL이 아니다: {value}", input=value)
            p = Path(value)
            if not p.exists():
                raise InputNotFound(f"입력 파일이 없다: {value}", input=value)
            if kind is None:
                kind = detect_input(value).kind  # 입력 종류를 모르면 등록부가 판별(UnsupportedInput → 400)
                if kind == "pdf_dir":
                    raise UnsupportedInput(f"폴더는 LaTeX 원본 폴더만 받는다(PDF는 파일로): {value}", input=value)
            if kind in ("office", "image", "latex"):
                got = detect_input(value).kind
                if got != kind:
                    raise UnsupportedInput(f"{kind} 입력이 아니다({got}): {value}", input=value, kind=kind)
                out.append({"kind": kind, "value": str(p.resolve()), "name": it.get("name") or p.name})
            elif kind == "pdf":
                if p.suffix.lower() != ".pdf" or not p.is_file():
                    raise UnsupportedInput(f"PDF 파일이 아니다: {value}", input=value)
                out.append({"kind": "pdf", "value": str(p.resolve()), "name": it.get("name") or p.name})
            elif kind == "mineru_zip":
                _check_zip(p, value)
                pdf = it.get("pdf")
                if pdf and not Path(pdf).exists():
                    raise InputNotFound(f"PDF가 없다: {pdf}", input=pdf)
                out.append({"kind": "mineru_zip", "value": str(p.resolve()), "name": it.get("name") or p.stem,
                            "pdf": str(Path(pdf).resolve()) if pdf else None})
            else:
                raise ApiError(400, "unsupported_input", f"입력 종류는 pdf|arxiv|mineru_zip|office|image|latex: {kind}",
                               kind=kind)
        return out

    async def form_inputs(form) -> tuple[list[dict], dict]:
        files = [f for f in form.getlist("files") if getattr(f, "filename", None)]
        arx = " ".join(str(v) for v in form.getlist("arxiv"))
        raw_opts = {k: form.get(k) for k in API_OPTIONS if form.get(k) is not None}
        opts = parse_options(raw_opts)
        inputs: list[dict] = []
        updir = home / "uploads" / new_id("u")
        saved: list[Path] = []
        kinds: dict[Path, str] = {}
        try:
            for f in files:
                name = safe_name(f.filename)
                base, n = Path(name), 2
                while (updir / name).exists():
                    name, n = f"{base.stem}-{n}{base.suffix}", n + 1
                updir.mkdir(parents=True, exist_ok=True)
                dest = updir / name
                size = 0
                with open(dest, "wb") as fh:
                    while chunk := await f.read(1 << 20):
                        size += len(chunk)
                        if size > MAX_UPLOAD:
                            raise ApiError(413, "upload_too_large", f"파일이 너무 크다(512MB 넘음): {f.filename}")
                        fh.write(chunk)
                saved.append(dest)
                kinds[dest] = _check_upload(dest, f.filename)
            pdfs = {p.stem: p for p in saved if p.suffix.lower() == ".pdf"}
            paired = set()
            for p in saved:
                if kinds[p] in ("office", "image", "latex"):
                    inputs.append({"kind": kinds[p], "value": str(p), "name": p.name})
                elif kinds[p] == "mineru_zip":  # 같은 이름의 PDF를 함께 올리면 원문으로 짝짓는다
                    pdf = pdfs.get(p.stem)
                    if pdf:
                        paired.add(pdf)
                    inputs.append({"kind": "mineru_zip", "value": str(p), "name": p.stem,
                                   "pdf": str(pdf) if pdf else None})
            inputs[:0] = [{"kind": "pdf", "value": str(p), "name": p.name} for p in saved
                          if p.suffix.lower() == ".pdf" and p not in paired]
            for tok in re.split(r"[\s,]+", arx.strip()):
                if not tok:
                    continue
                aid = parse_id(tok)
                if not aid:
                    raise ApiError(400, "unsupported_input", f"arXiv ID/URL이 아니다: {tok}", input=tok)
                inputs.append({"kind": "arxiv", "value": aid, "name": aid})
        except BaseException:
            import gc

            gc.collect()  # 열다 실패한 PDF의 손잡이를 놓게(Windows는 열린 파일을 못 지운다)
            shutil.rmtree(updir, ignore_errors=True)
            raise
        return inputs, opts

    def _check_upload(path: Path, original: str) -> str:
        """올린 파일의 내용을 확인하고 입력 종류를 돌려준다(pdf, mineru_zip, office, image, latex)."""
        suf = path.suffix.lower()
        if suf == ".pdf":
            with open(path, "rb") as fh:
                head = fh.read(1024)
            if b"%PDF" not in head:
                raise ApiError(400, "unsupported_input", f"PDF 파일이 아니다(내용이 PDF가 아님): {original}", input=original)
            try:
                import pymupdf

                with pymupdf.open(path) as d:
                    if d.page_count < 1:
                        raise ValueError("쪽이 없다")
            except ApiError:
                raise
            except Exception:  # noqa: BLE001
                bad = True
            else:
                bad = False
            if bad:
                raise ApiError(400, "unsupported_input", f"PDF를 열 수 없다(깨진 파일이거나 PDF가 아님): {original}",
                               input=original)
            return "pdf"
        if suf == ".zip":
            if texsource.is_latex_zip(path):
                return "latex"
            _check_zip(path, original)
            return "mineru_zip"
        if suf in OFFICE_EXTS:
            try:
                with zipfile.ZipFile(path) as zf:
                    ok = "[Content_Types].xml" in zf.namelist()
            except zipfile.BadZipFile:
                ok = False
            if not ok:
                raise ApiError(400, "unsupported_input", f"Office 파일이 아니다(깨졌거나 옛 형식): {original}", input=original)
            return "office"
        if suf in IMAGE_EXTS:
            with open(path, "rb") as fh:
                head = fh.read(16)
            sigs = (b"\x89PNG", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"BM", b"GIF8")
            if not (head.startswith(sigs) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
                raise ApiError(400, "unsupported_input", f"그림 파일이 아니다(내용이 맞지 않음): {original}", input=original)
            return "image"
        if suf in TEX_EXTS:
            return "latex"
        if texsource.archive_name(path.name):
            if texsource.is_latex_archive(path):
                return "latex"
            raise ApiError(400, "unsupported_input", f"LaTeX가 든 묶음이 아니다: {original}", input=original)
        raise ApiError(400, "unsupported_input",
                       f"올릴 수 없는 파일 형식: {original} (받는 것: {', '.join(input_extensions())})", input=original)

    def _check_zip(path: Path, original: str) -> None:
        try:
            with zipfile.ZipFile(path) as zf:
                ok = "structured_content.json" in zf.namelist()
        except zipfile.BadZipFile:
            ok = False
        if not ok:
            raise ApiError(400, "unsupported_input",
                           f"MinerU 결과 zip이 아니다(structured_content.json 없음): {original}", input=original)

    def inputs_exist(job: dict) -> list[str]:
        miss = []
        for i in job["inputs"]:
            if i["kind"] != "arxiv" and not Path(i["value"]).exists():
                miss.append(i.get("name") or i["value"])
        return miss

    # 끝점 ------------------------------------------------------------------
    @app.get("/api")
    def api_index():
        return {"name": "paperparse", "version": __version__,
                "endpoints": [f"{','.join(sorted(r.methods - {'HEAD'}))} {r.path}" for r in app.routes
                              if getattr(r, "path", "").startswith("/api") and getattr(r, "methods", None)]}

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__, "python": platform.python_version(), "pid": os.getpid(),
                "home": str(home), "started": started, **tool_state(), "gpu": gpu.state(home),
                "queue": store.counts(), "current_job": queue.current, "stage_labels": STAGE_LABELS,
                "network_lookups": lookups_enabled(), "watch": {"running": watch.running, "folders": len(watch.folders())},
                "index": index.stats()}

    @app.get("/api/formats")
    def api_formats():
        return {"formats": formats(), "default": list(pipeline.DEFAULT_FORMATS)}

    @app.get("/api/inputs")
    def inputs_info():
        """입력기 등록부. accept는 파일 고르기 창에 쓰는 확장자 목록."""
        return {"importers": importer_info(), "accept": input_extensions(),
                "kinds": {"pdf": "PDF", "arxiv": "arXiv", "mineru_zip": "MinerU zip", "office": "Office 문서",
                          "image": "그림", "latex": "LaTeX 원본"}}

    @app.post("/api/jobs", status_code=201)
    async def create_job(request: Request):
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("application/json"):
            try:
                body = await request.json()
            except ValueError:
                raise ApiError(400, "bad_request", "JSON을 읽을 수 없다") from None
            inputs = json_inputs(body.get("inputs") or [])
            opts = parse_options(body.get("options") or {})
            replace = body.get("replace_doc")  # 이 문서를 새 결과로 바꾼다(parse-cli --force)
            if replace is not None:
                doc_or_404(str(replace))
                if len(inputs) != 1:
                    raise ApiError(400, "invalid_option", "replace_doc은 입력 하나와 함께 쓴다", option="replace_doc")
                kw = {"replace_doc": str(replace)}
            else:
                kw = {}
        else:
            form = await request.form()
            inputs, opts = await form_inputs(form)
            kw = {}
        if not inputs:
            raise ApiError(400, "no_input", "PDF 파일이나 arXiv ID를 하나 이상 넣어 주세요")
        if "network_lookups" not in opts and lookups_enabled():
            opts["network_lookups"] = True
        return queue.submit(inputs, opts, **kw)

    @app.get("/api/jobs")
    def list_jobs(status: str | None = None, limit: int = 200):
        jobs = store.list_jobs(status=status, limit=limit)
        for j in jobs:
            if queue.is_cancelling(j["id"]):
                j["cancel_requested"] = True
        return {"jobs": jobs, "counts": store.counts()}

    @app.get("/api/jobs/{jid}")
    def get_job(jid: str):
        return job_or_404(jid)

    @app.post("/api/jobs/{jid}/cancel")
    def cancel_job(jid: str):
        job = job_or_404(jid)
        if job["status"] in FINAL:
            raise ApiError(409, "job_finished", f"이미 끝난 작업이다({job['status']})", status=job["status"])
        return queue.cancel(jid)

    @app.post("/api/jobs/{jid}/rerun", status_code=201)
    def rerun_job(jid: str):
        job = job_or_404(jid)
        if job["status"] not in FINAL:
            raise ApiError(409, "job_active", "아직 끝나지 않은 작업이다", status=job["status"])
        miss = inputs_exist(job)
        if miss:
            raise ApiError(409, "input_missing", f"입력 파일이 없어 다시 돌릴 수 없다: {', '.join(miss)}", missing=miss)
        return queue.rerun(jid)

    @app.delete("/api/jobs/{jid}")
    def delete_job(jid: str):
        job = job_or_404(jid)
        if job["status"] not in FINAL:
            raise ApiError(409, "job_active", "끝나지 않은 작업은 지울 수 없다(먼저 취소)", status=job["status"])
        store.delete_job(jid)
        return {"ok": True, "deleted": jid}

    @app.get("/api/jobs/{jid}/events")
    async def job_events(jid: str, request: Request, since: int = 0):
        job = job_or_404(jid)
        last = request.headers.get("last-event-id", "")
        seq = int(last) + 1 if last.isdigit() else since

        def sse(kind: str, data: dict, eid: int | None = None) -> str:
            head = f"id: {eid}\n" if eid is not None else ""
            return f"{head}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        async def gen():
            nonlocal seq
            yield "retry: 2000\n\n" + sse("job", job)
            idle = 0.0
            while True:
                evs, closed = queue.events_since(jid, seq)
                ended = False
                for ev in evs:
                    seq = ev["seq"] + 1
                    ended = ended or ev.get("type") == "end"
                    yield sse(ev.get("type", "progress"), ev, ev["seq"])
                if closed:
                    if not ended:
                        final = store.get_job(jid) or job
                        yield sse("end", {"type": "end", "stage": "end", "job": final, "progress": final.get("progress")})
                    return
                if await request.is_disconnected():
                    return
                await asyncio.sleep(0.2)
                idle += 0.2
                if idle >= 15:
                    idle = 0.0
                    yield ": ping\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/docs")
    def list_docs(limit: int = 1000, q: str | None = None, route: str | None = None, sort: str = "created",
                  order: str | None = None):
        docs = store.list_documents(limit=limit)
        if q:  # 제목·slug 거르기(본문은 /api/search)
            ql = q.lower()
            docs = [d for d in docs if ql in (d.get("title") or "").lower() or ql in d["slug"].lower()]
        if route:
            docs = [d for d in docs if d.get("route") in route.split(",")]
        keys = {"created": lambda d: d.get("created") or "", "updated": lambda d: d.get("updated") or d.get("created") or "",
                "title": lambda d: (d.get("title") or d["slug"]).lower(), "route": lambda d: d.get("route") or "",
                "tokens": lambda d: (d.get("tokens") or {}).get("paper") or 0, "pages": lambda d: d.get("pages") or 0}
        if sort not in keys:
            raise ApiError(400, "invalid_option", f"sort는 {'|'.join(keys)}", option="sort")
        desc = (order or ("asc" if sort in ("title", "route") else "desc")) == "desc"
        docs.sort(key=keys[sort], reverse=desc)
        return {"docs": docs, "search": {"fulltext": True, "endpoint": "/api/search"}}

    @app.get("/api/docs/{did}")
    def get_doc(did: str, document: bool = True):
        doc = doc_or_404(did)
        d = doc_dir(doc)
        meta = _read_json(d / "meta.json")
        files = sorted(({"path": p.relative_to(d).as_posix(), "size": p.stat().st_size} for p in d.rglob("*")
                        if p.is_file()), key=lambda f: (f["path"].count("/"), f["path"]))
        out = {"doc": doc, "meta": meta, "files": files, "has_pdf": (d / "source" / "original.pdf").exists()}
        if document:
            out["document"] = _read_json(d / "document.json")
        return out

    @app.get("/api/docs/{did}/files/{path:path}")
    def doc_file(did: str, path: str):
        d = doc_dir(doc_or_404(did)).resolve()
        p = (d / path).resolve()
        if not p.is_relative_to(d) or not p.is_file():
            raise ApiError(404, "file_not_found", f"파일이 없다: {path}", path=path)
        return FileResponse(p, media_type=_media(p))

    @app.get("/api/docs/{did}/zip")
    def doc_zip(did: str, source: bool = False):
        doc = doc_or_404(did)
        d = doc_dir(doc)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(d.rglob("*")):
                rel = p.relative_to(d).as_posix()
                if p.is_file() and (source or not rel.startswith("source/")):
                    zf.write(p, f"{doc['slug']}/{rel}")
        name = f"{doc['slug']}.zip"
        return Response(buf.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename=\"{safe_name(name)}\"; filename*=UTF-8''{quote(name)}"})

    @app.get("/api/docs/{did}/pdf")
    def doc_pdf(did: str):
        p = doc_dir(doc_or_404(did)) / "source" / "original.pdf"
        if not p.exists():
            raise ApiError(404, "no_pdf", "이 문서에는 원문 PDF가 없다")
        return FileResponse(p, media_type="application/pdf")

    @app.post("/api/docs/{did}/rerun", status_code=201)
    async def rerun_doc(did: str, request: Request):
        doc = doc_or_404(did)
        body = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            try:
                body = await request.json() or {}
            except ValueError:
                body = {}
        d = doc_dir(doc)
        src = doc.get("source") or {}
        opts = {**{k: v for k, v in (doc.get("options") or {}).items() if k in API_OPTIONS},
                **parse_options(body.get("options") or {})}
        zp, pdf = d / "source" / "mineru.zip", d / "source" / "original.pdf"
        mode = body.get("from") or ("mineru_zip" if zp.exists() else "input")
        if mode == "mineru_zip":
            if not zp.exists():
                raise ApiError(409, "no_mineru_zip", "남겨 둔 MinerU 결과가 없다(arXiv 경로 문서)")
            inputs = [{"kind": "mineru_zip", "value": str(zp), "name": doc["slug"],
                       "pdf": str(pdf) if pdf.exists() else None, "input": doc.get("source_input")}]
        elif mode == "input":
            if src.get("arxiv_id") and opts.get("source") != "pdf" and (doc.get("route") == "arxiv-html" or not pdf.exists()):
                inputs = [{"kind": "arxiv", "value": src["arxiv_id"], "name": src["arxiv_id"]}]
            elif src.get("original") and src.get("input_kind") and (d / src["original"]).is_file():
                orig = d / src["original"]
                updir = home / "uploads" / new_id("u")
                updir.mkdir(parents=True)
                copy = updir / (safe_name(doc["slug"]) + orig.name[len("original"):])
                shutil.copy2(orig, copy)
                inputs = [{"kind": src["input_kind"], "value": str(copy), "name": copy.name}]
            elif pdf.exists():
                updir = home / "uploads" / new_id("u")
                updir.mkdir(parents=True)
                copy = updir / f"{safe_name(doc['slug'])}.pdf"
                shutil.copy2(pdf, copy)
                inputs = [{"kind": "pdf", "value": str(copy), "name": copy.name}]
            else:
                raise ApiError(409, "input_missing", "원문이 남아 있지 않아 처음부터 다시 돌릴 수 없다")
        else:
            raise ApiError(400, "invalid_option", "from은 mineru_zip|input", option="from")
        return queue.submit(inputs, opts, replace_doc=did)

    @app.delete("/api/docs/{did}")
    def delete_doc(did: str):
        doc = doc_or_404(did)
        active = [j for j in store.list_jobs(status="queued,running") if j.get("replace_doc") == did]
        if active:
            raise ApiError(409, "doc_busy", "이 문서를 다시 만드는 작업이 있다(먼저 취소)", job=active[0]["id"])
        shutil.rmtree(doc_dir(doc), ignore_errors=True)
        store.delete_document(did)
        index.remove(did)
        watch.db.set_library(did, None)
        return {"ok": True, "deleted": did}

    @app.get("/api/settings")
    def get_settings():
        return {"settings": store.settings()}

    @app.put("/api/settings")
    async def put_settings(request: Request):
        try:
            body = await request.json()
        except ValueError:
            raise ApiError(400, "bad_request", "JSON을 읽을 수 없다") from None
        if not isinstance(body, dict):
            raise ApiError(400, "bad_request", "설정은 JSON 사전이다")
        return {"settings": store.set_settings(body)}

    @app.post("/api/shutdown")
    def shutdown(request: Request):
        client = request.client.host if request.client else ""
        if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise ApiError(403, "forbidden", "서버는 이 컴퓨터에서만 끌 수 있다")
        app.state.shutdown_requested = True
        srv = app.state.server
        if srv is not None:
            threading.Timer(0.3, lambda: setattr(srv, "should_exit", True)).start()
        return {"ok": True, "message": "서버를 끈다"}

    mount_library(app, store=store, queue=queue, index=index, watch=watch, lookups_enabled=lookups_enabled,
                  ApiError=ApiError)

    # 화면 ------------------------------------------------------------------
    @app.get("/", include_in_schema=False)
    def index_page():
        return FileResponse(WEB / "index.html", media_type="text/html; charset=utf-8",
                            headers={"Cache-Control": "no-cache"})

    if WEB.exists():
        app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _alive(url: str) -> dict | None:
    try:
        with urllib.request.urlopen(url + "api/health", timeout=1.5) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="paperparse serve", description="paperparse 로컬 웹앱 서버")
    ap.add_argument("--host", default="127.0.0.1", help="기본 127.0.0.1(이 컴퓨터에서만)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="브라우저를 연다")
    ap.add_argument("--home", type=Path, help="데이터 폴더(기본: PAPERPARSE_HOME 또는 <저장소>/library)")
    ap.add_argument("--allow-remote", action="store_true", help="localhost가 아닌 주소로도 받는다(조심)")
    a = ap.parse_args(argv)
    if a.host not in ("127.0.0.1", "localhost", "::1") and not a.allow_remote:
        ap.error("다른 컴퓨터에 열려면 --allow-remote를 함께 쓴다")
    if a.home:
        os.environ["PAPERPARSE_HOME"] = str(a.home.resolve())  # GPU 잠금도 같은 홈을 쓴다
    show = "127.0.0.1" if a.host in ("0.0.0.0", "::") else a.host
    url = f"http://{show}:{a.port}/"
    h = _alive(url)
    if h:
        print(f"이미 실행 중: {url} (pid {h.get('pid')})")
        if a.open:
            webbrowser.open(url)
        return 0
    import uvicorn

    app = create_app(a.home, allow_remote=a.allow_remote)
    server = uvicorn.Server(uvicorn.Config(app, host=a.host, port=a.port, log_level="warning", access_log=False))
    app.state.server = server
    if a.open:
        def opener():
            for _ in range(100):
                if server.started:
                    webbrowser.open(url)
                    return
                time.sleep(0.1)
        threading.Thread(target=opener, daemon=True).start()
    print(f"paperparse 앱: {url}  (데이터: {app.state.home})  멈추기: Ctrl+C 또는 화면의 '끄기'", flush=True)
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
