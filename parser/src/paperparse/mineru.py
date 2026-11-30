"""로컬 MinerU(mineru-kit)를 별도 가상환경에서 부른다. 결과는 zip(markdown, structured_content.json, images/)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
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


def _stage(pdfs: list[Path], tmp: Path) -> dict[Path, Path]:
    """입력을 짧은 임시 폴더에 짧은 이름(in0.pdf, in1.pdf …)으로 걸어 둔다(하드링크, 안 되면 복사)."""
    staged = {}
    for i, p in enumerate(pdfs):
        s = tmp / f"in{i}{p.suffix.lower()}"
        try:
            os.link(p, s)
        except OSError:
            try:
                shutil.copy2(p, s)
            except OSError as e:
                raise MinerUError(f"입력을 작업 폴더로 옮기지 못했다({e}): {p}", pdf=str(p)) from e
        staged[p] = s
    return staged


def _move(src: Path, dst: Path) -> None:
    try:
        os.replace(src, dst)
    except OSError:  # 다른 드라이브
        shutil.copy2(src, dst)


def run(pdfs: list[Path], outdir: Path, *, exe: Path | None = None, tier: str = "standard",
        ocr_mode: str = "auto", pages: str | None = None, log_name: str = "mineru.log",
        on_tick: Callable[[dict], None] | None = None, tick: float = 5.0) -> dict[Path, Path]:
    """PDF 여러 개를 한 프로세스로 처리한다(모델 적재 1회). {pdf: zip 경로}를 돌려준다(zip은 outdir/in<i>.zip).
    on_tick({elapsed, pages_done, pages_total, step})를 tick초마다 부른다(GPU 잠금을 잡은 뒤). on_tick이 예외를 던지면
    (작업 취소) MinerU 프로세스를 끝내고 그 예외를 다시 던진다.
    mineru-kit은 결과를 -o 폴더 안 임시 폴더와 <입력 stem>.zip으로 쓴다. 깊은 작업 폴더나 긴 파일 이름이면 Windows 경로
    한도(260자)를 넘겨 실패하므로, 짧은 임시 폴더에서 짧은 이름으로 돌리고 zip만 outdir로 옮긴다. 기록은 outdir에 남는다."""
    outdir.mkdir(parents=True, exist_ok=True)
    stems = [p.stem for p in pdfs]
    if len(set(pdfs)) != len(pdfs):
        raise MinerUError("같은 PDF가 한 번에 두 번 들어왔다: " + ", ".join(stems))
    for i in range(len(pdfs)):  # 앞 실행이 남긴 zip(이번에 실패한 것을 묵은 결과로 잡지 않게)
        (outdir / f"in{i}.zip").unlink(missing_ok=True)
    # GPU는 한 프로세스만: 서버 대기열과 CLI가 같은 잠금 파일(<PAPERPARSE_HOME>/gpu.lock)을 기다린다
    counts = [page_count(p) for p in pdfs]
    total = sum(counts) if counts and all(c is not None for c in counts) else None
    env = os.environ | {"MINERU_TELEMETRY_DISABLED": "1", "PYTHONUTF8": "1", "TRITON_DEFAULT_FP_FUSION": "1",
                        "HF_HUB_DISABLE_TELEMETRY": "1"}
    tmp = Path(tempfile.mkdtemp(prefix="pp-mineru-"))
    try:
        staged = _stage(pdfs, tmp)
        names = [staged[p] for p in pdfs]
        target = names[0].with_suffix(".zip") if len(names) == 1 else tmp
        cmd = [str(exe or default_exe()), "parse", *map(str, names), "-o", str(target), "-f", "zip", "--tier", tier]
        if ocr_mode != "auto":
            cmd += ["--ocr-mode", ocr_mode]
        if pages:
            cmd += ["-p", pages]
        rc = _run_locked(cmd, env, outdir, log_name, stems, total, on_tick, tick)
        result = {}
        for i, p in enumerate(pdfs):
            z = staged[p].with_suffix(".zip")
            if z.exists():
                _move(z, outdir / f"in{i}.zip")
                result[p] = outdir / f"in{i}.zip"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not result:
        raise MinerUError(f"MinerU 실패(exit {rc}). 기록: {outdir / log_name}", exit_code=rc, log=str(outdir / log_name))
    return result


def _run_locked(cmd: list[str], env: dict, outdir: Path, log_name: str, stems: list[str], total: int | None,
                on_tick: Callable[[dict], None] | None, tick: float) -> int:
    """GPU 잠금을 잡고 mineru-kit을 돌려 종료 코드를 돌려준다(on_tick이 던지면 프로세스를 끝내고 다시 던진다)."""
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
    return rc


def load(zip_path: Path) -> dict:
    from .importers.mineru_pdf import load_structured

    return load_structured(zip_path)


def read_image(zip_path: Path, name: str) -> bytes | None:
    with zipfile.ZipFile(zip_path) as zf:
        try:
            return zf.read(name)
        except KeyError:
            return None
