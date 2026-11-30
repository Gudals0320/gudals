"""캐시된 실제 입력(커밋하지 않음)으로 다시 그려 저장된 출력과 바이트 단위로 비교한다. 파일이 없으면 건너뛴다.

- MinerU 경로: out/e2e/.work/mineru/<pdf 이름>.zip + 원문 PDF(meta.json input). 재처리는 끈다(GPU 없이).
- arXiv 경로: out/e2e/.cache/arxiv/<id>.html(네트워크 없이), PDF가 meta.json input이면 글자층 대조도.
위치는 PAPERPARSE_E2E로 바꿀 수 있다(기본 out/e2e-m7: out/e2e 입력에 인쇄 쪽 번호·LaTeXML 흔적 정리가 반영된 기준 출력).
"""
import json
import os
from pathlib import Path

import pytest

from paperparse import pipeline

REPO = Path(__file__).resolve().parents[1]
E2E = Path(os.environ.get("PAPERPARSE_E2E", REPO / "out/e2e-m7"))
CASES = sorted(p for p in E2E.glob("*/") if (p / "meta.json").exists() and not p.name.startswith(".")) if E2E.exists() else []


def _meta(d: Path) -> dict:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def _compare(expected: Path, got: Path) -> None:
    for name in ("paper.md", "references.md"):
        e, g = expected / name, got / name
        assert e.exists() == g.exists(), name
        if e.exists():
            assert g.read_bytes() == e.read_bytes(), f"{expected.name}/{name}"
    me, mg = _meta(expected), _meta(got)
    for m in (me, mg):
        m.pop("seconds", None)
        m.pop("timings", None)
        m.pop("input", None)
    assert mg == me
    imgs = lambda d: sorted(p.name for p in (d / "images").glob("*")) if (d / "images").exists() else []
    assert imgs(got) == imgs(expected)


@pytest.mark.skipif(not CASES, reason="out/e2e 없음")
@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name[:30])
def test_regression(case: Path, tmp_path):
    meta = _meta(case)
    src = meta["input"]
    if meta["route"] == "mineru":
        pdf = Path(src)
        z = E2E / ".work" / "mineru" / f"{pdf.stem}.zip"
        if not z.exists() or not pdf.exists():
            pytest.skip("MinerU zip 또는 원문 PDF 없음")
        res = pipeline.convert_mineru_zip(z, tmp_path, pdf=pdf, fix=False, slug=case.name)
    else:
        aid = meta["arxiv_id"]
        if not (E2E / ".cache" / "arxiv" / f"{aid.replace('/', '_')}.html").exists():
            pytest.skip("arXiv HTML 캐시 없음")
        if src.lower().endswith(".pdf") and not Path(src).exists():
            pytest.skip("원문 PDF 없음")
        [res] = pipeline.run([src], tmp_path, source="arxiv", fix=False, cache=E2E / ".cache")
    assert res.status == "ok", res.error
    _compare(case, tmp_path / case.name)
