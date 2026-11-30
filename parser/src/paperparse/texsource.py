r"""LaTeX 원본(arXiv e-print, 로컬 .tex·폴더·zip·tar.gz) 다루기: 안전하게 풀기, 주 파일 찾기, \input 펼치기,
pandoc이 막히는 구문 걷기, 참고문헌(.bbl) 읽기, pandoc JSON AST 얻기.

아무것도 실행하지 않는다. tar는 tarfile의 data 거르개로 풀고(절대 경로·..·바깥 링크·장치 파일 거부), zip은 이름을 검사해 직접 쓴다.
pandoc은 --sandbox(명령줄의 입력 말고는 파일을 읽지 않음)와 시간 제한으로 부른다. \input은 여기서 펼친다(원본 폴더 밖은 읽지 않음).
"""
from __future__ import annotations

import gzip
import io
import json
import re
import shutil
import subprocess
import tarfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .errors import LatexConversionFailed, PandocMissing, UnsupportedInput

MAX_FILES = 5000
MAX_BYTES = 400 * 1024 * 1024  # 풀었을 때 합
MAX_TEX = 8 * 1024 * 1024  # 펼친 본문
PANDOC_TIMEOUT = 90
ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar", ".zip", ".gz")
IMAGE_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps")
# pandoc이 오래 걸리거나 멈추는 그림 환경(tikz, pgfplots 등)과 줄 단위로 지울 설정 명령
DROP_ENVS = ("tikzpicture", "pgfpicture", "tikzcd", "axis", "semilogyaxis", "semilogxaxis", "loglogaxis", "forest",
             "pspicture", "picture", "asy", "dot2tex", "circuitikz")
DROP_LINES = ("usepackage", "RequirePackage", "newcolumntype", "usetikzlibrary", "usepgfplotslibrary", "tikzset",
              "tikzstyle", "pgfplotsset", "pgfdeclarelayer", "pgfsetlayers", "graphicspath", "DeclareGraphicsExtensions",
              "hypersetup", "definecolor", "captionsetup", "setlength", "addtolength", "pagestyle", "thispagestyle",
              "bibliographystyle", "newtheoremstyle")


@dataclass
class Source:
    """풀어 둔 LaTeX 원본."""

    root: Path
    main: Path
    tex: str  # 펼치고 걷어 낸 본문(참고문헌 뺌)
    bib_items: list[tuple[str, str | None, str]] = field(default_factory=list)  # (key, 선택 이름표, TeX 글)
    graphics_paths: list[str] = field(default_factory=list)
    removed: dict = field(default_factory=dict)  # {"tikzpicture": 3, ...}
    files: int = 0
    display_envs: int = 0  # 원본의 표시 수식 수(품질 문턱용)


def _sniff(path: Path) -> str:
    with open(path, "rb") as fh:
        head = fh.read(512)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        return "zip"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    return "text"


def _check_members(sizes: list[int], what: str) -> None:
    if len(sizes) > MAX_FILES:
        raise UnsupportedInput(f"{what}: 파일이 너무 많다({len(sizes)}개)", files=len(sizes))
    if sum(sizes) > MAX_BYTES:
        raise UnsupportedInput(f"{what}: 풀면 너무 크다({sum(sizes) // 2**20}MB)", bytes=sum(sizes))


def _safe_name(name: str) -> str | None:
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"[A-Za-z]:", name):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def unpack(src: Path, dest: Path) -> Path:
    """원본(폴더 제외)을 dest(새로 만듦)에 푼다. .tex 하나는 그대로 복사, gzip 한 겹은 main.tex로. dest를 돌려준다."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    kind = _sniff(src)
    if kind == "pdf":
        raise UnsupportedInput(f"LaTeX 원본이 아니라 PDF다: {src}", input=str(src))
    if kind == "zip":
        with zipfile.ZipFile(src) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            _check_members([i.file_size for i in infos], src.name)
            for i in infos:
                name = _safe_name(i.filename)
                if name is None or (i.external_attr >> 16) & 0o170000 == 0o120000:  # 위험한 이름·심볼릭 링크는 건너뜀
                    continue
                out = dest / name
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(i) as r, open(out, "wb") as w:
                    shutil.copyfileobj(r, w)
        return dest
    if kind in ("gzip", "tar"):
        try:
            with tarfile.open(src) as tf:
                members = tf.getmembers()
                _check_members([m.size for m in members if m.isfile()], src.name)
                tf.extractall(dest, filter="data")
            return dest
        except tarfile.ReadError:
            if kind == "tar":
                raise UnsupportedInput(f"tar를 읽을 수 없다: {src}", input=str(src)) from None
        except tarfile.FilterError as e:
            raise UnsupportedInput(f"위험한 경로가 든 묶음이다({e}): {src}", input=str(src)) from None
        with gzip.open(src, "rb") as g:  # gzip 한 겹(.tex 하나)
            data = g.read(MAX_TEX + 1)
        if len(data) > MAX_TEX:
            raise UnsupportedInput(f"LaTeX 파일이 너무 크다: {src}", input=str(src))
        if data.startswith(b"%PDF"):
            raise UnsupportedInput(f"LaTeX 원본이 아니라 PDF다: {src}", input=str(src))
        (dest / "main.tex").write_bytes(data)
        return dest
    shutil.copy2(src, dest / (src.name if src.suffix.lower() in (".tex", ".ltx", ".latex") else "main.tex"))
    return dest


def read_tex(p: Path) -> str:
    data = p.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def strip_comments(s: str) -> str:
    s = re.sub(r"(?<!\\)%.*", "", s)
    return re.sub(r"\\begin\{comment\}.*?\\end\{comment\}", "", s, flags=re.S)


def find_main(root: Path) -> Path | None:
    """\\documentclass와 \\begin{document}가 있는 .tex. 여럿이면 main/ms/paper 이름, 그다음 큰 것."""
    cands = []
    for p in sorted(root.rglob("*.tex")) + sorted(root.rglob("*.ltx")):
        try:
            s = strip_comments(read_tex(p))
        except OSError:
            continue
        if re.search(r"\\documentclass", s) and "\\begin{document}" in s:
            pref = 0 if p.stem.lower() in ("main", "ms", "paper", "article", "manuscript") else 1
            cands.append((pref, len(p.relative_to(root).parts), -len(s), p))
    return min(cands)[3] if cands else None


def _inside(root: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


_INPUT = re.compile(r"\\(input|include|subfile)\s*(?:\{([^{}]*)\}|([^\s{}\\]+\.tex))|\\(sub)?import\s*\{([^{}]*)\}\s*\{([^{}]*)\}")


def _resolve(root: Path, base: Path, name: str) -> Path | None:
    name = name.strip().strip('"')
    if not name:
        return None
    for d in (base, root):
        for cand in (d / name, d / (name + ".tex")):
            if cand.is_file() and _inside(root, cand):
                return cand
    return None


def flatten(main: Path, root: Path) -> tuple[str, int]:
    """\\input·\\include·\\subfile·\\import를 펼친 본문과 펼친 파일 수."""
    seen: set[Path] = set()

    def expand(p: Path, depth: int) -> str:
        seen.add(p.resolve())
        s = strip_comments(read_tex(p))

        def rep(m: re.Match) -> str:
            if depth >= 12:
                return ""
            if m.group(1):
                f = _resolve(root, p.parent, m.group(2) or m.group(3) or "")
            else:
                f = _resolve(root, (p.parent / m.group(5)) if m.group(4) else (root / m.group(5)), m.group(6))
            if f is None or f.suffix.lower() in (".sty", ".cls") or f.resolve() in seen:
                return ""
            inner = expand(f, depth + 1)
            if f.suffix.lower() == ".tex" and "\\begin{document}" in inner:  # subfile 문서는 몸통만
                m2 = re.search(r"\\begin\{document\}(.*)\\end\{document\}", inner, re.S)
                inner = m2.group(1) if m2 else inner
            return "\n" + inner + "\n"

        return _INPUT.sub(rep, s)

    text = expand(main, 0)
    if len(text) > MAX_TEX:
        raise UnsupportedInput(f"LaTeX 본문이 너무 크다({len(text) // 1024}KB)", input=str(main))
    return text, len(seen)


def _drop_env(s: str, env: str) -> tuple[str, int]:
    pat = re.compile(r"\\begin\{" + re.escape(env) + r"\}.*?\\end\{" + re.escape(env) + r"\}", re.S)
    return pat.subn("", s)


def drop_command(tex: str, name: str) -> tuple[str, int]:
    """\\name과 뒤따르는 인자들([...], {...}, 중괄호 짝을 센다)을 지운다."""
    pat = re.compile(r"\\" + re.escape(name) + r"(?![A-Za-z])")
    out, pos, n = [], 0, 0
    for m in pat.finditer(tex):
        if m.start() < pos:
            continue
        j = m.end()
        while True:
            k = j
            while k < len(tex) and tex[k] in " \t\n":
                k += 1
            if k < len(tex) and tex[k] in "[{":
                j = _balanced(tex, k, tex[k], "]" if tex[k] == "[" else "}")
            else:
                break
        out.append(tex[pos:m.start()])
        pos, n = j, n + 1
    out.append(tex[pos:])
    return "".join(out), n


def _skip_ws(s: str, i: int) -> int:
    while i < len(s) and s[i].isspace():
        i += 1
    return i


def norm_colspec(spec: str) -> str:
    """tabular 열 지정을 pandoc이 읽는 꼴(l c r p{} |)로. 사용자 열 형식(\\newcolumntype)은 c, X는 l, >{…}·@{…}는 버린다."""
    out, i = [], 0
    while i < len(spec):
        ch = spec[i]
        if ch.isspace():
            i += 1
        elif ch in "lcr|":
            out.append(ch)
            i += 1
        elif ch in "@!><":
            j = _skip_ws(spec, i + 1)
            i = _balanced(spec, j, "{", "}") if j < len(spec) and spec[j] == "{" else j
        elif ch == "*":
            j = _skip_ws(spec, i + 1)
            if j < len(spec) and spec[j] == "{":
                e = _balanced(spec, j, "{", "}")
                k = _skip_ws(spec, e)
                if k < len(spec) and spec[k] == "{":
                    e2 = _balanced(spec, k, "{", "}")
                    try:
                        n = max(0, min(50, int(spec[j + 1:e - 1].strip())))
                    except ValueError:
                        n = 1
                    out.append(norm_colspec(spec[k + 1:e2 - 1]) * n)
                    i = e2
                    continue
                i = e
            else:
                i = j
        elif ch in "pmb" and _skip_ws(spec, i + 1) < len(spec) and spec[_skip_ws(spec, i + 1)] == "{":
            j = _skip_ws(spec, i + 1)
            e = _balanced(spec, j, "{", "}")
            out.append("p" + spec[j:e])
            i = e
        elif ch.isalpha():
            out.append("l" if ch == "X" else "c")
            j = _skip_ws(spec, i + 1)
            i = _balanced(spec, j, "{", "}") if j < len(spec) and spec[j] == "{" else i + 1
        else:
            i += 1
    return "".join(out) or "l"


_TABULAR = re.compile(r"\\begin\{(tabular\*?|tabularx|tabulary|longtable)\}")


def norm_tabulars(tex: str) -> tuple[str, int]:
    """\\begin{tabular}{…}·tabularx·tabular*·\\multicolumn의 열 지정을 고친다."""
    out, pos, n = [], 0, 0
    for m in _TABULAR.finditer(tex):
        if m.start() < pos:
            continue
        env = m.group(1)
        j = m.end()
        if env in ("tabular*", "tabularx", "tabulary"):  # 폭 인자
            k = _skip_ws(tex, j)
            if k < len(tex) and tex[k] == "{":
                j = _balanced(tex, k, "{", "}")
        k = _skip_ws(tex, j)
        if k < len(tex) and tex[k] == "[":
            k = _skip_ws(tex, _balanced(tex, k, "[", "]"))
        if k >= len(tex) or tex[k] != "{":
            continue
        e = _balanced(tex, k, "{", "}")
        if "#" in tex[k:e]:  # 매크로 정의 속(\newcommand의 인자)은 그대로
            continue
        name = "longtable" if env == "longtable" else "tabular"
        out.append(tex[pos:m.start()] + "\\begin{" + name + "}{" + norm_colspec(tex[k + 1:e - 1]) + "}")
        pos, n = e, n + 1
    out.append(tex[pos:])
    tex = "".join(out)
    tex = re.sub(r"\\end\{(tabular\*|tabularx|tabulary)\}", r"\\end{tabular}", tex)

    def mc(m: re.Match) -> str:
        return m.group(1) + "{" + norm_colspec(m.group(2)) + "}"

    tex = re.sub(r"(\\multicolumn\s*\{[^{}]*\}\s*)\{((?:[^{}]|\{[^{}]*\})*)\}", mc, tex)
    return tex, n


def unwrap_boxes(tex: str) -> tuple[str, int]:
    """\\resizebox{w}{h}{X}·\\scalebox{s}[v]{X}·\\adjustbox{…}{X}에서 X만 남긴다(pandoc이 안의 표를 버린다)."""
    n = 0
    for cmd, nargs in (("resizebox", 2), ("resizebox*", 2), ("scalebox", 1), ("adjustbox", 1), ("rotatebox", 1)):
        pat = re.compile(r"\\" + re.escape(cmd) + r"(?![A-Za-z*])")
        out, pos = [], 0
        for m in pat.finditer(tex):
            if m.start() < pos:
                continue
            j, ok = m.end(), True
            for _ in range(nargs):
                j = _skip_ws(tex, j)
                if j < len(tex) and tex[j] == "[":
                    j = _skip_ws(tex, _balanced(tex, j, "[", "]"))
                if j >= len(tex) or tex[j] != "{":
                    ok = False
                    break
                j = _balanced(tex, j, "{", "}")
            j = _skip_ws(tex, j)
            if j < len(tex) and tex[j] == "[":
                j = _skip_ws(tex, _balanced(tex, j, "[", "]"))
            if not ok or j >= len(tex) or tex[j] != "{":
                continue
            out.append(tex[pos:m.start()])
            pos, n = j, n + 1  # 마지막 인자의 { 부터 남긴다(묶음 그대로)
        out.append(tex[pos:])
        tex = "".join(out)
    tex, k = re.subn(r"\\(begin|end)\{adjustbox\}(\{[^{}]*\})?", "", tex)
    return tex, n + k


def mark_tables(tex: str) -> tuple[str, int]:
    """table 환경을 표시 문단(PPTBEGINX, PPTENDX)으로 풀고 \\caption을 PPTCAP 표시 문단으로 바꾼다.
    pandoc은 캡션이 여럿이거나 center·minipage 속이면 표와 캡션을 잇지 못한다(입력기가 잇는다)."""
    pat = re.compile(r"\\begin\{(table\*?)\}(\s*\[[^\]]*\])?(.*?)\\end\{\1\}", re.S)

    def caps(body: str) -> str:
        out, pos = [], 0
        labels = re.findall(r"\\label\s*\{([^{}]*)\}", body)
        k = 0
        for m in re.finditer(r"\\caption(?![A-Za-z])", body):
            if m.start() < pos:
                continue
            j = _skip_ws(body, m.end())
            if j < len(body) and body[j] == "[":
                j = _skip_ws(body, _balanced(body, j, "[", "]"))
            if j >= len(body) or body[j] != "{":
                continue
            e = _balanced(body, j, "{", "}")
            after = re.match(r"\s*\\label\s*\{([^{}]*)\}", body[e:])
            inside = re.search(r"\\label\s*\{([^{}]*)\}", body[j:e])
            lab = (inside or after).group(1) if (inside or after) else (labels[k] if k < len(labels) else "")
            k += 1
            text = re.sub(r"\\label\s*\{[^{}]*\}", "", body[j + 1:e - 1])
            out.append(body[pos:m.start()] + "\n\nPPTCAP\x01" + lab + "\x01X " + text + "\n\n")
            pos = e + (after.end() if after else 0)
        out.append(body[pos:])
        return "".join(out)

    n = 0

    def rep(m: re.Match) -> str:
        nonlocal n
        n += 1
        return "\n\nPPTBEGINX\n\n" + caps(m.group(3)) + "\n\nPPTENDX\n\n"

    return pat.sub(rep, tex), n


def clean(tex: str) -> tuple[str, dict]:
    """pandoc이 막히는 구문을 걷는다. 걷은 수를 함께 돌려준다."""
    removed: dict[str, int] = {}
    tex, _ = norm_tabulars(tex)
    tex, _ = mark_tables(tex)
    tex, n = unwrap_boxes(tex)
    if n:
        removed["resizebox"] = n
    for env in DROP_ENVS:
        tex, n = _drop_env(tex, env)
        if n:
            removed[env] = n
    for cmd in DROP_LINES:
        tex, n = drop_command(tex, cmd)
        if n:
            removed[cmd] = n
    tex, n = re.subn(r"\\appendix\b", "\n\nPPAPPENDIXX\n\n", tex)
    return tex, removed


def graphics_paths(tex: str) -> list[str]:
    m = re.search(r"\\graphicspath\s*\{((?:\s*\{[^{}]*\})+)\s*\}", tex)
    return re.findall(r"\{([^{}]*)\}", m.group(1)) if m else []


def _balanced(s: str, i: int, open_: str, close: str) -> int:
    """s[i] == open_ 일 때 짝이 되는 close 바로 뒤 위치."""
    depth = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(s)


def bib_items(bbl: str) -> list[tuple[str, str | None, str]]:
    """thebibliography 글 → [(key, 선택 이름표, 항목 TeX)]."""
    m = re.search(r"\\begin\{thebibliography\}(\{[^{}]*\})?(.*?)(\\end\{thebibliography\}|$)", bbl, re.S)
    if not m:
        return []
    body = m.group(2)
    items = []
    pos = [x.start() for x in re.finditer(r"\\bibitem\b", body)] + [len(body)]
    for a, b in zip(pos, pos[1:]):
        s = body[a + len("\\bibitem"):b]
        j = len(s) - len(s.lstrip())
        label = None
        if j < len(s) and s[j] == "[":
            e = _balanced(s, j, "[", "]")
            label = s[j + 1:e - 1].strip()
            j = e
        while j < len(s) and s[j].isspace():
            j += 1
        if j < len(s) and s[j] == "{":
            e = _balanced(s, j, "{", "}")
            key = s[j + 1:e - 1].strip()
            j = e
        else:
            continue
        text = s[j:].replace("\\newblock", " ").strip()
        items.append((key, label, text))
    return items


_BIB_CMD = re.compile(r"\\(bibliography|printbibliography|addbibresource)\b(\s*\[[^\]]*\])?(\s*\{[^{}]*\})?")


def take_bibliography(tex: str, root: Path, main: Path) -> tuple[str, list]:
    """본문의 참고문헌(\\bibliography 자리의 .bbl, 또는 thebibliography 환경)을 꺼내고 그 자리에 표시(PPBIBX)를 둔다."""
    items: list = []
    m = re.search(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", tex, re.S)
    if m:
        items = bib_items(m.group(0))
        tex = tex[:m.start()] + "\n\nPPBIBX\n\n" + tex[m.end():]
    else:
        bbls = [main.with_suffix(".bbl")] + sorted(root.rglob("*.bbl"))
        bbl = next((b for b in bbls if b.is_file() and _inside(root, b)), None)
        if bbl is not None:
            items = bib_items(read_tex(bbl))
    first = True

    def rep(mm: re.Match) -> str:
        nonlocal first
        if mm.group(1) == "addbibresource":
            return ""
        out = "\n\nPPBIBX\n\n" if first and "PPBIBX" not in tex else ""
        first = False
        return out

    tex = _BIB_CMD.sub(rep, tex)
    return tex, items


DISPLAY_ENV = re.compile(r"\\begin\{(equation|align|gather|multline|eqnarray|flalign|alignat|displaymath)\*?\}")


def count_display(tex: str) -> int:
    """원본 본문의 표시 수식 수(바깥 환경, \\[ \\], $$ $$)."""
    body = tex.split("\\begin{document}", 1)[-1]
    return (len(DISPLAY_ENV.findall(body)) + len(re.findall(r"(?<!\\)\\\[", body))
            + len(re.findall(r"(?<!\\)\$\$", body)) // 2)


def load(root: Path, main: Path | None = None) -> Source:
    """풀어 둔 폴더에서 주 파일을 찾아 펼치고 걷는다."""
    main = main or find_main(root)
    if main is None:
        raise LatexConversionFailed(f"주 .tex(\\documentclass와 \\begin{{document}})를 찾지 못했다: {root}", root=str(root))
    tex, nfiles = flatten(main, root)
    gpaths = graphics_paths(tex)
    display = count_display(tex)
    tex, items = take_bibliography(tex, root, main)
    tex, removed = clean(tex)
    return Source(root=root, main=main, tex=tex, bib_items=items, graphics_paths=gpaths, removed=removed,
                  files=nfiles, display_envs=display)


def pandoc_version(pandoc: str = "pandoc") -> str | None:
    try:
        out = subprocess.run([pandoc, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.match(r"pandoc(?:\.exe)? (\S+)", out)
    return m.group(1) if m else None


def pandoc_ast(tex: str, workdir: Path, *, pandoc: str = "pandoc", timeout: int = PANDOC_TIMEOUT,
               name: str = "_paperparse.tex") -> tuple[dict, float]:
    """LaTeX 글 → pandoc JSON AST(사전)와 걸린 초. --sandbox로 다른 파일을 읽지 않는다."""
    workdir.mkdir(parents=True, exist_ok=True)
    f = workdir / name
    f.write_text(tex, encoding="utf-8")
    t0 = time.perf_counter()
    try:
        res = subprocess.run([pandoc, "-f", "latex", "-t", "json", "--sandbox", name], cwd=workdir,
                             capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise LatexConversionFailed(f"pandoc 시간 초과({timeout}초)", timeout=timeout) from e
    except FileNotFoundError as e:
        raise PandocMissing(f"pandoc을 찾을 수 없다(PATH에 pandoc 필요): {pandoc}") from e
    finally:
        f.unlink(missing_ok=True)
    if res.returncode != 0:
        raise LatexConversionFailed("pandoc 실패: " + res.stderr.decode("utf-8", "replace")[-400:])
    return json.loads(res.stdout.decode("utf-8")), time.perf_counter() - t0


def is_latex_zip(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except (zipfile.BadZipFile, OSError):
        return False
    return "structured_content.json" not in names and any(n.lower().endswith(".tex") for n in names)


def is_latex_archive(path: Path) -> bool:
    """.tar.gz·.tgz·.tar·.gz(한 겹) 안에 LaTeX가 있는지."""
    try:
        with tarfile.open(path) as tf:
            return any(m.name.lower().endswith(".tex") for m in tf.getmembers()[:MAX_FILES])
    except (tarfile.TarError, OSError, EOFError):
        pass
    try:
        with gzip.open(path, "rb") as g:
            head = g.read(1 << 16)
    except (OSError, EOFError):
        return False
    return b"\\documentclass" in head or b"\\begin{document}" in head


def has_main_tex(folder: Path) -> bool:
    for p in list(folder.glob("*.tex"))[:200]:
        try:
            head = read_tex(p)[:200000]
        except OSError:
            continue
        if "\\documentclass" in head:
            return True
    return False


def archive_name(name: str) -> bool:
    n = name.lower()
    return n.endswith((".tar.gz", ".tgz", ".tar")) or (n.endswith(".gz") and not n.endswith(".pdf.gz"))


__all__ = ["Source", "unpack", "find_main", "flatten", "clean", "bib_items", "take_bibliography", "load",
           "pandoc_ast", "pandoc_version", "is_latex_zip", "is_latex_archive", "has_main_tex", "archive_name", "io"]
