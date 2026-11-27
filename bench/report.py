"""scores.json, katex.json, 실행 기록(_meta)을 모아 도구별 요약표를 만든다."""
import json, re
from collections import defaultdict
from pathlib import Path

RES = Path(__file__).resolve().parent.parent / "results"
META = RES / "_meta"
rows = json.loads((META / "scores.json").read_text(encoding="utf-8"))
katex = json.loads((META / "katex.json").read_text(encoding="utf-8"))
items = {i["id"]: i for i in json.loads((RES / "inputs.json").read_text(encoding="utf-8"))}


def run_times(tool):
    """도구별 (문서별 초, 모델 적재 초, 최고 VRAM MiB)."""
    batch = next((META / n for n in (f"{tool}-batch.json", f"{tool}.json") if (META / n).exists()), None)
    if tool.startswith("mineru-") and batch:
        # 한 프로세스에 8편을 넣은 실행: 모델 적재가 한 번뿐인 실제 처리량
        r = json.loads(batch.read_text(encoding="utf-8"))
        return {pid: r["wall_s"] * items[pid]["pages"] / sum(i["pages"] for i in items.values()) for pid in items}, None, r["vram_peak_mib"]
    if tool.startswith("mineru-"):
        docs, peak = {}, 0
        for pid in items:
            f = META / f"{tool}-{pid}.json"
            if f.exists():
                r = json.loads(f.read_text(encoding="utf-8"))
                docs[pid] = r["wall_s"]
                peak = max(peak, r["vram_peak_mib"])
        # 모델 적재는 문서마다 다시 일어난다. 가장 짧은 문서 대비 쪽당 시간으로 적재분을 뺀 추정치를 따로 낸다.
        return docs, None, peak
    if tool == "pymupdf4llm":
        t = json.loads((META / "pymupdf4llm-times.json").read_text(encoding="utf-8"))
        return t["docs"], t["load_s"], json.loads((META / "pymupdf4llm.json").read_text(encoding="utf-8"))["vram_peak_mib"]
    if tool == "paddleocr-vl":
        docs, load, peak = {}, None, 0
        for name in ("paddleocr-vl-times-resnet.json", "paddleocr-vl-times.json"):
            f = META / name
            if f.exists():
                t = json.loads(f.read_text(encoding="utf-8"))
                docs.update(t["docs"])
                load = t["load_s"] if load is None else min(load, t["load_s"])
        for name in ("paddleocr-vl-smoke.json", "paddleocr-vl-rest.json"):
            f = META / name
            if f.exists():
                peak = max(peak, json.loads(f.read_text(encoding="utf-8"))["vram_peak_mib"])
        return docs, load, peak
    return {}, None, None


def hangul_spacing(tool):
    f = RES / tool / "ko-report-2026.md"
    if not f.exists():
        return None
    t = f.read_text(encoding="utf-8", errors="replace")
    pairs = len(re.findall(r"[가-힣](?=[가-힣])", t))
    spaced = len(re.findall(r"[가-힣] (?=[가-힣])", t))
    return round(spaced / max(1, pairs + spaced), 3)


by_tool = defaultdict(list)
for r in rows:
    by_tool[r["tool"]].append(r)

summary = []
for tool, rs in sorted(by_tool.items()):
    docs, load, peak = run_times(tool)
    pages = sum(r["pages"] for r in rs)
    done_pages = sum(items[p]["pages"] for p in docs) if docs else 0
    total_s = sum(docs.values()) if docs else None
    hand = [r for r in rs if r.get("eq_src") == "hand"]
    tex = [r for r in rs if r.get("eq_src") == "latex" and r["id"] == "vae-2013"]
    kx = [katex.get(f"{tool}|{r['id']}") for r in rs]
    kx = [k for k in kx if k]
    born = [r for r in rs if r["id"] not in ("shockley-pn-1949",)]
    heads = [tuple(map(int, r["headings"].split("/"))) for r in rs if r.get("headings")]
    summary.append({
        "tool": tool, "docs": len(rs), "pages": pages,
        "sec_total": round(total_s, 1) if total_s is not None else None,
        "sec_per_page": round(total_s / done_pages, 2) if total_s and done_pages else None,
        "load_s": load, "vram_peak_mib": peak,
        "tokens": sum(r["tokens"] for r in rs), "slim_tokens": sum(r["slim_tokens"] for r in rs),
        "tok_per_page": round(sum(r["tokens"] for r in rs) / max(1, pages)),
        "text_recall": round(sum(r["text_recall"] for r in born) / max(1, len(born)), 3),
        "text_precision": round(sum(r["text_precision"] for r in born) / max(1, len(born)), 3),
        "eq_hand_acc": round(sum(r["eq_acc"] * r["eq_n"] for r in hand) / max(1, sum(r["eq_n"] for r in hand)), 3) if hand else None,
        "eq_hand_ge90": f"{sum(r['eq_ge90'] for r in hand)}/{sum(r['eq_n'] for r in hand)}" if hand else None,
        "eq_vae_acc": tex[0]["eq_acc"] if tex else None,
        "katex_ok": f"{sum(k['ok'] for k in kx)}/{sum(k['n'] for k in kx)}" if kx else None,
        "headings": f"{sum(h[0] for h in heads)}/{sum(h[1] for h in heads)}" if heads else None,
        "shockley_recall": next((r["text_recall"] for r in rs if r["id"] == "shockley-pn-1949"), None),
        "shockley_tokens": next((r["tokens"] for r in rs if r["id"] == "shockley-pn-1949"), None),
        "ko_spacing": hangul_spacing(tool),
        "max_repeat": max(r["max_repeat"] for r in rs),
    })
(META / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False))
