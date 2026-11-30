"""쪽마다 글자층 낱말이 산출물 전체에 얼마나 남았는지 본다(쪽 단위로 통째로 빠진 곳 찾기)."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from score import clean, prose, words, RES
import pymupdf
pid = sys.argv[1]
tools = sys.argv[2:]
it = next(i for i in json.loads((RES / "inputs.json").read_text(encoding="utf-8")) if i["id"] == pid)
outs = {t: words(prose(clean((RES / t / f"{pid}.md").read_text(encoding="utf-8", errors="replace")))) for t in tools}
print("page " + " ".join(f"{t[:14]:>14}" for t in tools))
for pno, page in enumerate(pymupdf.open(it["pdf"]), 1):
    ref = words(page.get_text())
    n = sum(ref.values())
    print(f"{pno:>4} " + " ".join(f"{sum((ref & outs[t]).values()) / max(1, n):>14.2f}" for t in tools))
