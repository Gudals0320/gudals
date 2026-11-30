r"""LaTeX 수식 다듬기. MinerU·LaTeXML 수식을 XeLaTeX(amsmath)가 오류 없이 조판하도록 고치고, 식 번호(\tag)를 떼어 낸다.

고치는 것: 제어 문자, 짝 없는 중괄호, 짝 안 맞는 \left/\right, 맨 위 단계의 &·\\(aligned/gathered로 감쌈),
align·gather·eqnarray 같은 바깥 환경(aligned/gathered로), 열 지정이 없는 array, 이중 첨자(x_a_b), 빈 첨자, %·#, 수식 속 한글(\text로),
흔한 유니코드 기호(× → \times). 고칠 수 없으면(환경 짝이 깨짐) None.
"""
from __future__ import annotations

import re

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ufffd]")
_HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]+(?:\s+[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]+)*")
_CMD = re.compile(r"\\([a-zA-Z]+)")
_ENV = re.compile(r"\\(begin|end)\s*\{([a-zA-Z*]+)\}")
OUTER_ENVS = {"align": "aligned", "align*": "aligned", "eqnarray": "aligned", "eqnarray*": "aligned",
              "flalign": "aligned", "flalign*": "aligned", "alignat": "alignedat", "alignat*": "alignedat",
              "gather": "gathered", "gather*": "gathered", "multline": "gathered", "multline*": "gathered",
              "equation": None, "equation*": None, "displaymath": None, "math": None}
KNOWN_ENVS = {"array", "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix", "smallmatrix", "cases",
              "aligned", "alignedat", "gathered", "split", "subarray", "rcases", "dcases"} | set(OUTER_ENVS)
UNICODE = {
    "×": r"\times ", "·": r"\cdot ", "−": "-", "±": r"\pm ", "∓": r"\mp ", "÷": r"\div ", "≤": r"\leq ", "≥": r"\geq ",
    "≠": r"\neq ", "≈": r"\approx ", "∼": r"\sim ", "≃": r"\simeq ", "≡": r"\equiv ", "∝": r"\propto ", "∞": r"\infty ",
    "∂": r"\partial ", "∇": r"\nabla ", "∑": r"\sum ", "∏": r"\prod ", "∫": r"\int ", "√": r"\surd ", "→": r"\rightarrow ",
    "←": r"\leftarrow ", "↔": r"\leftrightarrow ", "⇒": r"\Rightarrow ", "⇐": r"\Leftarrow ", "⇔": r"\Leftrightarrow ",
    "∈": r"\in ", "∉": r"\notin ", "⊂": r"\subset ", "⊆": r"\subseteq ", "∪": r"\cup ", "∩": r"\cap ", "∅": r"\emptyset ",
    "∀": r"\forall ", "∃": r"\exists ", "°": r"^{\circ}", "′": "'", "″": "''", "…": r"\ldots ", "⋯": r"\cdots ",
    "∘": r"\circ ", "⊗": r"\otimes ", "⊕": r"\oplus ", "⊙": r"\odot ", "†": r"\dagger ", "‖": r"\| ", "∣": r"\mid ",
    "⟨": r"\langle ", "⟩": r"\rangle ", "ℓ": r"\ell ", "ℏ": r"\hbar ", "Å": r"\mathring{A}", "µ": r"\mu ",
    "α": r"\alpha ", "β": r"\beta ", "γ": r"\gamma ", "δ": r"\delta ", "ε": r"\varepsilon ", "ϵ": r"\epsilon ",
    "ζ": r"\zeta ", "η": r"\eta ", "θ": r"\theta ", "ϑ": r"\vartheta ", "ι": r"\iota ", "κ": r"\kappa ", "λ": r"\lambda ",
    "μ": r"\mu ", "ν": r"\nu ", "ξ": r"\xi ", "π": r"\pi ", "ρ": r"\rho ", "σ": r"\sigma ", "ς": r"\varsigma ",
    "τ": r"\tau ", "υ": r"\upsilon ", "φ": r"\phi ", "ϕ": r"\phi ", "χ": r"\chi ", "ψ": r"\psi ", "ω": r"\omega ",
    "Γ": r"\Gamma ", "Δ": r"\Delta ", "Θ": r"\Theta ", "Λ": r"\Lambda ", "Ξ": r"\Xi ", "Π": r"\Pi ", "Σ": r"\Sigma ",
    "Υ": r"\Upsilon ", "Φ": r"\Phi ", "Ψ": r"\Psi ", "Ω": r"\Omega ", "Ω": r"\Omega ",
    "\u00a0": " ", "\u2009": r"\, ", "\u2002": " ", "\u2003": r"\quad ", "\u200b": "",
}


def _group_end(s: str, i: int) -> int:
    """s[i] == '{'일 때 짝 맞는 '}'의 위치(없으면 -1)."""
    depth, j = 0, i
    while j < len(s):
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def split_tag(tex: str) -> tuple[str, str | None]:
    r"""\tag{…}·\tag*{…}를 떼어 내고 (본문, 마지막 번호)."""
    tag = None
    out, i = [], 0
    while True:
        m = re.compile(r"\\tag\*?\s*(?=\{)").search(tex, i)
        if not m:
            out.append(tex[i:])
            break
        e = _group_end(tex, m.end())
        if e < 0:
            out.append(tex[i:])
            break
        out.append(tex[i:m.start()])
        tag = tex[m.end() + 1:e].strip()
        i = e + 1
    body = "".join(out)
    body = re.sub(r"\\(?:label\s*\{[^{}]*\}|nonumber\b|notag\b)", "", body)
    return body.strip(), tag


def _balance_braces(s: str) -> str:
    out, depth, i = [], 0, 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append(s[i:i + 2])
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0:
                i += 1
                continue  # 짝 없는 닫는 괄호는 버린다
            depth -= 1
        out.append(c)
        i += 1
    return "".join(out) + "}" * depth


def _fix_left_right(s: str) -> str:
    lefts = len(re.findall(r"\\left(?![a-zA-Z])", s))
    rights = len(re.findall(r"\\right(?![a-zA-Z])", s))
    if lefts == rights:
        return s
    s = re.sub(r"\\(?:left|right|middle)(?![a-zA-Z])\s*\.", "", s)
    return re.sub(r"\\(?:left|right|middle)(?![a-zA-Z])\s*", "", s)


def _envs(s: str) -> tuple[str, bool]:
    """바깥 환경을 aligned/gathered로 바꾸고, 열 지정 없는 array를 고친다. (글, 환경 짝이 맞는지)."""
    stack = []
    for m in _ENV.finditer(s):
        kind, name = m.groups()
        if kind == "begin":
            stack.append(name)
        elif not stack or stack.pop() != name:
            return s, False
    if stack:
        return s, False

    def rename(m: re.Match) -> str:
        kind, name = m.groups()
        if name not in KNOWN_ENVS:
            return m.group(0)
        new = OUTER_ENVS.get(name, name)
        return "" if new is None else f"\\{kind}{{{new}}}"

    s = _ENV.sub(rename, s)
    # alignedat은 열 수 인자가 있어야 한다
    s = re.sub(r"\\begin\{alignedat\}(?!\s*\{)", r"\\begin{alignedat}{9}", s)

    def array_spec(m: re.Match) -> str:
        rest = s[m.end():]
        if rest.lstrip().startswith("{"):
            return m.group(0)
        end = rest.find("\\end{array}")
        body = rest[:end if end >= 0 else len(rest)]
        cols = max((row.count("&") for row in body.split("\\\\")), default=0) + 1
        return m.group(0) + "{" + "c" * cols + "}"

    s = re.sub(r"\\begin\{array\}", array_spec, s)
    return s, True


def _scripts(s: str) -> str:
    """이중 첨자(x_a_b, x^a^b)에 {}를 끼우고, 빈 첨자(x_ 뒤가 } & \\ 끝)에 {}를 넣는다."""
    out, i, used = [], 0, set()
    n = len(s)

    def arg_end(j: int) -> int:
        while j < n and s[j] == " ":
            j += 1
        if j >= n:
            return j
        if s[j] == "{":
            e = _group_end(s, j)
            return e + 1 if e >= 0 else n
        if s[j] == "\\":
            m = _CMD.match(s, j)
            return m.end() if m else j + 2
        return j + 1

    while i < n:
        c = s[i]
        if c in "_^":
            j = i + 1
            while j < n and s[j] == " ":
                j += 1
            if j >= n or s[j] in "}&$" or s.startswith("\\\\", j) or s[j] in "_^":
                out.append(c + "{}")
                i += 1
                used.add(c)
                continue
            if c in used:
                out.append("{}")
                used = set()
            used.add(c)
            e = arg_end(i + 1)
            out.append(s[i:e])
            i = e
            continue
        if c == " ":
            out.append(c)
            i += 1
            continue
        if c == "'":
            out.append(c)
            i += 1
            continue
        used = set()
        if c == "\\" and i + 1 < n:
            m = _CMD.match(s, i)
            e = m.end() if m else i + 2
            out.append(s[i:e])
            i = e
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _toplevel(s: str) -> tuple[bool, bool]:
    """(맨 위 단계에 &가 있는지, \\가 있는지)."""
    amp = brk = False
    depth = env = 0
    i = 0
    while i < len(s):
        if s.startswith("\\begin", i):
            env += 1
            i += 6
            continue
        if s.startswith("\\end", i):
            env -= 1
            i += 4
            continue
        c = s[i]
        if c == "\\":
            if s.startswith("\\\\", i) and depth == 0 and env == 0:
                brk = True
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == "&" and depth == 0 and env == 0:
            amp = True
        i += 1
    return amp, brk


def _unicode(s: str) -> str:
    s = _HANGUL.sub(lambda m: "\\text{" + m.group(0) + "}", s)
    return "".join(UNICODE.get(c, c) for c in s)


def sanitize(tex: str) -> str | None:
    r"""수식 본문(\tag 뗀 것)을 XeLaTeX가 받는 꼴로. 고칠 수 없으면 None."""
    s = _CTRL.sub(" ", tex).replace("\n", " ").strip()
    s = re.sub(r"(?<!\\)\$", "", s)
    s = re.sub(r"(?<!\\)%", r"\\%", s)
    s = re.sub(r"(?<!\\)#", r"\\#", s)
    s = _unicode(s)
    s = _balance_braces(s)
    s, ok = _envs(s)
    if not ok:
        return None
    s = _fix_left_right(s)
    s = _scripts(s)
    amp, brk = _toplevel(s)
    if amp:
        s = "\\begin{aligned}" + s + "\\end{aligned}"
    elif brk:
        s = "\\begin{gathered}" + s + "\\end{gathered}"
    return s.strip() or None


def commands(tex: str) -> set[str]:
    r"""수식에 쓰인 명령 이름들(\providecommand 대비용)."""
    return set(_CMD.findall(tex))
