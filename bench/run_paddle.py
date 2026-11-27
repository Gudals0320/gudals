"""PaddleOCR-VL-1.6(레이아웃 검출 + 0.9B VLM, Paddle 네이티브 추론)으로 Markdown을 만든다."""
import json, sys, time
from pathlib import Path
root = Path(__file__).resolve().parent.parent
out = root / "results/paddleocr-vl"
out.mkdir(parents=True, exist_ok=True)
items = json.loads((root / "results/inputs.json").read_text(encoding="utf-8"))
only = set(sys.argv[1:])
t0 = time.perf_counter()
from paddleocr import PaddleOCRVL
pipe = PaddleOCRVL(pipeline_version="v1.6")
load = time.perf_counter() - t0
print("load", round(load, 2), flush=True)
times = {}
for it in items:
    if only and it["id"] not in only:
        continue
    t = time.perf_counter()
    res = list(pipe.predict(input=it["pdf"]))
    mds = [r.markdown for r in res]
    md = pipe.concatenate_markdown_pages(mds)
    if isinstance(md, dict):
        md = md.get("markdown_texts", "")
    times[it["id"]] = round(time.perf_counter() - t, 2)
    (out / f"{it['id']}.md").write_text(md, encoding="utf-8")
    print(it["id"], times[it["id"]], flush=True)
(root / "results/_meta/paddleocr-vl-times.json").write_text(json.dumps({"load_s": round(load, 2), "docs": times}, indent=1), encoding="utf-8")
