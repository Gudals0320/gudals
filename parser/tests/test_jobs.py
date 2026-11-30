"""작업 저장소·대기열·GPU 잠금: 가짜 runner로(파이프라인·GPU 없이)."""
import threading
import time
from pathlib import Path

import pytest

from paperparse import gpu
from paperparse.jobs.queue import JobQueue, Tracker
from paperparse.jobs.store import Store


def wait_for(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    raise AssertionError("시간 안에 이뤄지지 않았다")


def fake_runner(gate=None, fail=None):
    def run(job, ctx):
        ctx.report("plan", total=1, level="debug", jobs=[{"input": "x.pdf", "slug": "x"}])
        if gate is not None:
            while not gate.is_set():
                ctx.report("process", "기다림", doc="x", level="debug")
                time.sleep(0.02)
        if fail:
            raise fail
        ctx.report("done", "x 끝", doc="x", result={"pages": 3, "route": "mineru"})
        return {"docs": [{"slug": "x", "status": "ok"}]}
    return run


def test_store_roundtrip_and_settings(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    j = s.create_job([{"kind": "arxiv", "value": "1512.03385"}], {"formats": ["markdown"]})
    assert j["status"] == "queued" and j["inputs"][0]["kind"] == "arxiv" and j["error"] is None
    assert s.claim_next()["id"] == j["id"] and s.claim_next() is None
    f = s.finish_job(j["id"], "failed", error={"code": "x_code", "message": "m"})
    assert f["error"] == {"code": "x_code", "message": "m"} and f["finished"]
    d = s.put_document({"id": "d1", "slug": "s", "out_dir": str(tmp_path), "tokens": {"paper": 3}})
    created = d["created"]
    d2 = s.put_document({"id": "d1", "slug": "s2", "out_dir": str(tmp_path)})
    assert d2["slug"] == "s2" and d2["created"] == created and s.list_documents()[0]["id"] == "d1"
    assert s.set_settings({"formats": ["markdown"]}) == {"formats": ["markdown"]}
    assert s.set_settings({"formats": None}) == {}


def test_restart_marks_running_as_interrupted(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    a = s.create_job([{"kind": "arxiv", "value": "a"}], {})
    b = s.create_job([{"kind": "arxiv", "value": "b"}], {})
    s.claim_next()  # a가 running인 채로 '프로세스가 죽는다'
    s.close()
    s2 = Store(tmp_path / "db.sqlite")
    q = JobQueue(s2, tmp_path, runner=fake_runner())
    assert q.recovered == [a["id"]]
    ja = s2.get_job(a["id"])
    assert ja["status"] == "failed" and ja["error"]["code"] == "interrupted"
    assert s2.get_job(b["id"])["status"] == "queued"  # 줄 서 있던 작업은 그대로 다시 돈다
    q.start()
    wait_for(lambda: s2.get_job(b["id"])["status"] == "done")
    re = q.rerun(a["id"])
    assert re["rerun_of"] == a["id"]
    wait_for(lambda: s2.get_job(re["id"])["status"] == "done")
    q.stop()


def test_queue_runs_in_order_and_tracks_progress(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    q = JobQueue(s, tmp_path, runner=fake_runner()).start()
    jobs = [q.submit([{"kind": "arxiv", "value": str(i)}], {}) for i in range(3)]
    wait_for(lambda: all(s.get_job(j["id"])["status"] == "done" for j in jobs))
    starts = [s.get_job(j["id"])["started"] for j in jobs]
    assert starts == sorted(starts)
    j = s.get_job(jobs[0]["id"])
    assert j["progress"]["percent"] == 100 and j["progress"]["docs"][0]["status"] == "ok"
    assert j["result"] == {"docs": [{"slug": "x", "status": "ok"}]}
    evs, closed = q.events_since(jobs[0]["id"])
    assert closed and evs[0]["stage"] == "start" and evs[-1]["type"] == "end" and evs[-1]["job"]["status"] == "done"
    assert [e["seq"] for e in evs] == list(range(1, len(evs) + 1))
    q.stop()


def test_cancel_queued_and_running(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    gate = threading.Event()
    q = JobQueue(s, tmp_path, runner=fake_runner(gate)).start()
    a = q.submit([{"kind": "arxiv", "value": "a"}], {})
    b = q.submit([{"kind": "arxiv", "value": "b"}], {})
    wait_for(lambda: s.get_job(a["id"])["status"] == "running")
    cb = q.cancel(b["id"])  # 줄 선 작업은 바로
    assert cb["status"] == "cancelled" and cb["error"]["code"] == "cancelled"
    ca = q.cancel(a["id"])  # 도는 작업은 요청 → 다음 진행 알림에서 멈춘다
    assert ca["cancel_requested"]
    wait_for(lambda: s.get_job(a["id"])["status"] == "cancelled")
    assert q.events_since(b["id"])[1]
    q.stop()


def test_runner_errors_become_failed_with_code(tmp_path):
    from paperparse.errors import MinerUFailed

    s = Store(tmp_path / "db.sqlite")
    q = JobQueue(s, tmp_path, runner=fake_runner(fail=MinerUFailed("GPU 없음"))).start()
    j = q.submit([{"kind": "arxiv", "value": "a"}], {})
    wait_for(lambda: s.get_job(j["id"])["status"] == "failed")
    assert s.get_job(j["id"])["error"] == {"code": "mineru_failed", "message": "GPU 없음"}
    q2 = JobQueue(s, tmp_path, runner=fake_runner(fail=ZeroDivisionError("x")))
    q.stop()
    q2.start()
    j2 = q2.submit([{"kind": "arxiv", "value": "a"}], {})
    wait_for(lambda: s.get_job(j2["id"])["status"] == "failed")
    assert s.get_job(j2["id"])["error"]["code"] == "internal_error"
    q2.stop()


def test_tracker_percent():
    t = Tracker()
    t.feed({"stage": "plan", "level": "debug", "message": "", "doc": None, "data": {
        "jobs": [{"input": "a", "slug": "a"}, {"input": "b", "slug": "b"}]}})
    t.feed({"stage": "mineru", "level": "info", "message": "MinerU: PDF 2편", "doc": None})
    snap = t.snapshot()
    assert snap["indeterminate"] and snap["message"] == "MinerU: PDF 2편" and snap["percent"] == 50
    t.feed({"stage": "done", "level": "info", "message": "", "doc": "a", "data": {"result": {"pages": 2}}})
    t.feed({"stage": "failed", "level": "warning", "message": "", "doc": "b", "data": {"error": {"code": "c"}}})
    snap = t.snapshot()
    assert snap["percent"] == 100 and [d["status"] for d in snap["docs"]] == ["ok", "failed"]


def test_gpu_lock_is_exclusive_and_cancellable(tmp_path):
    held, release = threading.Event(), threading.Event()

    def holder():
        with gpu.lock("시험", home=tmp_path):
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    held.wait(5)
    st = gpu.state(tmp_path)
    assert st["locked"] and st["holder"]["what"] == "시험"
    waits = []
    gpu.set_hooks(waits.append, lambda: len(waits) > 0)
    try:
        with pytest.raises(gpu.Cancelled):
            with gpu.lock("둘째", home=tmp_path, poll=0.05):
                pass
    finally:
        gpu.set_hooks(None, None)
    assert waits and waits[0]["what"] == "시험"
    release.set()
    t.join()
    assert not gpu.state(tmp_path)["locked"]
    with gpu.lock("셋째", home=tmp_path):
        assert gpu.holder(tmp_path)["what"] == "셋째"


def test_mineru_run_holds_gpu_lock(tmp_path, monkeypatch):
    """MinerU는 GPU 잠금을 잡은 채로만 돈다(서버와 CLI가 동시에 돌리지 않게)."""
    import subprocess

    from paperparse import mineru

    seen = {}

    class FakePopen:
        def __init__(self, cmd, **kw):
            seen["locked"] = gpu.state()["locked"]
            out = cmd[cmd.index("-o") + 1]
            open(out, "wb").write(b"PK")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(mineru.subprocess, "Popen", FakePopen)
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    mineru.run([pdf], tmp_path / "m", exe=tmp_path / "mineru-kit.exe")
    assert seen["locked"] is True and not gpu.state()["locked"]


def test_mineru_run_stages_long_names(tmp_path, monkeypatch):
    """긴 파일 이름·깊은 작업 폴더라도 짧은 임시 폴더에서 짧은 이름(in0.pdf …)으로 mineru-kit을 돌리고(Windows 경로 한도),
    결과 zip은 outdir로 옮겨 원래 경로를 열쇠로 돌려준다."""
    from paperparse import mineru

    seen = {}

    class FakePopen:  # mineru-kit처럼: 하나면 -o가 zip 경로, 여럿이면 폴더 안 <입력 stem>.zip
        def __init__(self, cmd, **kw):
            i = cmd.index("-o")
            seen["inputs"], out = cmd[2:i], Path(cmd[i + 1])
            seen["work"] = out.parent if out.suffix == ".zip" else out
            for s in seen["inputs"]:
                assert Path(s).exists()
                z = out if out.suffix == ".zip" else out / f"{Path(s).stem}.zip"
                z.write_bytes(b"PK" + Path(s).read_bytes())

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(mineru.subprocess, "Popen", FakePopen)
    long_a = tmp_path / ("Thermal stability and performance trade-offs " * 3 + "a.pdf")
    long_b = tmp_path / ("Hybrid nanofluids in plate heat exchangers " * 3 + "b.pdf")
    long_a.write_bytes(b"%PDF a")
    long_b.write_bytes(b"%PDF b")
    out = tmp_path / ("deep-work-folder-" * 6) / "fix-ocr"

    got = mineru.run([long_a], out, exe=tmp_path / "mineru-kit.exe")
    assert [Path(s).name for s in seen["inputs"]] == ["in0.pdf"]
    assert len(str(seen["work"])) < len(str(out))  # mineru-kit은 outdir가 아닌 짧은 임시 폴더에서 돈다
    assert list(got) == [long_a] and got[long_a] == out / "in0.zip" and got[long_a].read_bytes() == b"PK%PDF a"
    assert not seen["work"].exists()  # 임시 폴더는 지운다

    got = mineru.run([long_a, long_b], out, exe=tmp_path / "mineru-kit.exe")
    assert [Path(s).name for s in seen["inputs"]] == ["in0.pdf", "in1.pdf"]
    assert got[long_a].read_bytes() == b"PK%PDF a" and got[long_b].read_bytes() == b"PK%PDF b"
    assert not seen["work"].exists() and (out / "mineru.log").exists()
    assert long_a.exists() and long_b.exists()


def test_mineru_run_ignores_stale_zip(tmp_path, monkeypatch):
    """앞 실행이 남긴 in0.zip을 결과로 잡지 않는다(이번 실행이 실패하면 실패)."""
    from paperparse import mineru

    class FakePopen:
        def __init__(self, cmd, **kw):
            pass

        def wait(self, timeout=None):
            return 1

    monkeypatch.setattr(mineru.subprocess, "Popen", FakePopen)
    out = tmp_path / "m"
    out.mkdir()
    (out / "in0.zip").write_bytes(b"PK old")
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    with pytest.raises(mineru.MinerUError):
        mineru.run([pdf], out, exe=tmp_path / "mineru-kit.exe")


def test_mineru_run_ticks_and_kills_on_cancel(tmp_path, monkeypatch):
    """긴 MinerU 동안 진행 틱(기록에서 끝난 쪽 수·단계)을 내고, 틱이 취소를 던지면 MinerU 프로세스를 끝낸다."""
    import subprocess

    from paperparse import mineru

    state = {"waits": 0, "killed": False}
    log = tmp_path / "m" / "mineru.log"

    class FakePopen:
        pid = 0  # taskkill on pid 0 fails harmlessly

        def __init__(self, cmd, **kw):
            self.fh = kw["stdout"]

        def wait(self, timeout=None):
            if timeout is None:
                return -9
            state["waits"] += 1
            if state["waits"] == 2:
                self.fh.write("Layout Predict:  50%|#####     | 4/8 [00:01<00:01]\r"
                              "x | model_list infer finished, file_suffix=pdf, pages=10, cost=19.1s\n")
                self.fh.flush()
            raise subprocess.TimeoutExpired("mineru", timeout)

        def kill(self):
            state["killed"] = True

    ticks = []

    def on_tick(d):
        ticks.append(d)
        if len(ticks) == 3:
            raise gpu.Cancelled()

    monkeypatch.setattr(mineru.subprocess, "Popen", FakePopen)
    killed_tree = []
    monkeypatch.setattr(mineru.subprocess, "run", lambda cmd, **kw: killed_tree.append(cmd))  # taskkill /T on Windows
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    with pytest.raises(gpu.Cancelled):
        mineru.run([pdf], tmp_path / "m", exe=tmp_path / "mineru-kit.exe", on_tick=on_tick, tick=0)
    assert state["killed"] and not gpu.state()["locked"]
    import os

    assert (killed_tree and killed_tree[0][:4] == ["taskkill", "/T", "/F", "/PID"]) if os.name == "nt" else True
    assert ticks[0]["elapsed"] == 0.0
    last = ticks[-1]
    assert last["pages_done"] == 10 and last["step"] == {"name": "Layout Predict", "n": 4, "total": 8}
    assert log.exists()
