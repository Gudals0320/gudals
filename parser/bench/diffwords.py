"""글자층에는 있는데 산출물에 없는 낱말 상위 목록과, 산출물 안의 'References' 여부를 본다."""
import json, sys, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from score import words, prose, clean, RES
import pymupdf
pid, tool = sys.argv[1], sys.argv[2]
it = next(i for i in json.loads((RES / "inputs.json").read_text(encoding="utf-8")) if i["id"] == pid)
ref = words(" ".join(p.get_text() for p in pymupdf.open(it["pdf"])))
md = clean((RES / tool / f"{pid}.md").read_text(encoding="utf-8", errors="replace"))
out = words(prose(md))
miss = ref - out
extra = out - ref
print("missing", sum(miss.values()), miss.most_common(25))
print("extra", sum(extra.values()), extra.most_common(15))
print("has_refs_heading", bool(re.search(r"(?im)^#+\s*references", md)), "refs_like_lines", len(re.findall(r"(?m)^\s*-?\s*\[\d+\]", md)))
