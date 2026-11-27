"""pymupdf4llm(글자층 + PyMuPDF Layout, CPU)로 Markdown을 만든다. OCR은 끈다."""
import json, sys, time
from pathlib import Path
t0 = time.perf_counter()
import pymupdf4llm
load = time.perf_counter() - t0
root = Path(__file__).resolve().parent.parent
out = root / "results/pymupdf4llm"
out.mkdir(parents=True, exist_ok=True)
items = json.loads((root / "results/inputs.json").read_text(encoding="utf-8"))
times = {}
for it in items:
    t = time.perf_counter()
    md = pymupdf4llm.to_markdown(it["pdf"], use_ocr=False, show_progress=False)
    times[it["id"]] = round(time.perf_counter() - t, 2)
    (out / f"{it['id']}.md").write_text(md, encoding="utf-8")
    print(it["id"], times[it["id"]], flush=True)
(root / "results/_meta/pymupdf4llm-times.json").write_text(json.dumps({"load_s": round(load, 2), "docs": times}, indent=1), encoding="utf-8")
