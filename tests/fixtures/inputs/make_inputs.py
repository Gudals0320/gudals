"""시험용 작은 합성 입력을 다시 만든다(저장소에 들어 있는 것과 같은 방법).

    python -X utf8 tests/fixtures/inputs/make_inputs.py [--mineru <mineru-kit>]

- sample.docx, slides.pptx: pandoc으로 sample.md, slides.md에서.
- sheet.xlsx: openpyxl(MinerU 환경의 python으로 돌린다).
- *.mineru.zip: mineru-kit parse --tier flash -f zip(GPU 모델 없이, 몇 초). --mineru를 주면 다시 만든다.
- withfig.mineru.zip은 그림 하나가 든 DOCX의 MinerU 결과(그림 블록 시험용). 원본 DOCX는 넣지 않았다.
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

XLSX = (
    "import openpyxl, sys\n"
    "wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Results'\n"
    "ws.append(['Method', 'Accuracy', 'Params']); ws.append(['Baseline', 71.2, 10]); ws.append(['Ours', 84.5, 12])\n"
    "ws2 = wb.create_sheet('Notes'); ws2.append(['Note']); ws2.append(['Synthetic sheet two'])\n"
    "wb.save(sys.argv[1])\n"
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mineru", type=Path)
    ap.add_argument("--python", default=sys.executable, help="openpyxl이 있는 python")
    a = ap.parse_args()
    subprocess.run(["pandoc", "sample.md", "-o", "sample.docx"], cwd=HERE, check=True)
    subprocess.run(["pandoc", "slides.md", "-o", "slides.pptx"], cwd=HERE, check=True)
    subprocess.run([a.python, "-c", XLSX, str(HERE / "sheet.xlsx")], check=True)
    if a.mineru:
        for name in ("sample.docx", "slides.pptx", "sheet.xlsx"):
            out = HERE / (Path(name).stem + ".mineru.zip")
            subprocess.run([str(a.mineru), "parse", str(HERE / name), "-o", str(out), "-f", "zip", "--tier", "flash"],
                           check=True)


if __name__ == "__main__":
    main()
