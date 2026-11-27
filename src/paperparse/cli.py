"""paperparse 명령."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import pipeline


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="paperparse", description="논문 PDF → AI가 읽기 싼 Markdown")
    ap.add_argument("inputs", nargs="+", help="PDF 파일, PDF가 든 폴더, arXiv ID 또는 URL")
    ap.add_argument("-o", "--out", required=True, type=Path, help="출력 폴더(논문마다 하위 폴더)")
    ap.add_argument("--source", choices=["auto", "arxiv", "pdf"], default="auto",
                    help="auto: arXiv HTML을 먼저 시도하고 안 되면 PDF / arxiv: arXiv HTML만 / pdf: 항상 MinerU")
    ap.add_argument("--no-fix", action="store_true", help="문제 쪽 재처리를 하지 않는다(검사와 경고만)")
    ap.add_argument("--ocr-mode", choices=["auto", "txt", "ocr"], default="auto", help="MinerU OCR 모드")
    ap.add_argument("--mineru", type=Path, help="mineru-kit 실행 파일(기본: .envs/mineru 또는 PAPERPARSE_MINERU)")
    ap.add_argument("--cache", type=Path, help="arXiv 내려받기 캐시(기본: <out>/.cache)")
    a = ap.parse_args(argv)
    jobs = pipeline.run(a.inputs, a.out, source=a.source, fix=not a.no_fix, exe=a.mineru, cache=a.cache,
                        ocr_mode=a.ocr_mode)
    failed = 0
    print()
    print(f"{'slug':40} {'경로':12} {'토큰':>8} {'참고문헌':>8}  경고/수정")
    for j in jobs:
        m = j.meta
        if not j.done:
            failed += 1
            print(f"{j.slug[:40]:40} {'실패':12} {'':>8} {'':>8}  {m.get('error', '')}")
            continue
        tok = m.get("tokens", {})
        note = f"{len(m.get('warnings', []))}/{len(m.get('fixes', []))}"
        print(f"{j.slug[:40]:40} {m.get('route', ''):12} {tok.get('paper', 0):>8} {tok.get('references', 0):>8}  {note}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
