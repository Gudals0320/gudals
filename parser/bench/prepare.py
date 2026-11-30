"""samples.yaml을 읽어 실행용 inputs.json을 만든다. 쪽 범위가 있는 표본은 그 쪽만 잘라 둔다."""
import json, os, sys, yaml, pymupdf
from pathlib import Path
root = Path(__file__).resolve().parent.parent
s = yaml.safe_load((root / "bench/samples.yaml").read_text(encoding="utf-8"))
tmp = root / "results/_inputs"
tmp.mkdir(parents=True, exist_ok=True)
items = []
for p in s["papers"]:
    pdf = Path(os.path.expandvars(p["pdf"]))
    if p.get("pages"):
        a, b = (int(x) for x in p["pages"].split("-"))
        src = pymupdf.open(pdf)
        dst = pymupdf.open()
        dst.insert_pdf(src, from_page=a - 1, to_page=b - 1)
        pdf = tmp / f"{p['id']}-p{a}-{b}.pdf"
        dst.save(pdf)
    n = pymupdf.open(pdf).page_count
    items.append({"id": p["id"], "pdf": str(pdf).replace("\\", "/"), "pages": n, "latex": p.get("latex")})
(root / "results/inputs.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps([(i["id"], i["pages"]) for i in items]), sum(i["pages"] for i in items))
