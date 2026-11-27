"""표본 PDF의 쪽 수, 생성기, 글자층 양, 래스터 이미지 수를 본다."""
import sys, json, yaml, pymupdf
from pathlib import Path
s = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
out = []
for p in s["papers"]:
    d = pymupdf.open(p["pdf"])
    chars = [len(pg.get_text()) for pg in d]
    imgs = sum(len(pg.get_images()) for pg in d)
    out.append({"id": p["id"], "pages": d.page_count, "producer": d.metadata.get("producer"),
                "chars_per_page": round(sum(chars) / max(1, len(chars))), "min_chars": min(chars), "images": imgs})
print(json.dumps(out, ensure_ascii=False, indent=1))
