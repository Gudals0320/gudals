"""로컬 MinerU(mineru-kit)를 별도 가상환경에서 부른다. 결과는 zip(markdown, structured_content.json, images/)."""
from __future__ import annotations

import json
import os
import subprocess
import zipfile
from pathlib import Path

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


class MinerUError(RuntimeError):
    pass


def run(pdfs: list[Path], outdir: Path, *, exe: Path | None = None, tier: str = "standard",
        ocr_mode: str = "auto", pages: str | None = None, log_name: str = "mineru.log") -> dict[Path, Path]:
    """PDF 여러 개를 한 프로세스로 처리한다(모델 적재 1회). {pdf: zip 경로}를 돌려준다."""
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
    with open(outdir / log_name, "w", encoding="utf-8", errors="replace") as fh:
        rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env).returncode
    result = {p: outdir / f"{p.stem}.zip" for p in pdfs if (outdir / f"{p.stem}.zip").exists()}
    if not result:
        raise MinerUError(f"MinerU 실패(exit {rc}). 기록: {outdir / log_name}")
    return result


def load(zip_path: Path) -> dict:
    with zipfile.ZipFile(zip_path) as zf:
        return json.loads(zf.read("structured_content.json"))


def read_image(zip_path: Path, name: str) -> bytes | None:
    with zipfile.ZipFile(zip_path) as zf:
        try:
            return zf.read(name)
        except KeyError:
            return None
