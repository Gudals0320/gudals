"""모든 후보의 Markdown 산출물을 같은 기준으로 잰다.

- tokens: tiktoken o200k_base(Claude 토크나이저의 대용). 이미지 데이터는 [img]로 바꾼 뒤 센다.
- slim_tokens: HTML 속성(colspan/rowspan 제외)과 빈 줄을 걷어낸 뒤의 토큰 수(값싼 후처리의 효과).
- text_recall / text_precision: PDF 글자층 낱말과의 다중집합 겹침(수식·태그는 뺀다).
- eq_*: 손으로 옮긴 수식 정답(scholar golden) 또는 arXiv LaTeX 원본 수식과의 토큰 편집 정확도.
- headings: golden 절 제목 회수율. tables / figures: 산출물 속 개수와 정답 개수.
- max_repeat: 같은 12낱말 묶음이 가장 많이 반복된 횟수(VLM 반복 환각 탐지).
"""
import json, re, sys, tarfile, io, unicodedata
from collections import Counter
from pathlib import Path

import pymupdf
import tiktoken
import yaml
from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
GOLD = Path("D:/workspace/scholar/eval/golden")
ENC = tiktoken.get_encoding("o200k_base")

IMG_MD = re.compile(r"!\[[^\]]*\]\([^)]*\)")
IMG_HTML = re.compile(r"<img\b[^>]*>", re.I)
# 인라인 $...$는 한 줄 안에서만 짝짓는다(홀수 개의 $가 있으면 짝이 밀려 본문이 수식으로 잡히는 것을 막는다).
MATH = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|(?<![\\$])\$(?!\$)([^\n$]+?)(?<![\\$])\$(?!\$)", re.S)
# 진짜 태그만 지운다. 본문의 "<" 기호(예: "(< 1)")부터 다음 ">"까지 지워지는 것을 막는다.
TAG = re.compile(r"</?[a-zA-Z][^<>\n]*>")
ATTR = re.compile(r"<(\w+)\s+([^>]*)>")


def clean(md):
    md = IMG_MD.sub("[img]", md)
    return IMG_HTML.sub("[img]", md)


def slim(md):
    def keep(m):
        spans = re.findall(r'(?:colspan|rowspan)="?\d+"?', m.group(2))
        return "<" + m.group(1) + ("" if not spans else " " + " ".join(spans)) + ">"
    md = ATTR.sub(keep, md)
    md = re.sub(r"[ \t]+\n", "\n", md)
    return re.sub(r"\n{3,}", "\n\n", md)


def words(text):
    """라틴 낱말(3자 이상)과 한글 음절 2-gram. 한글은 띄어쓰기를 빼고 비교한다(글자층에 띄어쓰기가 없는 PDF가 있다)."""
    text = unicodedata.normalize("NFKC", text).lower()
    out = Counter(re.findall(r"[a-z]{3,}", text))
    for run in re.findall(r"[가-힣]+(?:\s+[가-힣]+)*", text):
        run = re.sub(r"\s+", "", run)
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    return out


def prose(md):
    md = MATH.sub(" ", md)
    md = TAG.sub(" ", md)
    return md.replace("[img]", " ")


def overlap(ref, out):
    inter = sum((ref & out).values())
    return inter / max(1, sum(ref.values())), inter / max(1, sum(out.values()))


# ---- LaTeX 토큰 정규화 ----
DROP_CMDS = r"\\(?:left|right|big|Big|bigg|Bigg|bigl|bigr|Bigl|Bigr|biggl|biggr|mathrm|text|textrm|textit|textbf|operatorname|mathit|mathbf|mathcal|mathbb|boldsymbol|bm|rm|it|bf|displaystyle|textstyle|limits|nolimits|mathsf|mathtt)\b"


def latex_tokens(s):
    s = re.sub(r"\\(?:tag|label)\*?\{[^}]*\}", "", s)
    s = re.sub(r"\\(?:nonumber|notag)\b", "", s)
    s = re.sub(r"\\(?:begin|end)\{[^}]*\}(\{[^}]*\})?", "", s)
    s = re.sub(r"\\[dt]frac\b", r"\\frac", s)
    s = re.sub(DROP_CMDS, "", s)
    s = re.sub(r"\\(?:,|;|:|!|quad|qquad| )", "", s)
    s = s.replace("\\\\", " ").replace("&", " ").replace("~", " ")
    s = s.replace("{", " ").replace("}", " ")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("×", "\\times").replace("−", "-").replace("·", "\\cdot")
    return re.findall(r"\\[A-Za-z]+|\\.|[^\s]", s)


def edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def math_segments(md):
    segs = []
    for m in MATH.finditer(md):
        body = next(g for g in m.groups() if g is not None)
        segs.append((bool(m.group(1) or m.group(2)), body))
    return segs


def best_eq_score(truth, segs):
    t = latex_tokens(truth)
    if not t:
        return None
    disp = [s for d, s in segs if d]
    cands = [s for _, s in segs]
    cands += [disp[i] + " " + disp[i + 1] for i in range(len(disp) - 1)]
    cands += [disp[i] + " " + disp[i + 1] + " " + disp[i + 2] for i in range(len(disp) - 2)]
    best = 0.0
    for c in cands:
        ct = latex_tokens(c)
        if abs(len(ct) - len(t)) > len(t):
            continue
        best = max(best, 1 - edit_distance(t, ct) / len(t))
    return max(0.0, best)


def tex_equations(tar_path):
    """arXiv 원본 tex의 표시 수식(equation/align 등, 별표 포함)을 뽑고 인자 없는 매크로를 펼친다.
    파일을 디스크에 풀지 않고 메모리에서 읽는다."""
    srcs = {}
    with tarfile.open(tar_path) as tf:
        for mem in tf.getmembers():
            if mem.name.endswith(".tex"):
                srcs[mem.name] = re.sub(r"(?<!\\)%.*", "", tf.extractfile(mem).read().decode("utf-8", "replace"))
    macros = {}
    for s in srcs.values():
        for m in re.finditer(r"\\(?:re)?newcommand\*?\{?\\([A-Za-z]+)\}?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", s):
            macros[m.group(1)] = m.group(2)
        for m in re.finditer(r"\\def\\([A-Za-z]+)\s*\{((?:[^{}]|\{[^{}]*\})*)\}", s):
            macros[m.group(1)] = m.group(2)
    def expand(x):
        for _ in range(5):
            y = re.sub(r"\\([A-Za-z]+)", lambda m: macros.get(m.group(1), m.group(0)) if m.group(1) in macros else m.group(0), x)
            if y == x:
                break
            x = y
        return x
    eqs = []
    for s in srcs.values():
        for m in re.finditer(r"\\begin\{(equation|align|eqnarray|gather|multline)\*?\}(.+?)\\end\{\1\*?\}", s, re.S):
            eqs.append(expand(m.group(2).strip()))
        for m in re.finditer(r"\\\[(.+?)\\\]", s, re.S):
            eqs.append(expand(m.group(1).strip()))
    return eqs


def truth_for(pid):
    path = GOLD / pid / "truth.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None


def heading_recall(md, truth):
    secs = [s["title"] for s in (truth or {}).get("sections", [])]
    if not secs:
        return None
    heads = [re.sub(r"^#+\s*", "", l).strip() for l in md.splitlines() if l.lstrip().startswith("#")]
    norm = lambda x: re.sub(r"[^a-z0-9가-힣]", "", unicodedata.normalize("NFKC", x).lower())
    heads = [norm(h) for h in heads]
    hit = sum(1 for s in secs if any(norm(s) and (norm(s) in h or fuzz.ratio(norm(s), h) >= 85) for h in heads))
    return hit, len(secs)


def count_tables(md):
    html = len(re.findall(r"<table\b", md, re.I))
    pipe = len(re.findall(r"(?m)^\|.*\|\s*\n\|[\s:|-]+\|\s*$", md))
    return html + pipe


def max_repeat(md):
    w = re.findall(r"\w+", prose(md).lower())
    grams = Counter(tuple(w[i:i + 12]) for i in range(0, max(0, len(w) - 11)))
    return max(grams.values()) if grams else 0


def main():
    items = json.loads((RES / "inputs.json").read_text(encoding="utf-8"))
    eq_truth = yaml.safe_load((GOLD / "equations-truth.yaml").read_text(encoding="utf-8"))
    tools = [d.name for d in sorted(RES.iterdir()) if d.is_dir() and not d.name.startswith("_")]
    rows = []
    for it in items:
        doc = pymupdf.open(it["pdf"])
        ref = words(" ".join(p.get_text() for p in doc))
        truth = truth_for(it["id"])
        eqs = [str(v) for v in (eq_truth.get(it["id"]) or {}).values()]
        eq_src = "hand" if eqs else None
        if not eqs and it.get("latex"):
            eqs, eq_src = tex_equations(it["latex"]), "latex"
        for tool in tools:
            f = RES / tool / f"{it['id']}.md"
            if not f.exists():
                continue
            raw = f.read_text(encoding="utf-8", errors="replace")
            md = clean(raw)
            rec, prec = overlap(ref, words(prose(md)))
            row = {"tool": tool, "id": it["id"], "pages": it["pages"],
                   "tokens": len(ENC.encode(md)), "slim_tokens": len(ENC.encode(slim(md))),
                   "text_recall": round(rec, 3), "text_precision": round(prec, 3),
                   "tables": count_tables(md), "figures": md.count("[img]"),
                   "max_repeat": max_repeat(md)}
            segs = math_segments(md)
            row["math_segments"] = len(segs)
            if eqs:
                scores = [best_eq_score(e, segs) for e in eqs]
                scores = [s for s in scores if s is not None]
                row.update(eq_src=eq_src, eq_n=len(scores),
                           eq_acc=round(sum(scores) / max(1, len(scores)), 3),
                           eq_ge90=sum(s >= 0.9 for s in scores))
            hr = heading_recall(md, truth)
            if hr:
                row["headings"] = f"{hr[0]}/{hr[1]}"
            if truth:
                row["truth_tables"] = len(truth.get("tables", []) or [])
                row["truth_figures"] = len(truth.get("figures", []) or [])
            rows.append(row)
    (RES / "_meta/scores.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    # KaTeX 검사용으로 수식 목록을 따로 남긴다.
    mathdump = {}
    for tool in tools:
        for it in items:
            f = RES / tool / f"{it['id']}.md"
            if f.exists():
                mathdump[f"{tool}|{it['id']}"] = [s for _, s in math_segments(clean(f.read_text(encoding='utf-8', errors='replace')))]
    (RES / "_meta/math.json").write_text(json.dumps(mathdump, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
