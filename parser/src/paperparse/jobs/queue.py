"""배경 작업자 하나가 대기열의 작업을 차례로 돌린다.

- 작업 실행은 runner(job, ctx) -> result 사전(기본: runner.run_job). 시험은 가짜 runner를 넣는다.
- ctx.emit(ev)는 진행 알림(core.progress 꼴)을 받아 작업의 진행 상태(progress)와 메모리 속 알림 목록(SSE용)에 넣는다.
  취소를 요청한 작업이면 emit이 Cancelled를 던진다(파이프라인의 다음 알림에서 멈춘다. MinerU가 도는 중이면 그것이 끝난 뒤).
- MinerU는 mineru.run 안에서 GPU 잠금(gpu.lock)을 잡는다. 기다리는 동안 진행 상태는 gpu_wait, 취소하면 바로 멈춘다.
- listeners: fn(kind, data)를 넣으면 문서를 서재에 넣을 때("document", 문서 기록)와 작업이 끝날 때("job", 작업)에 부른다
  (서재 색인, 감시 폴더의 결과 복사).
"""
from __future__ import annotations

import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import gpu
from ..core.progress import event as make_event
from ..errors import PaperparseError
from .store import FINAL, Store

MAX_EVENTS = 3000  # 작업 하나에 메모리에 두는 알림 수
KEEP_JOBS = 200  # 알림을 메모리에 두는 작업 수

STAGE_LABELS = {  # 앱이 보여 줄 낱말(앱도 같은 표를 가진다)
    "queued": "대기", "start": "시작", "plan": "입력 확인", "arxiv": "arXiv HTML", "mineru": "MinerU(GPU)",
    "gpu_wait": "GPU 대기", "import": "읽기", "process": "검사·재처리", "export": "출력", "done": "문서 완료",
    "failed": "문서 실패", "finish": "마무리", "source": "원문 보관", "end": "끝",
}


class Tracker:
    """진행 알림에서 작업의 진행 상태를 만든다: 문서별 상태와 백분율."""

    def __init__(self, progress: dict | None = None):
        p = progress or {}
        self.docs: dict[str, dict] = {d["slug"]: dict(d) for d in p.get("docs", [])}
        self.stage, self.message, self.doc = p.get("stage", "start"), p.get("message", ""), None
        self.current = self.total = None
        self.gpu_wait = False
        self.mineru: dict | None = None  # MinerU 진행 틱(elapsed, pages_done, pages_total, step)

    def feed(self, ev: dict) -> None:
        st, data, slug = ev["stage"], ev.get("data") or {}, ev.get("doc")
        if st == "plan":
            for j in data.get("jobs", []):
                self.docs.setdefault(j["slug"], {"slug": j["slug"], "input": j.get("input"), "status": "pending"})
        d = self.docs.get(slug) if slug else None
        if d is not None:
            if st == "done":
                d["status"] = "ok"
                res = data.get("result") or {}
                d.update(pages=res.get("pages"), route=res.get("route"))
            elif st == "failed":
                d["status"], d["error"] = "failed", data.get("error")
            elif d["status"] == "pending":
                d["status"] = "running"
        if st == "mineru":  # MinerU 일괄 처리는 그 문서들을 모두 '진행 중'으로
            for d in self.docs.values():
                if d["status"] == "pending":
                    d["status"] = "running"
        if st == "mineru" and "elapsed" in data:
            self.mineru = {k: data.get(k) for k in ("elapsed", "pages_done", "pages_total", "step")}
            done, total = data.get("pages_done") or 0, data.get("pages_total")
            self.message = f"MinerU {int(data['elapsed'])}초" + (f" · 쪽 {done}/{total}" if total else "")
        elif st not in ("mineru", "gpu_wait"):
            self.mineru = None
        if st not in ("finish",):
            self.stage = st
        self.gpu_wait = st == "gpu_wait"
        self.doc = slug or self.doc
        self.current, self.total = ev.get("current"), ev.get("total")
        if ev.get("message") and ev.get("level") != "debug":
            self.message = ev["message"].strip()

    def snapshot(self) -> dict:
        docs = list(self.docs.values())
        n = len(docs)
        fin = sum(d["status"] in ("ok", "failed") for d in docs)
        running = sum(d["status"] == "running" for d in docs)
        frac = 0.5
        m = self.mineru if self.stage == "mineru" else None
        if m and m.get("pages_total"):
            frac = min(0.9, 0.05 + 0.85 * (m.get("pages_done") or 0) / m["pages_total"])
        pct = int(100 * (fin + frac * running) / n) if n else 0
        return {"stage": self.stage, "label": STAGE_LABELS.get(self.stage, self.stage), "message": self.message,
                "doc": self.doc, "current": self.current, "total": self.total, "percent": min(pct, 99 if running else 100),
                "docs": docs, "gpu_wait": self.gpu_wait, "mineru": m,
                "indeterminate": self.stage in ("gpu_wait", "arxiv", "plan", "start") or (
                    self.stage == "mineru" and not (m and m.get("pages_total")))}


@dataclass
class JobContext:
    job: dict
    home: Path
    workdir: Path
    emit: Callable[[dict], None]
    cancelled: Callable[[], bool]
    data: dict = field(default_factory=dict)
    publish: Callable[[dict], None] | None = None  # 문서 기록을 작업이 끝나기 전에 서재에 넣는다(끝난 문서부터)

    def report(self, stage: str, message: str = "", **kw) -> None:
        self.emit(make_event(stage, message, **kw))


Runner = Callable[[dict, JobContext], dict]


class JobQueue:
    def __init__(self, store: Store, home: Path, runner: Runner | None = None, *, recover: bool = True):
        self.store, self.home = store, Path(home)
        if runner is None:
            from .runner import run_job as runner
        self.runner = runner
        self.cond = threading.Condition()
        self.events: dict[str, list[dict]] = {}
        self.closed: set[str] = set()
        self._cancel: set[str] = set()
        self._stop = False
        self._thread: threading.Thread | None = None
        self.current: str | None = None
        self.listeners: list[Callable[[str, dict], None]] = []
        # recover=False: 서버가 아닌 쪽(parse-cli가 작업 하나를 제자리에서 돌릴 때)은 남의 running 작업을 건드리지 않는다
        self.recovered = store.recover() if recover else []

    # 바깥에서 부르는 것 ------------------------------------------------------
    def start(self) -> "JobQueue":
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._loop, name="paperparse-jobs", daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        with self.cond:
            self._stop = True
            if self.current:
                self._cancel.add(self.current)
            self.cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)

    def submit(self, inputs: list[dict], options: dict, **kw) -> dict:
        job = self.store.create_job(inputs, options, **kw)
        with self.cond:
            self.cond.notify_all()
        return job

    def cancel(self, jid: str) -> dict | None:
        """queued면 바로 cancelled. running이면 취소를 요청한다(다음 진행 알림에서 멈춘다)."""
        job = self.store.get_job(jid)
        if job is None or job["status"] in FINAL:
            return job
        if job["status"] == "queued" and self.store.cancel_queued(jid):
            self._append(jid, make_event("end", "취소했다", status="cancelled"))
            self._close(jid)
            return self.store.get_job(jid)
        with self.cond:
            self._cancel.add(jid)
        job = self.store.get_job(jid)
        job["cancel_requested"] = True
        return job

    def rerun(self, jid: str) -> dict | None:
        job = self.store.get_job(jid)
        if job is None:
            return None
        return self.submit(job["inputs"], job["options"], rerun_of=jid, replace_doc=job.get("replace_doc"))

    def events_since(self, jid: str, seq: int = 0) -> tuple[list[dict], bool]:
        """seq 이후 알림과, 더 올 알림이 없는지(끝났는지)."""
        with self.cond:
            evs = [e for e in self.events.get(jid, []) if e["seq"] >= seq]
            closed = jid in self.closed
        if not closed and jid not in self.events:
            job = self.store.get_job(jid)
            closed = job is None or job["status"] in FINAL
        return evs, closed

    def is_cancelling(self, jid: str) -> bool:
        return jid in self._cancel

    def idle(self) -> bool:
        return self.current is None and not self.store.list_jobs(status="queued", limit=1)

    def wait_idle(self, timeout: float = 30.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.idle():
                return True
            time.sleep(0.05)
        return False

    # 안쪽 ------------------------------------------------------------------
    def _append(self, jid: str, ev: dict) -> None:
        with self.cond:
            lst = self.events.setdefault(jid, [])
            ev = dict(ev, seq=(lst[-1]["seq"] + 1) if lst else 1, t=time.time())
            lst.append(ev)
            if len(lst) > MAX_EVENTS:
                del lst[: len(lst) - MAX_EVENTS]
            while len(self.events) > KEEP_JOBS:
                old = next(iter(self.events))
                self.events.pop(old)
                self.closed.discard(old)
            self.cond.notify_all()

    def _notify(self, kind: str, data: dict) -> None:
        for fn in list(self.listeners):
            try:
                fn(kind, data)
            except Exception:  # noqa: BLE001  듣는 쪽의 실패가 작업을 막지 않게
                traceback.print_exc()

    def _close(self, jid: str) -> None:
        with self.cond:
            self.closed.add(jid)
            self.cond.notify_all()

    def _loop(self) -> None:
        while True:
            with self.cond:
                if self._stop:
                    return
            job = self.store.claim_next()
            if job is None:
                with self.cond:
                    if not self._stop:
                        self.cond.wait(1.0)
                continue
            self._run(job)

    def _run(self, job: dict) -> None:
        jid = job["id"]
        self.current = jid
        tracker = Tracker()
        last_save = [0.0]

        def cancelled() -> bool:
            return jid in self._cancel

        def emit(ev: dict) -> None:
            tracker.feed(ev)
            self._append(jid, {"type": "progress", **ev, "progress": tracker.snapshot()})
            t = time.monotonic()
            if t - last_save[0] > 0.5 or ev["stage"] in ("done", "failed", "plan", "gpu_wait", "mineru"):
                last_save[0] = t
                self.store.set_progress(jid, tracker.snapshot())
            if cancelled():
                raise gpu.Cancelled()

        def on_wait(holder: dict | None) -> None:
            who = f"(pid {holder.get('pid')})" if holder else ""
            emit(make_event("gpu_wait", f"GPU를 다른 프로그램이 쓰는 중{who}: 끝나면 시작한다", holder=holder))

        published: set[str] = set()

        def publish(rec: dict) -> None:
            self._notify("document", self.store.put_document(rec))
            published.add(rec["id"])

        ctx = JobContext(job, self.home, self.home / "jobs" / jid, emit, cancelled, publish=publish)
        gpu.set_hooks(on_wait, cancelled)
        status, result, error = "failed", None, None
        try:
            emit(make_event("start", "작업 시작"))
            result = self.runner(job, ctx) or {}
            status = result.pop("status", None) or "done"
            error = result.pop("error", None)
        except gpu.Cancelled:
            status, error = "cancelled", {"code": "cancelled", "message": "사용자가 취소했다"}
            result = ctx.data.get("partial")
        except PaperparseError as e:
            error = e.to_dict()
        except Exception as e:  # noqa: BLE001  작업자 스레드는 죽지 않는다
            error = {"code": "internal_error", "message": f"{type(e).__name__}: {e}",
                     "detail": {"traceback": traceback.format_exc(limit=8)}}
        finally:
            gpu.set_hooks(None, None)
            self.current = None
            with self.cond:
                self._cancel.discard(jid)
        for rec in ctx.data.get("documents", []):  # runner가 서재 폴더에 옮긴 문서(취소돼도 이미 옮긴 것)
            if rec["id"] in published:
                continue
            try:
                self._notify("document", self.store.put_document(rec))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        snap = tracker.snapshot()
        if status == "done":
            snap.update(percent=100, stage="end", label=STAGE_LABELS["end"])
        final = self.store.finish_job(jid, status, result=result, error=error, progress=snap)
        self._notify("job", final)
        self._append(jid, {"type": "end", **make_event("end", (error or {}).get("message", "끝"), status=status),
                           "job": final, "progress": snap})
        self._close(jid)
