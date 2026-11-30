"""paperparse 명령. 일은 pipeline이 하고 여기서는 인자를 풀고 결과를 찍는다."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import pipeline
from .errors import PaperparseError


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="paperparse", description="논문 PDF → AI가 읽기 싼 Markdown",
                                 epilog="웹앱: paperparse serve [--host 127.0.0.1] [--port 8765] [--open]\n"
                                        "감시 폴더: paperparse watch <폴더> [--formats …] [-o 출력] (paperparse watch -h)",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*", help="PDF 파일, PDF가 든 폴더, arXiv ID 또는 URL, DOCX·PPTX·XLSX, 그림(PNG·JPG·TIFF·WebP), "
                                              "LaTeX 원본(.tex, 원본 폴더, zip, tar.gz). 목록: --list-inputs")
    ap.add_argument("-o", "--out", type=Path, help="출력 폴더(논문마다 하위 폴더)")
    ap.add_argument("--source", choices=["auto", "arxiv", "latex", "pdf"], default="auto",
                    help="auto: arXiv HTML → arXiv LaTeX 원본 → PDF / arxiv: arXiv HTML만 / latex: arXiv LaTeX 원본만 / "
                         "pdf: 항상 MinerU")
    ap.add_argument("--no-arxiv-latex", action="store_true",
                    help="auto에서 arXiv LaTeX 원본(e-print)을 건너뛴다(HTML이 안 되면 바로 MinerU)")
    ap.add_argument("--no-fix", action="store_true", help="문제 쪽 재처리를 하지 않는다(검사와 경고만)")
    ap.add_argument("--ocr-mode", choices=["auto", "txt", "ocr"], default="auto", help="MinerU OCR 모드")
    ap.add_argument("--mineru", type=Path, help="mineru-kit 실행 파일(기본: .envs/mineru 또는 PAPERPARSE_MINERU)")
    ap.add_argument("--cache", type=Path, help="arXiv 내려받기 캐시(기본: <out>/.cache)")
    ap.add_argument("--from-mineru-zip", type=Path, metavar="ZIP",
                    help="MinerU를 돌리지 않고 이미 있는 MinerU 결과 zip에서 만든다(inputs 대신)")
    ap.add_argument("--pdf", type=Path, help="--from-mineru-zip의 원문 PDF(글자층 검사·재처리에 씀, 없으면 생략)")
    ap.add_argument("--formats", default=",".join(pipeline.DEFAULT_FORMATS),
                    help="출력기, 쉼표로(기본: %(default)s). all이면 모두. 목록: --list-formats")
    ap.add_argument("--export-option", action="append", default=[], metavar="NAME.KEY=VALUE",
                    help="출력기 옵션(여러 번), 값은 JSON 또는 글자. 예: latex.body_only=true, json_chunks.max_tokens=800")
    ap.add_argument("--list-formats", action="store_true", help="출력기와 설명, 필요한 도구가 있는지를 보이고 끝낸다")
    ap.add_argument("--list-inputs", action="store_true", help="입력기(받는 입력 종류·확장자)와 설명을 보이고 끝낸다")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로 stdout에 찍는다(진행 글은 stderr)")
    ap.add_argument("--crossref", action="store_true",
                    help="참고문헌 DOI를 Crossref에서 찾는다(네트워크, 캐시 <PAPERPARSE_HOME>/cache/crossref)")
    return ap


def _summary(results) -> int:
    failed = 0
    print()
    print(f"{'slug':40} {'경로':12} {'토큰':>8} {'참고문헌':>8}  경고/수정")
    for r in results:
        m = r.meta
        if not r.done:
            failed += 1
            print(f"{r.slug[:40]:40} {'실패':12} {'':>8} {'':>8}  {m.get('error', '')}")
            continue
        tok = m.get("tokens", {})
        note = f"{len(m.get('warnings', []))}/{len(m.get('fixes', []))}"
        print(f"{r.slug[:40]:40} {m.get('route', ''):12} {tok.get('paper', 0):>8} {tok.get('references', 0):>8}  {note}")
    return 1 if failed else 0


def parse_export_options(items: list[str]) -> dict[str, dict]:
    """['latex.body_only=true', …] → {"latex": {"body_only": True}}. 값은 JSON으로 읽고, 안 되면 글자."""
    out: dict[str, dict] = {}
    for it in items:
        key, sep, raw = it.partition("=")
        name, dot, opt = key.strip().partition(".")
        if not sep or not dot or not name or not opt:
            raise ValueError(f"--export-option은 NAME.KEY=VALUE 꼴: {it}")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        out.setdefault(name, {})[opt] = value
    return out


def _list_formats(as_json: bool) -> int:
    from .core.registry import exporter_info

    info = exporter_info()
    if as_json:
        print(json.dumps({"ok": True, "exporters": info, "default_formats": list(pipeline.DEFAULT_FORMATS)},
                         ensure_ascii=False, indent=1))
        return 0
    for e in info:
        mark = "ok" if e["available"] else "없음: " + ", ".join(e["missing_tools"])
        print(f"{e['name']:14} {e['label']:16} {' '.join(e['extensions']):12} [{mark}]  {e['description']}")
    return 0


def _list_inputs(as_json: bool) -> int:
    from .core.registry import importer_info, input_extensions

    info = importer_info()
    if as_json:
        print(json.dumps({"ok": True, "importers": info, "extensions": input_extensions()}, ensure_ascii=False, indent=1))
        return 0
    for e in info:
        mark = "ok" if e["available"] else "없음: " + ", ".join(e["missing_tools"])
        print(f"{e['name']:14} {e['label']:18} {' '.join(e['extensions']):34} [{mark}]  {e['description']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["serve"]:  # 로컬 웹앱 서버
        from .app.server import main as serve

        return serve(argv[1:])
    if argv[:1] == ["watch"]:  # 감시 폴더(서버 없이)
        from .watch import main as watch

        return watch(argv[1:])
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.list_formats:
        return _list_formats(a.json)
    if a.list_inputs:
        return _list_inputs(a.json)
    if a.out is None:
        ap.error("-o/--out이 필요하다")
    try:
        export_options = parse_export_options(a.export_option)
    except ValueError as e:
        ap.error(str(e))
    if not a.inputs and not a.from_mineru_zip:
        ap.error("입력(PDF, 폴더, arXiv ID/URL, 문서·그림·LaTeX) 또는 --from-mineru-zip이 필요하다")
    if a.inputs and a.from_mineru_zip:
        ap.error("--from-mineru-zip은 inputs와 함께 쓰지 않는다")
    if a.pdf and not a.from_mineru_zip:
        ap.error("--pdf는 --from-mineru-zip과 함께 쓴다")
    log = sys.stderr if a.json else sys.stdout

    def progress(ev: dict) -> None:
        if ev["level"] == "info" and ev["message"]:
            print(ev["message"], file=log)

    opts = pipeline.Options(source=a.source, arxiv_latex=not a.no_arxiv_latex, fix=not a.no_fix, ocr_mode=a.ocr_mode, mineru_exe=a.mineru,
                            cache=a.cache, formats=tuple(f.strip() for f in a.formats.split(",") if f.strip()),
                            export_options=export_options or None)
    if a.crossref:
        from .jobs.runner import with_crossref

        opts.processors = with_crossref(None)
    try:
        if a.from_mineru_zip:
            results = [pipeline.convert_mineru_zip(a.from_mineru_zip, a.out, pdf=a.pdf, options=opts, progress=progress)]
        else:
            results = pipeline.run(a.inputs, a.out, opts, progress=progress)
    except PaperparseError as e:
        if a.json:
            print(json.dumps({"ok": False, "error": e.to_dict()}, ensure_ascii=False))
        else:
            print(f"오류[{e.code}]: {e.message}", file=sys.stderr)
        return 2
    if a.json:
        ok = all(r.done for r in results)
        print(json.dumps({"ok": ok, "results": [r.to_dict() for r in results]}, ensure_ascii=False, indent=1))
        return 0 if ok else 1
    return _summary(results)


if __name__ == "__main__":
    raise SystemExit(main())
