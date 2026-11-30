import pytest

from conftest import make_zip
from paperparse.core import registry
from paperparse.errors import InputNotFound, UnknownComponent, UnsupportedInput


def test_components_registered():
    assert registry.names("importer") == ["arxiv_html", "image", "latex_source", "mineru_office", "mineru_pdf"]
    assert {"covers", "repair", "references"} <= set(registry.names("processor"))
    assert {"markdown", "document_json"} <= set(registry.names("exporter"))
    assert registry.importer("mineru_pdf").kinds == ("mineru_zip",)


def test_unknown_component():
    with pytest.raises(UnknownComponent) as e:
        registry.exporter("nope")
    assert e.value.code == "unknown_component"


def test_register_custom():
    @registry.register("exporter", "test_dummy")
    def dummy(doc, outdir, ctx=None):
        return {}

    try:
        assert registry.exporter("test_dummy") is dummy
    finally:  # 다른 시험(출력기 목록)이 가짜 출력기를 보지 않게
        registry._REG["exporter"].pop("test_dummy", None)
        registry._META["exporter"].pop("test_dummy", None)


def test_detect_input(tmp_path):
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert registry.detect_input(str(pdf)).kind == "pdf"
    assert registry.detect_input(str(tmp_path)).kind == "pdf_dir"
    spec = registry.detect_input("arXiv:1512.03385v1")
    assert (spec.kind, spec.arxiv_id) == ("arxiv", "1512.03385v1")
    z = make_zip(tmp_path / "m.zip", {"pages": []})
    assert registry.detect_input(str(z)).kind == "mineru_zip"
    with pytest.raises(InputNotFound):
        registry.detect_input(str(tmp_path / "missing.pdf"))
    with pytest.raises(UnsupportedInput):
        registry.detect_input("not-an-input")
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(UnsupportedInput):
        registry.detect_input(str(tmp_path / "x.txt"))
