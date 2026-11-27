"""파이프라인 출력(out/<slug>)과 MinerU 원 출력(results/mineru-standard)의 토큰을 비교하고, 수식 목록을 KaTeX 검사용으로 남긴다."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from score import clean, math_segments, ENC, RES

out = Path(sys.argv[1])
items = json.loads((RES / "inputs.json").read_text(encoding="utf-8"))
stem = {Path(i["pdf"]).stem: i["id"] for i in items}
rows, maths = [], {}
for d in sorted(p for p in out.iterdir() if p.is_dir() and not p.name.startswith(".")):
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    md = (d / "paper.md").read_text(encoding="utf-8")
    bid = stem.get(Path(meta.get("input", "")).stem)
    raw = RES / "mineru-standard" / f"{bid}.md" if bid else None
    raw_tok = len(ENC.encode(clean(raw.read_text(encoding="utf-8")))) if raw and raw.exists() else None
    tok = meta["tokens"]
    rows.append({"slug": d.name[:28], "route": meta.get("route"), "paper": tok["paper"], "refs": tok["references"],
                 "raw_mineru": raw_tok, "saving": round(1 - tok["paper"] / raw_tok, 3) if raw_tok else None,
                 "fixes": len(meta.get("fixes", [])), "warnings": len(meta.get("warnings", [])), "seconds": meta.get("seconds")})
    maths[d.name] = [s for _, s in math_segments(md)]
(out / ".math.json").write_text(json.dumps(maths, ensure_ascii=False), encoding="utf-8")
print(json.dumps(rows, ensure_ascii=False))
