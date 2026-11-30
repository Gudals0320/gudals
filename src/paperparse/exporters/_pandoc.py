"""pandoc 부르기: JSON AST → 다른 형식, LaTeX 수식 묶음 → Typst 수식."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from ..errors import PandocMissing, PaperparseError

_API: list[int] | None = None
_SEP = "PPSEPARATOR7731"
_NONASCII_WORD = re.compile(r"[^\x00-\x7f\u0370-\u03ff\u2000-\u2bff]{2,}|[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]+")


def exe(pandoc: str | None = None) -> str:
    p = shutil.which(pandoc or "pandoc")
    if not p:
        raise PandocMissing("pandoc이 없다(PATH). 이 출력 형식에는 pandoc이 필요하다", tool="pandoc")
    return p


def api_version(pandoc: str | None = None) -> list[int]:
    global _API
    if _API is None:
        out = subprocess.run([exe(pandoc), "-f", "markdown", "-t", "json"], input=b"x", capture_output=True, check=True)
        _API = json.loads(out.stdout)["pandoc-api-version"]
    return _API


def run(ast_blocks: list, to: str, *, meta: dict | None = None, out: Path | None = None, extra: list[str] = (),
        pandoc: str | None = None, cwd: Path | None = None) -> str:
    """블록 목록(AST) → to 형식. out이 있으면 파일로 쓰고 ""를 돌려준다."""
    doc = {"pandoc-api-version": api_version(pandoc), "meta": meta or {}, "blocks": ast_blocks}
    cmd = [exe(pandoc), "-f", "json", "-t", to, "--wrap=none", *extra]
    if out is not None:
        cmd += ["-o", str(out)]
    p = subprocess.run(cmd, input=json.dumps(doc, ensure_ascii=False).encode("utf-8"), capture_output=True, cwd=cwd)
    if p.returncode != 0:
        raise PaperparseError(f"pandoc 실패({to}): {p.stderr.decode('utf-8', 'replace')[:500]}", code="pandoc_failed")
    return p.stdout.decode("utf-8")


def prep_tex(tex: str) -> str:
    """Typst로 바꾸기 전: 한글처럼 여러 글자 비라틴 낱말은 \\text{}로(Typst 수식은 여러 글자를 변수로 읽는다)."""
    return _NONASCII_WORD.sub(lambda m: r"\text{" + m.group(0) + "}", tex)


def tex_to_typst(items: list[tuple[str, bool]], pandoc: str | None = None) -> list[str | None]:
    """LaTeX 수식들 → Typst 수식 본문($ 없이). texmath가 못 읽은 것은 None."""
    if not items:
        return []
    uniq: dict[tuple[str, bool], int] = {}
    for it in items:
        uniq.setdefault(it, len(uniq))
    blocks = []
    for tex, display in uniq:
        blocks.append({"t": "Para", "c": [{"t": "Math", "c": [{"t": "DisplayMath" if display else "InlineMath"}, prep_tex(tex)]}]})
        blocks.append({"t": "Para", "c": [{"t": "Str", "c": _SEP}]})
    out = run(blocks, "typst", pandoc=pandoc)
    pieces = [p.strip() for p in out.split(_SEP)]
    conv: list[str | None] = []
    for p in pieces[:len(uniq)]:
        if len(p) >= 2 and p.startswith("$") and p.endswith("$") and not p.startswith("\\$"):
            conv.append(p[1:-1].strip())
        else:
            conv.append(None)
    while len(conv) < len(uniq):
        conv.append(None)
    return [conv[uniq[it]] for it in items]
