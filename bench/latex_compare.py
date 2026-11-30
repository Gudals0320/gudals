"""arXiv LaTeX 원본 경로를 arXiv HTML·MinerU 경로와 견준다(입력은 모두 로컬 캐시, GPU·네트워크 없음).

    python -X utf8 bench/latex_compare.py --paper ID PDF TARBALL [MINERU_ZIP] ... --html-cache DIR [--out DIR]

경로마다: 본문·참고문헌 토큰, 표시 수식 수, 인라인 수식 수, KaTeX로 렌더되는 수식 비율(vendor KaTeX, node),
PDF 글자층 대비 낱말 회수율·정밀도(pipeline의 arXiv 문턱과 같은 셈), 그림·표 수, 걸린 초.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from paperparse.core.context import Context, text_layer  # noqa: E402
from paperparse.core.registry import importer, processor  # noqa: E402
from paperparse.exporters import markdown as md  # noqa: E402
from paperparse.util import MATH_RE, count_tokens, overlap, prose, words  # noqa: E402

KATEX = REPO / "src/paperparse/app/web/vendor/katex/katex.mjs"


def segments(doc) -> list[dict]:
    out = []
    for b in doc.blocks:
        if b.type == "equation" and b.content:
            out.append({"tex": b.content, "display": True})
        elif b.type in ("paragraph", "caption", "footnote", "heading", "table") and b.content:
            for m in MATH_RE.finditer(b.content):
                tex = next(g for g in m.groups() if g is not None)
                out.append({"tex": tex, "display": m.group(1) is not None})
    return out


def measure(doc, pdf: Path, seconds: float) -> dict:
    body = md.body(doc, page_anchors=False)
    refs = "\n".join(r.text for r in doc.references)
    rec, prec = overlap(words(" ".join(text_layer(pdf))), words(prose(body + refs)))
    return {
        "tokens_paper": count_tokens(md.paper(doc)), "tokens_refs": count_tokens(refs),
        "display_eq": sum(b.type == "equation" and bool(b.content) for b in doc.blocks),
        "figures": sum(b.type == "figure" for b in doc.blocks), "tables": sum(b.type == "table" for b in doc.blocks),
        "references": len(doc.references), "recall": round(rec, 3), "precision": round(prec, 3),
        "seconds": round(seconds, 2), "warnings": len(doc.warnings),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", nargs="+", action="append", required=True, metavar="ID PDF TARBALL [ZIP]")
    ap.add_argument("--html-cache", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=REPO / "out" / "latex-compare")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rows, segs = {}, {}
    for spec in a.paper:
        aid, pdf, tarball = spec[0], Path(spec[1]), Path(spec[2])
        zp = Path(spec[3]) if len(spec) > 3 else None
        work = a.out / aid
        shutil.rmtree(work, ignore_errors=True)
        docs = {}
        t0 = time.perf_counter()
        docs["latex"] = (importer("latex_source")().load(tarball, workdir=work / "latex", arxiv_id=aid, pdf=pdf),
                         time.perf_counter() - t0)
        html = (a.html_cache / f"{aid}.html")
        if html.exists():
            t0 = time.perf_counter()
            docs["arxiv-html"] = (importer("arxiv_html")().load(html.read_text(encoding="utf-8"), aid, pdf=pdf),
                                  time.perf_counter() - t0)
        if zp and zp.exists():
            t0 = time.perf_counter()
            d = importer("mineru_pdf")().load(zp, pdf=pdf)
            ctx = Context(slug=aid, pdf=pdf, fix=False)
            for p in ("covers", "repair", "references"):
                d = processor(p)(d, ctx)
            docs["mineru"] = (d, time.perf_counter() - t0)
        for route, (doc, secs) in docs.items():
            key = f"{aid}/{route}"
            rows[key] = measure(doc, pdf, secs)
            segs[key] = segments(doc)
            (work / f"{route}.md").write_text(md.paper(doc), encoding="utf-8")
    (a.out / "segments.json").write_text(json.dumps(segs, ensure_ascii=False), encoding="utf-8")
    kt = json.loads(subprocess.run(["node", str(REPO / "bench/katex_rate.mjs"), str(a.out / "segments.json"), str(KATEX)],
                                   capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    for key, r in rows.items():
        r["math"] = kt[key]["n"]
        r["katex_ok"] = kt[key]["ok"]
        r["katex_failed"] = kt[key]["failed"]
    (a.out / "compare.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("| 논문 / 경로 | 본문 토큰 | 참고문헌 토큰 | 표시 수식 | 수식 전체 | KaTeX 렌더 | 회수율 / 정밀도 | 그림 | 표 | 참고문헌 | 초 |")
    print("|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|")
    for key, r in rows.items():
        rate = f"{r['katex_ok']}/{r['math']} ({r['katex_ok'] / max(1, r['math']):.1%})"
        print(f"| {key} | {r['tokens_paper']:,} | {r['tokens_refs']:,} | {r['display_eq']} | {r['math']} | {rate} | "
              f"{r['recall']:.3f} / {r['precision']:.3f} | {r['figures']} | {r['tables']} | {r['references']} | {r['seconds']} |")


if __name__ == "__main__":
    main()
