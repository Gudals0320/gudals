"""GPU 잠금: MinerU는 한 번에 한 프로세스만 돌린다(서버의 작업 대기열과 CLI가 같은 잠금 파일을 쓴다).

잠금 파일은 <PAPERPARSE_HOME>/gpu.lock(filelock), 누가 잡았는지는 gpu.lock.json({pid, what, since}).
잡는 동안 기다리면 on_wait(holder)를 한 번 부르고, should_cancel()이 참이면 Cancelled를 던진다.
작업 대기열은 set_hooks()로 이 스레드의 on_wait·should_cancel을 정한다(없으면 stderr에 한 줄 찍고 기다린다).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from filelock import FileLock, Timeout

from .home import home as _home


class Cancelled(BaseException):
    """작업 취소. 파이프라인의 'except Exception'에 잡히지 않게 BaseException이다."""


_local = threading.local()


def set_hooks(on_wait: Callable[[dict | None], None] | None = None,
              should_cancel: Callable[[], bool] | None = None) -> None:
    _local.on_wait = on_wait
    _local.should_cancel = should_cancel


def lock_path(home: Path | None = None) -> Path:
    return Path(home or _home()) / "gpu.lock"


def holder(home: Path | None = None) -> dict | None:
    p = lock_path(home).with_suffix(".lock.json")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def state(home: Path | None = None) -> dict:
    """{"locked": bool, "holder": {...}|None}. 잠깐 잡아 보고 바로 놓는다."""
    path = lock_path(home)
    if not path.parent.exists():
        return {"locked": False, "holder": None, "path": str(path)}
    lock = FileLock(str(path))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        return {"locked": True, "holder": holder(home), "path": str(path)}
    lock.release()
    return {"locked": False, "holder": None, "path": str(path)}


def _default_wait(h: dict | None) -> None:
    who = f" (pid {h.get('pid')}: {h.get('what', '')})" if h else ""
    print(f"GPU를 다른 프로세스가 쓰는 중{who}: 끝날 때까지 기다린다", file=sys.stderr)


@contextmanager
def lock(what: str = "", *, home: Path | None = None, poll: float = 0.5):
    path = lock_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    fl = FileLock(str(path))
    on_wait = getattr(_local, "on_wait", None) or _default_wait
    should_cancel = getattr(_local, "should_cancel", None)
    waited = False
    while True:
        try:
            fl.acquire(timeout=poll if waited else 0)
            break
        except Timeout:
            if not waited:
                waited = True
                on_wait(holder(home))
            if should_cancel is not None and should_cancel():
                raise Cancelled()
    info = path.with_suffix(".lock.json")
    try:
        info.write_text(json.dumps({"pid": os.getpid(), "what": what, "since": time.time()}), encoding="utf-8")
    except OSError:
        pass
    try:
        yield
    finally:
        try:
            info.unlink(missing_ok=True)
        except OSError:
            pass
        fl.release()
