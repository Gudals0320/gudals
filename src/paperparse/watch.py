"""감시 폴더: 폴더에 PDF가 들어오면 크기가 멈출 때까지 기다렸다가 변환한다. 같은 PDF(sha256)는 두 번 바꾸지 않는다.

서버(앱): WatchService가 설정 watch_folders의 폴더들을 interval초마다 훑고, 다 써진 PDF를 <home>/uploads로 복사해
  작업 대기열에 넣는다(작업 options.watch = {folder, path, sha256, mirror}). 작업이 끝나면 mirror 설정대로 결과(paper.md 등,
  source/ 제외)를 PDF 옆 <이름>/ 폴더나 고른 폴더의 <이름>/에 복사한다(.paperparse 표지 파일이 있는 폴더만 덮어쓴다).
CLI: paperparse watch <폴더> [--formats …] [-o 출력] — 서버 없이 pipeline을 직접 돌린다(MinerU는 같은 GPU 잠금).
중복 기록: <home>/watch.sqlite(seen: target·sha256 → 상태·작업·문서). target은 서버 서재면 'library', CLI는 출력 위치.

폴더 설정(사전): id, path, enabled(기본 참), recursive(기본 거짓), formats(없으면 기본 출력), source(auto|arxiv|pdf),
  mirror(None | {"mode": "beside"} | {"mode": "folder", "dir": 경로}).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

from .errors import InvalidOption
from .home import home as default_home

MARKER = ".paperparse"
SETTLE = 2.0  # 크기·고친 때가 이만큼 멈춰 있으면 다 써진 것으로 본다
INTERVAL = 3.0
SOURCES = ("auto", "arxiv", "pdf")


def now_iso() -> str:
    from .jobs.store import now

    return now()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_pdfs(root: Path, recursive: bool = False) -> list[Path]:
    """폴더 속 PDF(숨김·임시 파일과 결과 폴더(.paperparse 표지)는 건너뜀)."""
    out: list[Path] = []
    root = Path(root)
    if not root.is_dir():
        return out
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        if d != root and any(e.name == MARKER for e in entries):
            continue
        for e in entries:
            if e.name.startswith((".", "~$")):
                continue
            try:
                if e.is_dir():
                    if recursive:
                        stack.append(Path(e.path))
                elif e.is_file() and e.name.lower().endswith(".pdf"):
                    out.append(Path(e.path))
            except OSError:
                continue
    return sorted(out)


class Stability:
    """파일마다 (크기, 고친 때)를 기억해 settle초 동안 그대로면 '다 써짐'으로 낸다. 한 번 낸 파일은 바뀌기 전까지 다시 내지 않는다."""

    def __init__(self, settle: float = SETTLE):
        self.settle = settle
        self.seen: dict[str, tuple[int, int, float]] = {}
        self.done: dict[str, tuple[int, int]] = {}

    def ready(self, paths: list[Path], t: float | None = None) -> list[Path]:
        t = time.monotonic() if t is None else t
        out, alive = [], set()
        for p in paths:
            k = str(p)
            alive.add(k)
            try:
                st = p.stat()
            except OSError:
                continue
            sig = (st.st_size, st.st_mtime_ns)
            if st.st_size == 0:
                continue
            if self.done.get(k) == sig:
                continue
            prev = self.seen.get(k)
            if prev is None or prev[:2] != sig:
                self.seen[k] = (*sig, t)
                continue
            if t - prev[2] >= self.settle:
                out.append(p)
        for k in list(self.seen):
            if k not in alive:
                self.seen.pop(k, None)
                self.done.pop(k, None)
        return out

    def mark(self, p: Path) -> None:
        k = str(p)
        if k in self.seen:
            self.done[k] = self.seen[k][:2]

    def pending(self) -> int:
        return sum(1 for k, v in self.seen.items() if self.done.get(k) != v[:2])


class WatchDB:
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS seen (
      target TEXT NOT NULL, sha TEXT NOT NULL, folder TEXT, path TEXT, size INTEGER, first_seen TEXT, updated TEXT,
      status TEXT, job TEXT, doc TEXT, out TEXT, error TEXT, PRIMARY KEY (target, sha)
    );
    CREATE INDEX IF NOT EXISTS seen_job ON seen(job);
    CREATE TABLE IF NOT EXISTS library (sha TEXT NOT NULL, doc TEXT NOT NULL, PRIMARY KEY (sha, doc));
    """

    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=15)
        self.db.row_factory = sqlite3.Row
        with self._lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(self.SCHEMA)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    def _q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def get(self, target: str, sha: str) -> dict | None:
        r = self._q("SELECT * FROM seen WHERE target = ? AND sha = ?", (target, sha))
        return r[0] if r else None

    def put(self, target: str, sha: str, **kw) -> None:
        row = self.get(target, sha) or {"target": target, "sha": sha, "first_seen": now_iso()}
        row.update(kw, updated=now_iso())
        cols = ("target", "sha", "folder", "path", "size", "first_seen", "updated", "status", "job", "doc", "out", "error")
        with self._lock:
            self.db.execute(f"INSERT OR REPLACE INTO seen ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            tuple(row.get(c) for c in cols))

    def by_job(self, job: str) -> list[dict]:
        return self._q("SELECT * FROM seen WHERE job = ?", (job,))

    def recent(self, target: str, folder: str | None = None, limit: int = 20) -> list[dict]:
        if folder:
            return self._q("SELECT * FROM seen WHERE target = ? AND folder = ? ORDER BY updated DESC LIMIT ?",
                           (target, folder, limit))
        return self._q("SELECT * FROM seen WHERE target = ? ORDER BY updated DESC LIMIT ?", (target, limit))

    def counts(self, target: str, folder: str) -> dict:
        rows = self._q("SELECT status, COUNT(*) AS n FROM seen WHERE target = ? AND folder = ? GROUP BY status",
                       (target, folder))
        return {r["status"]: r["n"] for r in rows}

    def library_docs(self, sha: str) -> list[str]:
        return [r["doc"] for r in self._q("SELECT doc FROM library WHERE sha = ?", (sha,))]

    def library_has(self, doc: str) -> bool:
        return bool(self._q("SELECT 1 FROM library WHERE doc = ? LIMIT 1", (doc,)))

    def set_library(self, doc: str, sha: str | None) -> None:
        with self._lock:
            self.db.execute("DELETE FROM library WHERE doc = ?", (doc,))
            if sha:
                self.db.execute("INSERT OR IGNORE INTO library (sha, doc) VALUES (?, ?)", (sha, doc))


# 결과 복사(mirror) ---------------------------------------------------------------------

def mirror_dest(pdf: Path, mirror: dict) -> Path:
    base = pdf.parent if mirror.get("mode") == "beside" else Path(mirror["dir"])
    for name in (pdf.stem, pdf.stem + ".paperparse"):
        d = base / name
        if not d.exists() or (d / MARKER).exists():
            return d
    n = 2
    while (base / f"{pdf.stem}.paperparse-{n}").exists() and not (base / f"{pdf.stem}.paperparse-{n}" / MARKER).exists():
        n += 1
    return base / f"{pdf.stem}.paperparse-{n}"


def mirror_outputs(out_dir: Path, pdf: Path, mirror: dict, *, doc: str | None = None) -> Path:
    """문서 폴더의 결과(source/ 빼고)를 mirror 자리에 복사한다. 복사한 폴더를 돌려준다."""
    dest = mirror_dest(Path(pdf), mirror)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(out_dir, dest, ignore=lambda d, names: ["source"] if Path(d) == Path(out_dir) else [])
    (dest / MARKER).write_text(json.dumps({"pdf": str(pdf), "doc": doc, "written": now_iso()}, ensure_ascii=False),
                               encoding="utf-8")
    return dest


# 폴더 설정 ---------------------------------------------------------------------------

def normalize_folder(cfg: dict, *, existing: list[dict] | None = None) -> dict:
    """API·화면에서 받은 폴더 설정을 검사하고 기본값을 채운다. 잘못되면 InvalidOption."""
    from .core.registry import exporter

    if not isinstance(cfg, dict):
        raise InvalidOption("폴더 설정은 JSON 사전이다", option="watch")
    raw = str(cfg.get("path") or "").strip().strip('"')
    if not raw:
        raise InvalidOption("감시할 폴더 경로가 필요하다", option="path")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise InvalidOption(f"폴더 경로는 절대 경로로: {raw}", option="path")
    if not p.is_dir():
        raise InvalidOption(f"폴더가 없다: {raw}", option="path")
    p = p.resolve()
    fid = cfg.get("id") or ("w" + hashlib.sha1(str(p).lower().encode()).hexdigest()[:8])
    for other in existing or []:
        if other["id"] != fid and Path(other["path"]).resolve() == p:
            raise InvalidOption(f"이미 감시하는 폴더다: {p}", option="path")
    formats = cfg.get("formats")
    if isinstance(formats, str):
        formats = [f.strip() for f in formats.split(",") if f.strip()]
    for f in formats or []:
        exporter(f)
    source = cfg.get("source") or "auto"
    if source not in SOURCES:
        raise InvalidOption(f"source는 auto|arxiv|pdf: {source}", option="source")
    mirror = cfg.get("mirror") or None
    if isinstance(mirror, str):
        mirror = {"mode": "beside"} if mirror == "beside" else {"mode": "folder", "dir": mirror}
    if mirror:
        mode = mirror.get("mode")
        if mode == "beside":
            mirror = {"mode": "beside"}
        elif mode == "folder":
            d = Path(str(mirror.get("dir") or "").strip().strip('"')).expanduser()
            if not d.is_absolute():
                raise InvalidOption("결과를 복사할 폴더는 절대 경로로", option="mirror.dir")
            d.mkdir(parents=True, exist_ok=True)
            mirror = {"mode": "folder", "dir": str(d.resolve())}
        else:
            raise InvalidOption("mirror.mode는 beside|folder", option="mirror.mode")
    return {"id": fid, "path": str(p), "enabled": bool(cfg.get("enabled", True)),
            "recursive": bool(cfg.get("recursive", False)), "formats": formats or None, "source": source,
            "mirror": mirror, "network_lookups": cfg.get("network_lookups"), "fix": bool(cfg.get("fix", True))}


# 서버의 감시 ---------------------------------------------------------------------------

class WatchService:
    TARGET = "library"

    def __init__(self, home: Path, store, queue, *, interval: float = INTERVAL, settle: float = SETTLE,
                 lookups_default=None):
        self.home, self.store, self.queue = Path(home), store, queue
        self.interval, self.settle = interval, settle
        self.lookups_default = lookups_default or (lambda: False)
        self.db = WatchDB(self.home / "watch.sqlite")
        self.activity: deque[dict] = deque(maxlen=200)
        self.stab: dict[str, Stability] = {}
        self.last_scan: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self.pdf_counts: dict[str, int] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hashed = False

    # 설정 ------------------------------------------------------------------
    def folders(self) -> list[dict]:
        return list(self.store.settings().get("watch_folders") or [])

    def _save(self, folders: list[dict]) -> list[dict]:
        self.store.set_settings({"watch_folders": folders})
        return folders

    def add(self, cfg: dict) -> dict:
        with self._lock:
            folders = self.folders()
            f = normalize_folder({k: v for k, v in cfg.items() if k != "id"}, existing=folders)
            if any(x["id"] == f["id"] for x in folders):
                raise InvalidOption(f"이미 감시하는 폴더다: {f['path']}", option="path")
            self._save(folders + [f])
            self.log(f, "added", f"감시 시작: {f['path']}")
            return f

    def update(self, fid: str, cfg: dict) -> dict | None:
        with self._lock:
            folders = self.folders()
            old = next((x for x in folders if x["id"] == fid), None)
            if old is None:
                return None
            f = normalize_folder({**old, **cfg, "id": fid}, existing=folders)
            self._save([f if x["id"] == fid else x for x in folders])
            self.stab.pop(fid, None)
            return f

    def remove(self, fid: str) -> bool:
        with self._lock:
            folders = self.folders()
            keep = [x for x in folders if x["id"] != fid]
            if len(keep) == len(folders):
                return False
            self._save(keep)
            self.stab.pop(fid, None)
            return True

    # 돌기 ------------------------------------------------------------------
    def start(self) -> "WatchService":
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="paperparse-watch", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)

    def close(self) -> None:
        self.stop()
        self.db.close()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.hash_library()
                self.scan()
            except Exception:  # noqa: BLE001  감시 스레드는 죽지 않는다
                traceback.print_exc()
            self._stop.wait(self.interval)

    def log(self, folder: dict | None, kind: str, message: str, **kw) -> dict:
        ev = {"t": now_iso(), "folder": folder["id"] if folder else None, "kind": kind, "message": message, **kw}
        self.activity.appendleft(ev)
        return ev

    def hash_library(self, force: bool = False) -> int:
        """서재 문서의 원문 PDF sha256을 기록한다(처음 한 번, 그 뒤로는 새 문서만)."""
        if self._hashed and not force:
            return 0
        n = 0
        for rec in self.store.list_documents():
            if self.db.library_has(rec["id"]) and not force:
                continue
            pdf = Path(rec["out_dir"]) / "source" / "original.pdf"
            if pdf.exists():
                try:
                    self.db.set_library(rec["id"], sha256(pdf))
                    n += 1
                except OSError:
                    pass
        self._hashed = True
        return n

    def scan(self) -> dict:
        """켜진 폴더를 모두 한 번 훑는다. {"queued": n, "duplicates": n}."""
        total = {"queued": 0, "duplicates": 0}
        with self._lock:
            for f in self.folders():
                if not f.get("enabled", True):
                    continue
                r = self.scan_folder(f)
                for k in total:
                    total[k] += r.get(k, 0)
        return total

    def scan_folder(self, f: dict) -> dict:
        out = {"queued": 0, "duplicates": 0}
        root = Path(f["path"])
        self.last_scan[f["id"]] = now_iso()
        if not root.is_dir():
            if self.errors.get(f["id"]) != "missing":
                self.log(f, "error", f"폴더가 없다: {root}")
            self.errors[f["id"]] = "missing"
            return out
        self.errors.pop(f["id"], None)
        pdfs = iter_pdfs(root, f.get("recursive", False))
        self.pdf_counts[f["id"]] = len(pdfs)
        stab = self.stab.setdefault(f["id"], Stability(self.settle))
        for p in stab.ready(pdfs):
            try:
                kind = self._handle(f, p)
            except PermissionError:
                continue  # 아직 다른 프로그램이 쓰는 중: 다음에
            except Exception as e:  # noqa: BLE001
                self.log(f, "error", f"{p.name}: {type(e).__name__}: {e}", path=str(p))
                kind = "error"
            stab.mark(p)
            if kind in out:
                out[kind] += 1
        return out

    def _doc_alive(self, did: str | None) -> bool:
        return bool(did) and self.store.get_document(did) is not None

    def _handle(self, f: dict, p: Path) -> str:
        sha = sha256(p)
        size = p.stat().st_size
        row = self.db.get(self.TARGET, sha)
        if row and row["status"] in ("queued", "running", "failed"):
            self.log(f, "duplicate", f"{p.name}: 같은 PDF를 이미 넣었다({row['status']})", path=str(p), job=row.get("job"))
            return "duplicates"
        docs = [d for d in ((row or {}).get("doc") or "").split(",") if self._doc_alive(d)]
        docs += [d for d in self.db.library_docs(sha) if d not in docs and self._doc_alive(d)]
        if docs:
            ev = self.log(f, "duplicate", f"{p.name}: 이미 서재에 있다", path=str(p), doc=docs[0])
            if f.get("mirror"):
                rec = self.store.get_document(docs[0])
                dest = mirror_dest(p, f["mirror"])
                if not dest.exists():
                    d = mirror_outputs(Path(rec["out_dir"]), p, f["mirror"], doc=docs[0])
                    ev["mirror"] = str(d)
            return "duplicates"
        updir = self.home / "uploads" / ("w" + sha[:12])
        updir.mkdir(parents=True, exist_ok=True)
        from .app.server import safe_name

        copy = updir / safe_name(p.name, "paper")
        shutil.copy2(p, copy)
        opts = {"source": f.get("source") or "auto", "fix": f.get("fix", True),
                "watch": {"folder": f["id"], "path": str(p), "sha256": sha, "mirror": f.get("mirror")}}
        if f.get("formats"):
            opts["formats"] = list(f["formats"])
        lk = f.get("network_lookups")
        opts["network_lookups"] = bool(self.lookups_default() if lk is None else lk)
        job = self.queue.submit([{"kind": "pdf", "value": str(copy), "name": p.name}], opts)
        self.db.put(self.TARGET, sha, folder=f["id"], path=str(p), size=size, status="queued", job=job["id"],
                    doc=None, error=None)
        self.log(f, "queued", f"{p.name}: 변환 대기열에 넣었다", path=str(p), job=job["id"])
        return "queued"

    # 대기열 알림 ------------------------------------------------------------------
    def on_queue_event(self, kind: str, data: dict) -> None:
        if kind == "document":
            pdf = Path(data["out_dir"]) / "source" / "original.pdf"
            if pdf.exists():
                try:
                    self.db.set_library(data["id"], sha256(pdf))
                except OSError:
                    pass
            return
        if kind != "job":
            return
        w = (data.get("options") or {}).get("watch")
        if not w:
            return
        docs = [d for d in ((data.get("result") or {}).get("docs") or []) if d.get("doc_id")]
        status = data["status"]
        err = (data.get("error") or {}).get("message")
        f = {"id": w.get("folder")}
        outs = []
        if status == "done" and w.get("mirror"):
            for d in docs:
                rec = self.store.get_document(d["doc_id"])
                if rec:
                    try:
                        outs.append(str(mirror_outputs(Path(rec["out_dir"]), Path(w["path"]), w["mirror"], doc=rec["id"])))
                    except Exception as e:  # noqa: BLE001
                        err = f"결과 복사 실패: {e}"
                        self.log(f, "error", f"{Path(w['path']).name}: {err}", path=w["path"], job=data["id"])
        self.db.put(self.TARGET, w["sha256"], folder=w.get("folder"), path=w["path"],
                    status="done" if status == "done" else status, job=data["id"],
                    doc=",".join(d["doc_id"] for d in docs) or None, out=";".join(outs) or None,
                    error=err if status != "done" else None)
        name = Path(w["path"]).name
        if status == "done":
            self.log(f, "done", f"{name}: 변환 완료" + (f" → {outs[0]}" if outs else ""), path=w["path"],
                     job=data["id"], doc=docs[0]["doc_id"] if docs else None, mirror=outs[0] if outs else None)
        else:
            self.log(f, "failed", f"{name}: {err or status}", path=w["path"], job=data["id"])

    # 상태 ------------------------------------------------------------------
    def status(self) -> dict:
        folders = []
        for f in self.folders():
            stab = self.stab.get(f["id"])
            folders.append({**f, "exists": Path(f["path"]).is_dir(), "last_scan": self.last_scan.get(f["id"]),
                            "pdfs": self.pdf_counts.get(f["id"]), "settling": stab.pending() if stab else 0,
                            "counts": self.db.counts(self.TARGET, f["id"]),
                            "recent": self.db.recent(self.TARGET, f["id"], 10), "error": self.errors.get(f["id"])})
        return {"running": self.running, "interval": self.interval, "settle": self.settle, "folders": folders,
                "activity": list(self.activity)[:60]}


# CLI ------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    from . import pipeline

    ap = argparse.ArgumentParser(prog="paperparse watch", description="폴더를 지켜보다 새 PDF를 변환한다(서버 없이)")
    ap.add_argument("dirs", nargs="+", type=Path, help="감시할 폴더")
    ap.add_argument("-o", "--out", type=Path, help="결과 폴더(논문마다 하위 폴더). 없으면 PDF 옆 <이름>/")
    ap.add_argument("--formats", default=",".join(pipeline.DEFAULT_FORMATS), help="출력기, 쉼표로(all이면 모두)")
    ap.add_argument("--source", choices=list(SOURCES), default="auto")
    ap.add_argument("--recursive", action="store_true", help="하위 폴더도")
    ap.add_argument("--no-fix", action="store_true")
    ap.add_argument("--crossref", action="store_true", help="참고문헌 DOI를 Crossref에서 찾는다(네트워크)")
    ap.add_argument("--interval", type=float, default=INTERVAL, help="훑는 간격(초)")
    ap.add_argument("--settle", type=float, default=SETTLE, help="크기가 이만큼 멈추면 다 써진 것으로(초)")
    ap.add_argument("--once", action="store_true", help="지금 있는 PDF만 바꾸고 끝낸다")
    ap.add_argument("--json", action="store_true", help="알림을 JSON 줄로 stdout에")
    return ap


def main(argv: list[str] | None = None) -> int:
    from . import pipeline
    from .errors import PaperparseError

    a = build_parser().parse_args(argv)
    for d in a.dirs:
        if not d.is_dir():
            print(f"폴더가 없다: {d}", file=sys.stderr)
            return 2
    home = default_home()
    opts = pipeline.Options(source=a.source, fix=not a.no_fix, cache=home / "cache",
                            formats=tuple(f.strip() for f in a.formats.split(",") if f.strip()))
    if a.crossref:
        from .jobs.runner import with_crossref

        opts.processors = with_crossref(None)
    try:
        opts.validate()
    except PaperparseError as e:
        print(f"오류[{e.code}]: {e.message}", file=sys.stderr)
        return 2
    target = "out:" + str(a.out.resolve()).lower() if a.out else "beside"
    db = WatchDB(home / "watch.sqlite")
    stabs = {str(d): Stability(0 if a.once else a.settle) for d in a.dirs}

    def say(kind: str, message: str, **kw) -> None:
        if a.json:
            print(json.dumps({"t": now_iso(), "kind": kind, "message": message, **kw}, ensure_ascii=False), flush=True)
        else:
            print(message, flush=True)

    def progress(ev: dict) -> None:
        if not a.json and ev["level"] == "info" and ev["message"]:
            print("  " + ev["message"].strip(), file=sys.stderr)

    def tick() -> int:
        ready: list[Path] = []
        for d in a.dirs:
            for p in stabs[str(d)].ready(iter_pdfs(d, a.recursive)):
                try:
                    sha = sha256(p)
                except OSError:
                    continue
                stabs[str(d)].mark(p)
                row = db.get(target, sha)
                if row and row["status"] == "done":
                    say("duplicate", f"{p.name}: 이미 바꿨다({row['status']}), 건너뜀", path=str(p), sha256=sha)
                    continue
                db.put(target, sha, folder=str(d), path=str(p), size=p.stat().st_size, status="running")
                ready.append(p)
        if not ready:
            return 0
        say("queued", f"PDF {len(ready)}편 변환 시작", paths=[str(p) for p in ready])
        stage = home / "jobs" / f"watch-{os.getpid()}-{int(time.time())}"
        try:
            results = pipeline.run([str(p) for p in ready], stage, opts, progress=progress)
        except PaperparseError as e:
            for p in ready:
                db.put(target, sha256(p), status="failed", error=e.message)
            say("failed", f"오류[{e.code}]: {e.message}")
            return len(ready)
        for p, r in zip(ready, results):
            sha = sha256(p)
            if not r.done:
                db.put(target, sha, status="failed", error=(r.error or {}).get("message"))
                say("failed", f"{p.name}: 실패 {(r.error or {}).get('message', '')}", path=str(p))
                continue
            src = Path(r.outdir)
            if a.out:
                dest = a.out / r.slug
                if dest.exists():
                    shutil.rmtree(dest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                (dest / MARKER).write_text(json.dumps({"pdf": str(p), "written": now_iso()}), encoding="utf-8")
            else:
                dest = mirror_outputs(src, p, {"mode": "beside"})
            db.put(target, sha, status="done", out=str(dest), error=None)
            say("done", f"{p.name} → {dest}", path=str(p), out=str(dest), route=r.route, tokens=r.tokens)
        shutil.rmtree(stage, ignore_errors=True)
        return len(ready)

    say("start", "감시: " + ", ".join(str(d) for d in a.dirs) + ("" if a.once else "  (멈추기: Ctrl+C)"))
    try:
        if a.once:
            for d in a.dirs:  # 처음 훑어 크기를 기억하고 바로 다시 훑는다(settle 0)
                stabs[str(d)].ready(iter_pdfs(d, a.recursive))
            tick()
            return 0
        while True:
            tick()
            time.sleep(a.interval)
    except KeyboardInterrupt:
        say("stop", "감시를 멈췄다")
        return 0
    finally:
        db.close()
