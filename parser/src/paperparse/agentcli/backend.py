"""Where parse-cli does the work, and the convert-if-needed step shared by 'read' and 'convert'.

Server mode: if the paperparse app answers at PAPERPARSE_URL (default http://127.0.0.1:8765/) and serves the same
library (PAPERPARSE_HOME), jobs go to its queue (one GPU queue for the app and every agent) and parse-cli follows the
job's SSE stream. Otherwise jobs run in this process with the same job runner and the same GPU lock
(<home>/gpu.lock). Either way the documents land in the same library, so the results are the same.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..errors import PaperparseError
from .contract import CliError, error_dict
from .library import Library, sha256_file, same_path, tree_hash, summary

DEFAULT_URL = "http://127.0.0.1:8765/"
ENV_PDF_KINDS = ("pdf", "image", "office")
DEFAULT_RATE = 3.0  # s/page for MinerU when the library has no history yet (RTX 4060, standard tier)
DEFAULT_OVERHEAD = 20.0  # s: MinerU model load per run (history-based rates already include their share)
STAGE_EN = {"queued": "queued", "start": "starting", "plan": "checking inputs", "arxiv": "arXiv",
            "mineru": "MinerU on GPU", "gpu_wait": "waiting for the GPU", "import": "reading MinerU output",
            "process": "checks and repairs", "export": "writing outputs", "done": "document done",
            "failed": "document failed", "source": "storing in the library", "finish": "finishing"}


def progress_interval() -> float:
    """Seconds between progress lines while nothing else is printed (PARSE_CLI_PROGRESS_SECONDS, 0 = off)."""
    try:
        return max(0.0, float(os.environ.get("PARSE_CLI_PROGRESS_SECONDS", "15")))
    except ValueError:
        return 15.0


class Heartbeat:
    """Periodic progress lines on stderr (TTY or not) while a job runs and prints nothing else:
    stage, elapsed, MinerU pages done, queue position, GPU holder. At most one line per interval."""

    def __init__(self, say: Callable[[str], None], lib: "Library", interval: float, rate: float | None = None,
                 overhead: float = 0.0):
        self.say, self.lib, self.interval, self.rate, self.overhead = say, lib, interval, rate, overhead
        self.t0 = self.last = time.monotonic()
        self.job: str | None = None
        self.ev: dict | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self):
        if self.interval > 0:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="parse-cli-progress")
            self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()

    def printed(self) -> None:
        self.last = time.monotonic()

    def feed(self, ev: dict) -> None:
        self.ev = ev

    def _loop(self) -> None:
        while not self._stop.wait(0.5):
            if time.monotonic() - self.last >= self.interval:
                try:
                    line = self.line()
                except Exception:  # noqa: BLE001  a progress line must never break the job
                    line = None
                if line and not self._stop.is_set():
                    self.say(line)
                self.last = time.monotonic()

    def line(self) -> str:
        el = int(time.monotonic() - self.t0)
        ev = self.ev or {}
        st = ev.get("stage")
        data = ev.get("data") or {}
        job = self.lib.store.get_job(self.job) if self.job else None
        if job is not None and job["status"] == "queued":
            active = self.lib.store.list_jobs(status="queued,running", limit=500)  # newest first
            mine = next((i for i, j in enumerate(active) if j["id"] == self.job), len(active))
            ahead = [j for i, j in enumerate(active) if j["status"] == "running" or (i > mine and j["status"] == "queued")]
            run = next((j for j in ahead if j["status"] == "running"), None)
            what = ""
            if run:
                p = run.get("progress") or {}
                what = f" (now running {run['id']}: {STAGE_EN.get(p.get('stage'), p.get('stage') or '')}" + \
                       (f" {p.get('percent')}%" if p.get("percent") is not None else "") + ")"
            return f"progress: {el} s | job {self.job} queued, {len(ahead)} job(s) ahead{what}"
        if st == "gpu_wait":
            h = data.get("holder") or {}
            since = h.get("since")
            held = f", held for {int(time.time() - since)} s" if isinstance(since, (int, float)) else ""
            return (f"progress: {el} s | waiting for the GPU: pid {h.get('pid')} ({h.get('what', '')}) has it{held}; "
                    "starts when it ends")
        if st == "mineru" and "elapsed" in data:
            done, total = data.get("pages_done") or 0, data.get("pages_total")
            what = "MinerU re-reading flagged pages" if data.get("processor") == "repair" else "MinerU on GPU"
            s = f"progress: {el} s | {what} {int(data['elapsed'])} s"
            if total:
                s += f", pages {done}/{total} done"
                if self.rate:
                    left = max(0, int(self.overhead + self.rate * total - data["elapsed"]))
                    s += f", ~{left} s left" if left else ", finishing"
            step = data.get("step")
            if step:
                s += f" ({step['name']} {step['n']}/{step['total']})"
            return s
        label = STAGE_EN.get(st, st or "starting")
        msg = (ev.get("message") or "").strip()
        return f"progress: {el} s | {label}" + (f": {msg}" if msg and ev.get("level") != "debug" else "")



def server_url(arg: str | None = None) -> str:
    url = arg or os.environ.get("PAPERPARSE_URL") or DEFAULT_URL
    return url if url.endswith("/") else url + "/"


def health(url: str, timeout: float = 1.0) -> dict | None:
    try:
        with urllib.request.urlopen(url + "api/health", timeout=timeout) as r:
            h = json.loads(r.read())
        return h if isinstance(h, dict) and h.get("ok") else None
    except Exception:  # noqa: BLE001
        return None


# server client ------------------------------------------------------------------------

class ServerClient:
    def __init__(self, url: str):
        self.url = server_url(url)

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 60) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url + path.lstrip("/"), data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read()).get("error") or {}
            except Exception:  # noqa: BLE001
                err = {}
            raise CliError(err.get("code") or "server_error", err.get("message") or f"HTTP {e.code} from server",
                           **(err.get("detail") or {})) from None
        except (urllib.error.URLError, OSError) as e:
            raise CliError("server_unavailable", f"Cannot reach the paperparse server at {self.url}: {e}") from None

    def submit(self, inputs: list[dict], options: dict, replace_doc: str | None = None) -> dict:
        body = {"inputs": inputs, "options": options}
        if replace_doc:
            body["replace_doc"] = replace_doc
        return self.call("POST", "api/jobs", body)

    def follow(self, jid: str, on_event: Callable[[dict], None], deadline: float | None) -> dict:
        """Read the job's SSE stream until it ends. Past the deadline: CliError timeout (the job keeps running)."""
        seq = 0
        while True:
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                raise _timeout(jid)
            to = 20.0 if left is None else max(0.5, min(20.0, left))
            req = urllib.request.Request(self.url + f"api/jobs/{jid}/events?since={seq}",
                                         headers={"Accept": "text/event-stream"})
            try:
                with urllib.request.urlopen(req, timeout=to) as r:
                    kind, data = None, []
                    for raw in r:
                        line = raw.decode("utf-8", "replace").rstrip("\r\n")
                        if deadline is not None and time.monotonic() > deadline:
                            raise _timeout(jid)
                        if line.startswith(":"):
                            continue
                        if line:
                            f, _, v = line.partition(":")
                            v = v[1:] if v.startswith(" ") else v
                            if f == "event":
                                kind = v
                            elif f == "data":
                                data.append(v)
                            elif f == "id" and v.isdigit():
                                seq = int(v) + 1
                            continue
                        if not data:
                            continue
                        try:
                            ev = json.loads("\n".join(data))
                        except ValueError:
                            ev = {}
                        kind_, data = kind, []
                        if kind_ == "end":
                            return self.call("GET", f"api/jobs/{jid}")
                        if kind_ == "progress":
                            on_event(ev)
            except CliError:
                raise
            except (TimeoutError, OSError, urllib.error.URLError):
                if health(self.url) is None:
                    raise CliError("server_unavailable", f"The server stopped answering while job {jid} ran",
                                   job=jid) from None
                continue  # idle stream or a dropped connection: reconnect from the last event
            job = self.call("GET", f"api/jobs/{jid}")
            if job.get("status") in ("done", "failed", "cancelled"):
                return job


def _timeout(jid: str) -> CliError:
    return CliError("timeout", f"Timed out waiting for job {jid}; it keeps running in the app's queue",
                    hint=f"Check it with 'parse-cli status {jid}'. When it is done, repeat the same command: the "
                         "result comes back instantly from the library. Or raise --timeout.", job=jid)


# in-process job ------------------------------------------------------------------------

def run_local(lib: Library, inputs: list[dict], options: dict, *, replace_doc: str | None,
              on_event: Callable[[dict], None], deadline: float | None,
              on_job: Callable[[str], None] | None = None) -> dict:
    """Run one job in this process with the app's job runner (same GPU lock, same library, same index)."""
    from ..jobs.queue import JobQueue
    from ..library import LibraryIndex

    store = lib.store
    job = store.create_job(inputs, options, replace_doc=replace_doc)
    jid = job["id"]
    if on_job is not None:
        on_job(jid)
    job = store.claim(jid)
    if job is None:  # the app started and took it: wait for it there
        while (j := store.get_job(jid))["status"] not in ("done", "failed", "cancelled"):
            if deadline is not None and time.monotonic() > deadline:
                raise _timeout(jid)
            time.sleep(0.5)
        return j
    state = {"gpu_wait": False, "holder": None, "timed_out": False}

    class CliQueue(JobQueue):
        def _append(self, jid_, ev):
            super()._append(jid_, ev)
            st = ev.get("stage")
            if ev.get("type") == "progress":
                state["gpu_wait"] = st == "gpu_wait"
                if st == "gpu_wait":
                    state["holder"] = (ev.get("data") or {}).get("holder")
                on_event(ev)

    q = CliQueue(store, lib.home, recover=False)
    index = LibraryIndex(lib.home / "library.sqlite")
    q.listeners.append(lambda kind, data: index.index_record(data) if kind == "document" else None)
    stop = threading.Event()

    def watchdog():
        while not stop.wait(0.3):
            if deadline is not None and state["gpu_wait"] and time.monotonic() > deadline:
                state["timed_out"] = True
                q.cancel(jid)
                return

    t = threading.Thread(target=watchdog, daemon=True)
    t.start()
    try:
        q._run(job)
    except KeyboardInterrupt:
        store.finish_job(jid, "cancelled", error={"code": "cancelled", "message": "interrupted (Ctrl+C)"})
        raise
    finally:
        stop.set()
        index.close()
    final = store.get_job(jid)
    if state["timed_out"] and final["status"] == "cancelled":
        h = state["holder"] or {}
        raise CliError("gpu_busy", f"Timed out waiting for the GPU (held by pid {h.get('pid')}: {h.get('what', '')})",
                       job=jid, holder=h or None)
    return final


# convert-if-needed -----------------------------------------------------------------------

@dataclass
class Item:
    raw: str
    kind: str  # pdf | arxiv | office | image | latex | mineru_zip | doc
    job_input: dict | None = None
    key: str | None = None
    rec: dict | None = None
    cached: bool = False
    error: dict | None = None
    job: str | None = None
    expect: str | None = None  # the DocResult.input the runner will report for this item

    @property
    def ok(self) -> bool:
        return self.rec is not None and self.error is None

    def to_dict(self, formats: list[str] | None = None) -> dict:
        from .library import output_paths

        d = {"input": self.raw, "ok": self.ok, "cached": self.cached, "job": self.job}
        if self.rec:
            d["doc"] = summary(self.rec)
            d["files"] = output_paths(self.rec, formats)
        if self.error:
            d["error"] = error_dict(self.error)
        return d


def prepare(raw: str, lib: Library, *, pdf: str | None = None) -> list[Item]:
    """Turn one command-line input into items (a PDF folder gives one item per PDF)."""
    from ..core.registry import detect_input

    rec = lib.doc(raw)
    if rec:
        return [Item(raw, "doc", rec=rec, cached=True)]
    try:
        spec = detect_input(raw)
    except PaperparseError as e:
        raise CliError.from_error(e) from None
    if spec.kind == "arxiv":
        aid = spec.arxiv_id
        return [Item(raw, "arxiv", {"kind": "arxiv", "value": aid, "name": aid}, f"arxiv:{aid}", expect=aid)]
    if spec.kind == "pdf_dir":
        pdfs = sorted(spec.path.glob("*.pdf"))
        if not pdfs:
            raise CliError("unsupported_input", f"No PDF files in folder {raw}",
                           hint="Pass PDF files, or a LaTeX source folder that has a main .tex.")
        return [x for p in pdfs for x in prepare(str(p), lib)]
    if spec.kind == "arxiv_html":
        raise CliError("unsupported_input", f"A saved arXiv HTML page is not an input: {raw}",
                       hint="Pass the arXiv id instead (e.g. parse-cli read 2401.01234); the HTML is fetched and cached.")
    p = spec.path.resolve()
    if spec.kind == "mineru_zip":
        if pdf and not Path(pdf).is_file():
            raise CliError("input_not_found", f"--pdf file not found: {pdf}")
        pv = str(Path(pdf).resolve()) if pdf else None
        return [Item(raw, "mineru_zip", {"kind": "mineru_zip", "value": str(p), "name": p.stem, "pdf": pv},
                     "sha256:" + sha256_file(p), expect=pv or str(p))]
    key = ("tree:" + tree_hash(p)) if p.is_dir() else ("sha256:" + sha256_file(p))
    return [Item(raw, spec.kind, {"kind": spec.kind, "value": str(p), "name": p.name}, key, expect=str(p))]


def compatible(rec: dict, item: Item, source: str) -> bool:
    """Does a stored document satisfy --source? (auto takes anything)"""
    route = rec.get("route")
    if source == "auto" or item.kind not in ("pdf", "arxiv"):
        return True
    return {"pdf": route in ("mineru",), "arxiv": route == "arxiv-html", "latex": route == "latex"}[source]


def mineru_found() -> bool:
    import shutil

    from .. import mineru

    exe = mineru.default_exe()
    return exe.exists() or bool(shutil.which(str(exe)))


def preflight(items: list[Item], formats: list[str], source: str) -> None:
    """Fail early, before any GPU work, when a needed tool is missing."""
    from ..arxiv import id_from_pdf
    from ..core.registry import KIND_IMPORTER, exporter_info, importer_info
    from .library import SHORT

    for e in exporter_info():
        if e["name"] in formats and not e["available"]:
            raise CliError("tool_missing", f"Format {SHORT.get(e['name'], e['name'])} needs {', '.join(e['missing_tools'])}",
                           tools=e["missing_tools"], format=e["name"])
    for it in items:
        imp = KIND_IMPORTER.get(it.kind)
        if imp:
            info = importer_info(imp)[0]
            if info["missing_tools"]:
                code = "pandoc_missing" if info["missing_tools"] == ["pandoc"] else "tool_missing"
                raise CliError(code, f"{it.raw}: the {imp} importer needs {', '.join(info['missing_tools'])}",
                               tools=info["missing_tools"])
        need = it.kind in ("image", "office") or (it.kind == "arxiv" and source == "pdf") or (
            it.kind == "pdf" and (source == "pdf" or id_from_pdf(Path(it.job_input["value"])) is None))
        if need and not mineru_found():
            raise CliError("mineru_missing", f"{it.raw}: MinerU (mineru-kit) is needed but not found")


class _Locks:
    """One file lock per input key, so two parse-cli runs never convert the same input twice at once."""

    def __init__(self, home: Path, keys: list[str], deadline: float | None):
        import hashlib

        from filelock import FileLock

        d = home / "locks"
        d.mkdir(parents=True, exist_ok=True)
        self.locks = [FileLock(str(d / (hashlib.sha1(k.encode()).hexdigest()[:16] + ".lock")))
                      for k in sorted(set(keys))]
        self.deadline = deadline

    def __enter__(self):
        from filelock import Timeout

        taken = []
        try:
            for lk in self.locks:
                left = -1 if self.deadline is None else max(0.0, self.deadline - time.monotonic())
                lk.acquire(timeout=left)
                taken.append(lk)
        except Timeout:
            for lk in taken:
                lk.release()
            raise CliError("timeout", "Another parse-cli is converting the same input",
                           hint="Wait and repeat the command (the result will then come from the library), "
                                "or raise --timeout.") from None
        return self

    def __exit__(self, *exc):
        for lk in self.locks:
            lk.release()


@dataclass
class Work:
    """Where and how to run: lib (the library), client (ServerClient in server mode or None)."""

    lib: Library
    client: ServerClient | None = None
    quiet: bool = False
    log: Callable[[str], None] = field(default=lambda s: print(s, file=sys.stderr, flush=True))
    hb: Heartbeat | None = None
    rate: float | None = None  # expected MinerU s/page (set by announce from the library's history)
    overhead: float = 0.0  # expected fixed MinerU seconds per run (model load) when rate is the default

    @property
    def mode(self) -> str:
        return "server" if self.client else "local"

    def say(self, msg: str) -> None:
        if not self.quiet:
            self.log(f"parse-cli: {msg}")
            if self.hb is not None:
                self.hb.printed()

    def on_event(self, ev: dict) -> None:
        if self.hb is not None:
            self.hb.feed(ev)
        msg = (ev.get("message") or "").strip()
        if msg and ev.get("level") in ("info", "warning", None):
            self.say(msg)

    def _heartbeat(self) -> Heartbeat:
        return Heartbeat(self.say, self.lib, 0.0 if self.quiet else progress_interval(), self.rate, self.overhead)

    def network_lookups(self, crossref: bool | None) -> bool:
        if crossref is not None:
            return crossref
        v = self.lib.store.settings().get("network_lookups")
        if v is not None:
            return bool(v)
        return os.environ.get("PAPERPARSE_OFFLINE", "").strip().lower() not in ("1", "true", "yes", "on")

    def run_job(self, inputs: list[dict], options: dict, replace_doc: str | None, deadline: float | None) -> dict:
        with self._heartbeat() as hb:
            self.hb = hb
            try:
                if self.client:
                    job = self.client.submit(inputs, options, replace_doc)
                    hb.job = job["id"]
                    self.say(f"job {job['id']} queued in the app (server mode); "
                             f"'parse-cli status {job['id']}' shows it from another shell")
                    return self.client.follow(job["id"], self.on_event, deadline)

                def on_job(jid: str) -> None:
                    hb.job = jid

                return run_local(self.lib, inputs, options, replace_doc=replace_doc, on_event=self.on_event,
                                 deadline=deadline, on_job=on_job)
            finally:
                self.hb = None

    def active_job(self, item: Item) -> dict | None:
        """A queued/running job in the app with the same input (server mode only: follow it instead of a new one)."""
        if not self.client or not item.job_input:
            return None
        for j in self.lib.store.list_jobs(status="queued,running", limit=100):
            for i in j.get("inputs") or []:
                if i.get("kind") != item.job_input["kind"]:
                    continue
                if (i["kind"] == "arxiv" and i.get("value") == item.job_input["value"]) or \
                        (i["kind"] != "arxiv" and same_path(i.get("value", ""), item.job_input["value"])):
                    return j
        return None

    def wait_for_doc(self, jid: str, key: str | None, deadline: float | None) -> tuple[dict | None, dict | None]:
        """Wait on another job that converts this input: (the document as soon as it is in the library, None), or
        (None, the finished job) when the job ends first."""
        with self._heartbeat() as hb:
            self.hb, hb.job = hb, jid
            try:
                while True:
                    job = self.lib.store.get_job(jid)
                    if key:
                        self.lib.backfill_keys()
                        rec = self.lib.find(key)
                        if rec is not None:
                            return rec, None
                    if job is None or job["status"] in ("done", "failed", "cancelled"):
                        return None, job or {"id": jid, "status": "failed"}
                    if deadline is not None and time.monotonic() > deadline:
                        raise _timeout(jid)
                    p = job.get("progress") or {}
                    hb.feed({"stage": p.get("stage"), "message": "", "level": "debug", "data": p.get("mineru") or {}})
                    time.sleep(1.0)
            finally:
                self.hb = None

    def follow(self, jid: str, deadline: float | None) -> dict:
        with self._heartbeat() as hb:
            self.hb, hb.job = hb, jid
            try:
                return self.client.follow(jid, self.on_event, deadline)
            finally:
                self.hb = None


def _base_arxiv(v: str) -> str:
    import re

    return re.sub(r"v\d+$", "", v or "")


def active_job_for(lib: Library, target: str) -> dict | None:
    """The queued/running job (app or another parse-cli) converting this input: same path, same file content, or
    the same arXiv id (any version when one side has none)."""
    from ..arxiv import parse_id

    jobs = lib.store.list_jobs(status="queued,running", limit=200)
    if not jobs:
        return None
    p = Path(target)
    is_file = p.exists()
    aid = None if is_file else parse_id(target)
    sha = None
    for j in reversed(jobs):  # oldest first: the one that will finish first
        for i in j.get("inputs") or []:
            v = str(i.get("value") or "")
            if aid and i.get("kind") == "arxiv":
                jv = parse_id(v) or v
                if jv == aid or (("v" not in aid[-3:] or "v" not in jv[-3:]) and _base_arxiv(jv) == _base_arxiv(aid)):
                    return j
            elif is_file and i.get("kind") != "arxiv" and v:
                if same_path(v, p):
                    return j
                q = Path(v)
                try:
                    if p.is_file() and q.is_file() and q.stat().st_size == p.stat().st_size:
                        sha = sha or sha256_file(p)
                        if sha256_file(q) == sha:
                            return j
                except OSError:
                    pass
    return None


def _needs_mineru(it: Item, source: str) -> bool:
    from ..arxiv import id_from_pdf

    if it.kind in ("image", "office"):
        return True
    if it.kind == "arxiv":
        return source == "pdf"
    if it.kind == "pdf":
        return source == "pdf" or id_from_pdf(Path(it.job_input["value"])) is None
    return False


def announce(work: Work, items: list[Item], source: str) -> None:
    """Say up front what the slow part is and how long it should take (MinerU on the local GPU)."""
    from .. import mineru

    gpu_items = [it for it in items if it.job_input and _needs_mineru(it, source)]
    if not gpu_items:
        return
    rate, samples = work.lib.mineru_rate()
    work.rate = rate or DEFAULT_RATE
    work.overhead = 0.0 if samples else DEFAULT_OVERHEAD
    if samples:
        basis = f"median of {samples} earlier MinerU conversions in this library, model load and re-checks included"
    else:
        basis = f"typical: ~{int(DEFAULT_OVERHEAD)} s model load + {DEFAULT_RATE:.0f} s/page; re-checking bad pages adds more"
    total = 0
    for it in gpu_items:
        if it.kind == "office":
            work.say(f"{it.raw}: MinerU flash (no GPU model), usually 5-30 s")
            continue
        n = 1 if it.kind == "image" else (mineru.page_count(Path(it.job_input["value"])) if it.kind == "pdf" else None)
        if n:
            total += n
            work.say(f"{it.raw}: {n} page(s) -> MinerU on the local GPU, expect ~{int(work.overhead + n * work.rate)} s "
                     f"({basis})")
        else:
            work.say(f"{it.raw}: MinerU on the local GPU, ~{work.rate:.1f} s/page expected ({basis})")
    if total and len(gpu_items) > 1:
        work.say(f"MinerU batch: {total} pages, expect ~{int(work.overhead + total * work.rate)} s plus waiting for the GPU if it is busy. "
                 f"Progress lines follow every {int(progress_interval()) or '-'} s")


def _assign(items: list[Item], job: dict, lib: Library) -> None:
    """Match a finished job's documents to the items it was run for."""
    rows = list(((job.get("result") or {}).get("docs")) or [])
    left = list(rows)
    for it in items:
        it.job = job["id"]
        row = next((r for r in left if r.get("input") and it.expect and
                    (r["input"] == it.expect or same_path(r["input"], it.expect))), None)
        if row is None and left and len(items) == len(rows):
            row = left[0]
        if row is not None:
            left.remove(row)
        if row is None:
            err = job.get("error") or {"code": "internal_error", "message": f"job {job['id']} ended {job.get('status')}"}
            if job.get("status") == "cancelled":
                err = {"code": "cancelled", "message": err.get("message") or "cancelled"}
            it.error = err
            continue
        if row.get("status") != "ok":
            it.error = row.get("error") or {"code": "internal_error", "message": "conversion failed"}
            continue
        rec = lib.doc(row.get("doc_id") or "")
        if rec is None:
            it.error = {"code": "internal_error", "message": f"document {row.get('doc_id')} is missing after the job"}
            continue
        it.rec = rec
        keys = [it.key] if it.key else []
        if (rec.get("source") or {}).get("arxiv_id"):
            keys.append(f"arxiv:{rec['source']['arxiv_id']}")
        lib.add_keys(rec["id"], keys)


def ensure(work: Work, raws: list[str], *, formats: list[str], source: str = "auto", fix: bool = True,
           force: bool = False, timeout: float | None = None, crossref: bool | None = None, pdf: str | None = None,
           export_options: dict | None = None) -> list[Item]:
    """Every input as a library document with the given formats: reuse, add formats, or convert."""
    lib = work.lib
    deadline = None if not timeout else time.monotonic() + timeout
    items = [it for raw in raws for it in prepare(raw, lib, pdf=pdf)]
    if force and any(it.kind == "doc" for it in items):
        raise CliError("usage_error", "--force needs the original input (file path or arXiv id), not a doc id",
                       hint="Run 'parse-cli status <doc>' to see its input, then pass that with --force.")
    lib.backfill_keys()

    def reuse(it: Item) -> None:
        if it.rec is None and not force and it.key:
            rec = lib.find(it.key)
            if rec and compatible(rec, it, source):
                it.rec, it.cached = rec, True

    for it in items:
        reuse(it)
    todo = [it for it in items if it.rec is None]
    if todo:
        preflight(todo, formats, source)
        with _Locks(lib.home, [it.key for it in todo if it.key], deadline):
            for it in todo:
                reuse(it)  # another run may have finished it while we waited for the lock
            todo = [it for it in todo if it.rec is None]
            opts = {"formats": list(formats), "source": source, "fix": bool(fix)}
            if crossref is not None or not work.client:
                opts["network_lookups"] = work.network_lookups(crossref)
            fresh = []
            for it in todo:
                j = work.active_job(it)
                if j is not None:
                    work.say(f"{it.raw}: following job {j['id']} that is already converting it")
                    rec, final = work.wait_for_doc(j["id"], it.key, deadline)
                    if rec is not None:  # the app put it in the library before the rest of its job ended
                        it.rec, it.job = rec, j["id"]
                    else:
                        _assign([it], final, lib)
                    if it.rec is not None:
                        it.cached = True
                else:
                    fresh.append(it)
            old = {it.raw: lib.find(it.key) for it in fresh if force and it.key}
            replace = [it for it in fresh if old.get(it.raw)]
            batch = [it for it in fresh if not old.get(it.raw)]
            announce(work, batch + replace, source)
            if batch:
                work.say(f"converting {len(batch)} input(s) ({work.mode} mode)")
                _assign(batch, work.run_job([it.job_input for it in batch], opts, None, deadline), lib)
            for it in replace:
                work.say(f"{it.raw}: converting again (--force), replacing {old[it.raw]['id']}")
                _assign([it], work.run_job([it.job_input], opts, old[it.raw]["id"], deadline), lib)
    for it in items:
        if it.rec is not None and it.error is None:
            miss = lib.missing_formats(it.rec, formats)
            if miss:
                preflight([], miss, source)
                work.say(f"{it.rec['id']}: adding {', '.join(miss)} from document.json (no GPU)")
                it.rec = lib.add_formats(it.rec, miss, export_options=export_options)
    return items
