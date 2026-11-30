"""산출물에서 참고문헌 절이 차지하는 토큰 비율을 잰다(참고문헌 제목부터 다음 제목 또는 끝까지)."""
import json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from score import clean, ENC, RES
tool = sys.argv[1]
items = json.loads((RES / "inputs.json").read_text(encoding="utf-8"))
out = {}
for it in items:
    f = RES / tool / f"{it['id']}.md"
    if not f.exists():
        continue
    md = clean(f.read_text(encoding="utf-8", errors="replace"))
    total = len(ENC.encode(md))
    m = re.search(r"(?im)^#+\s*(references|bibliography|참고\s*문헌)\s*$", md)
    if not m:
        out[it["id"]] = None
        continue
    rest = md[m.end():]
    nxt = re.search(r"(?m)^#+\s+\S", rest)
    ref = rest[: nxt.start()] if nxt else rest
    out[it["id"]] = round(len(ENC.encode(ref)) / total, 3)
print(json.dumps(out))
