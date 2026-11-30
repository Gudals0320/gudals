"""컴파일 시험: 합성 문서와 캐시된 실제 논문 11편(MinerU zip 8 + arXiv HTML 3)을 XeLaTeX와 Typst로 빌드한다.

도구(xelatex, typst, pandoc)나 캐시 입력이 없으면 건너뛴다. 입력 위치:
- PAPERPARSE_ZIPS: MinerU 결과 zip 폴더(기본 D:/workspace/parser/results/_zip)
- PAPERPARSE_E2E: e2e 출력 폴더, 그 안의 .cache/arxiv/*.html(기본 D:/workspace/parser/out/e2e)
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from exporter_fixtures import sample_doc

from paperparse import pipeline
from paperparse.core.context import Context
from paperparse.core.document import Document
from paperparse.core.registry import importer, processor
from paperparse.processors import DEFAULT_CHAINS
from paperparse.exporters import latex, typst

ZIPS = Path(os.environ.get("PAPERPARSE_ZIPS", "D:/workspace/parser/results/_zip"))
E2E = Path(os.environ.get("PAPERPARSE_E2E", "D:/workspace/parser/out/e2e"))
HAVE_XELATEX = bool(shutil.which("xelatex"))
HAVE_TYPST = bool(shutil.which("typst")) and bool(shutil.which("pandoc"))


def xelatex(d: Path) -> tuple[int, str]:
    p = subprocess.run(["xelatex", "-interaction=nonstopmode", "-halt-on-error", "paper.tex"], cwd=d,
                       capture_output=True, timeout=600)
    log = (d / "paper.log").read_text(encoding="utf-8", errors="replace") if (d / "paper.log").exists() else ""
    errs = [l for l in log.splitlines() if l.startswith("!")]
    return p.returncode, "\n".join(errs[:5])


def typst_compile(d: Path) -> tuple[int, str]:
    p = subprocess.run(["typst", "compile", "paper.typ"], cwd=d, capture_output=True, timeout=600)
    return p.returncode, p.stderr.decode("utf-8", "replace")[:1500]


@pytest.mark.skipif(not HAVE_XELATEX, reason="xelatex 없음")
def test_sample_latex_compiles(tmp_path):
    latex.export(sample_doc(), tmp_path)
    code, err = xelatex(tmp_path)
    assert code == 0, err
    assert (tmp_path / "paper.pdf").exists()


@pytest.mark.skipif(not HAVE_TYPST, reason="typst 또는 pandoc 없음")
def test_sample_typst_compiles(tmp_path):
    typst.export(sample_doc(), tmp_path)
    code, err = typst_compile(tmp_path)
    assert code == 0, err


def _papers():
    out = [pytest.param(("zip", z), id=z.stem[:30]) for z in sorted(ZIPS.glob("*.zip"))] if ZIPS.exists() else []
    html = E2E / ".cache" / "arxiv"
    if html.exists():
        out += [pytest.param(("arxiv", h), id="arxiv-" + h.stem) for h in sorted(html.glob("*.html"))]
    return out or [pytest.param(None, id="no-cached-papers")]


@pytest.fixture(scope="module")
def real_docs(tmp_path_factory):
    return {"dir": tmp_path_factory.mktemp("docs")}


def load_paper(kind: str, path: Path, work: Path) -> Document:
    """파이프라인과 같은 길(입력기 + 처리기 사슬)로 Document를 만든다. MinerU는 재처리 없이(GPU 없음)."""
    if kind == "zip":
        r = pipeline.convert_mineru_zip(path, work, formats=("document_json",), fix=False)
        assert r.done, r.error
        return Document.from_json(Path(r.outputs["document_json"]).read_text(encoding="utf-8"))
    doc = importer("arxiv_html")().load(path.read_text(encoding="utf-8"), path.stem)
    for name in DEFAULT_CHAINS.get("arxiv-html", []):
        doc = processor(name)(doc, Context())
    return doc


def _doc(src, cache):
    kind, path = src
    if path not in cache:
        if kind == "arxiv" and not shutil.which("pandoc"):
            pytest.skip("pandoc 없음(arXiv HTML 변환)")
        cache[path] = load_paper(kind, path, cache["dir"])
    return cache[path]


@pytest.mark.parametrize("src", _papers())
@pytest.mark.parametrize("fmt", ["latex", "typst"])
def test_real_paper_compiles(src, fmt, tmp_path, real_docs):
    if src is None:
        pytest.skip("캐시된 논문이 없다(PAPERPARSE_ZIPS, PAPERPARSE_E2E)")
    if fmt == "latex" and not HAVE_XELATEX:
        pytest.skip("xelatex 없음")
    if fmt == "typst" and not HAVE_TYPST:
        pytest.skip("typst 또는 pandoc 없음")
    doc = _doc(src, real_docs)
    if fmt == "latex":
        latex.export(doc, tmp_path)
        code, err = xelatex(tmp_path)
    else:
        typst.export(doc, tmp_path)
        code, err = typst_compile(tmp_path)
    assert code == 0, err
    assert (tmp_path / "paper.pdf").stat().st_size > 1000
