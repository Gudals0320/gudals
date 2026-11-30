"""pandoc이 막히는 LaTeX 구문(tikz 그림, \newcolumntype, 패키지 설정)을 걷어 낸 사본을 만든다."""
import re, sys
from pathlib import Path
src = Path(sys.argv[1])
s = src.read_text(encoding="utf-8", errors="replace")
s = re.sub(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", "", s, flags=re.S)
s = re.sub(r"(?m)^\s*\\(newcolumntype|usetikzlibrary|usepackage|tikzstyle|pgfplotsset|definecolor)\b.*$", "", s)
s = re.sub(r"(?m)^\s*\\input\{[^}]*(tikz|bayesnet|cvpr)[^}]*\}.*$", "", s)
Path(sys.argv[2]).write_text(s, encoding="utf-8")
