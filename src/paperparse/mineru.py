"""로컬 MinerU(mineru-kit)를 별도 가상환경에서 부른다. 결과는 zip(markdown, structured_content.json, images/)."""
from __future__ import annotations

import os
import re
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Callable

from . import gpu
from .errors import MinerUFailed

MinerUError = MinerUFailed  # 예전 이름

REPO = Path(__file__).resolve().parents[2]


def default_exe() -> Path:
    env = os.environ.get("PAPERPARSE_MINERU")
    if env:
        return Path(env)
    for name in ("mineru-kit.exe", "mineru-kit"):
        for sub in ("Scripts", "bin"):
            p = REPO / ".envs" / "mineru" / sub / name
            if p.exists():
                return p
    return Path("mineru-kit")


def page_count(path: Path) -> int | None:
    """PDF 쪽 수(못 읽으면 None). DOCX·PPTX 같은 것은 None."""
    if Path(path).suffix.lower() != ".pdf":
        return None
    try:
        import pymupdf

        with pymupdf.open(str(path)) as d:
            return d.page_count
    except Exception:  # noqa: BLE001
        return None


_TQDM = re.compile(r"([A-Za-z][\w \-]{1,40}?):\s+\d+%\|[^|]*\|\s*(\d+)/(\d+)")
_DONE = re.compile(r"infer finished.*?pages=(\d+)")


class LogWatcher:
    """mineru-kit 기록을 읽어 진행을 어림한다: 끝난 쪽 수(model_list infer finished … pages=N의 합)와 지금 단계(tqdm 줄)."""

    def __init__(self, path: Path):
        self.path, self.pos, self.rest = Path(path), 0, ""
        self.pages_done, self.step = 0, None

    def poll(self) -> dict:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.pos)
                chunk = fh.read()
                self.pos = fh.tell()
        except OSError:
            chunk = b""
        text = self.rest + chunk.decode("utf-8", "replace")
        parts = re.split(r"[\r\n]", text)
        self.rest = parts.pop() if parts else ""
        for ln in parts:
            m = _DONE.search(ln)
            if m:
                self.pages_done += int(m.group(1))
            m = _TQDM.search(ln)
            if m:
                self.step = {"name": m.group(1).strip(), "n": int(m.group(2)), "total": int(m.group(3))}
        return {"pages_done": self.pages_done, "step": self.step}


def _kill_tree(proc) -> None:
    """MinerU를 끝낸다. mineru-kit.exe는 python 자식을 띄우는 실행 파일이라 Windows에서는 자식까지(taskkill /T)."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    proc.wait()


def run(pdfs: list[Path], outdir: Path, *, exe: Path | None = None, tier: str = "standard",
        ocr_mode: str = "auto", pages: str | None = None, log_name: str = "mineru.log",
        on_tick: Callable[[dict], None] | None = None, tick: float = 5.0) -> dict[Path, Path]:
    """PDF 여러 개를 한 프로세스로 처리한다(모델 적재 1회). {pdf: zip 경로}를 돌려준다.
    on_tick({elapsed, pages_done, pages_total, step})를 tick초마다 부른다(GPU 잠금을 잡은 뒤). on_tick이 예외를 던지면
    (작업 취소) MinerU 프로세스를 끝내고 그 예외를 다시 던진다."""
    outdir.mkdir(parents=True, exist_ok=True)
    stems = [p.stem for p in pdfs]
    if len(set(stems)) != len(stems):
        raise MinerUError("같은 파일 이름(stem)의 PDF가 한 번에 들어왔다: " + ", ".join(stems))
    target = outdir / f"{pdfs[0].stem}.zip" if len(pdfs) == 1 else outdir
    cmd = [str(exe or default_exe()), "parse", *map(str, pdfs), "-o", str(target), "-f", "zip", "--tier", tier]
    if ocr_mode != "auto":
        cmd += ["--ocr-mode", ocr_mode]
    if pages:
        cmd += ["-p", pages]
    env = os.environ | {"MINERU_TELEMETRY_DISABLED": "1", "PYTHONUTF8": "1", "TRITON_DEFAULT_FP_FUSION": "1",
                        "HF_HUB_DISABLE_TELEMETRY": "1"}
    # GPU는 한 프로세스만: 서버 대기열과 CLI가 같은 잠금 파일(<PAPERPARSE_HOME>/gpu.lock)을 기다린다
    counts = [page_count(p) for p in pdfs]
    total = sum(counts) if counts and all(c is not None for c in counts) else None
    with gpu.lock(f"mineru {', '.join(stems)[:200]}"), \
            open(outdir / log_name, "w", encoding="utf-8", errors="replace") as fh:
        try:
            proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env)
        except FileNotFoundError as e:
            raise MinerUError(f"mineru-kit을 찾을 수 없다: {cmd[0]} (--mineru 또는 PAPERPARSE_MINERU)", exe=cmd[0]) from e
        t0 = last = time.monotonic()
        watch = LogWatcher(outdir / log_name)
        try:
            if on_tick is not None:
                on_tick({"elapsed": 0.0, "pages_done": 0, "pages_total": total, "step": None})
            while True:
                try:
                    rc = proc.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if on_tick is not None and time.monotonic() - last >= tick:
                    last = time.monotonic()
                    fh.flush()
                    on_tick({"elapsed": round(last - t0, 1), "pages_total": total, **watch.poll()})
        except BaseException:
            _kill_tree(proc)
            raise
    result = {p: outdir / f"{p.stem}.zip" for p in pdfs if (outdir / f"{p.stem}.zip").exists()}
    if not result:
        raise MinerUError(f"MinerU 실패(exit {rc}). 기록: {outdir / log_name}", exit_code=rc, log=str(outdir / log_name))
    return result


def load(zip_path: Path) -> dict:
    from .importers.mineru_pdf import load_structured

    return load_structured(zip_path)


def read_image(zip_path: Path, name: str) -> bytes | None:
    with zipfile.ZipFile(zip_path) as zf:
        try:
            return zf.read(name)
        except KeyError:
            return None
