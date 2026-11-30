"""pipeline·CLI: 합성 MinerU zip으로(MinerU·네트워크 없이)."""
import json

import pytest

from conftest import make_zip
from paperparse import cli, pipeline
from paperparse.core.document import Document
from paperparse.errors import InputNotFound, InvalidOption, UnknownComponent, UnsupportedInput


@pytest.fixture
def zip_small(tmp_path, sc_small):
    return make_zip(tmp_path / "small.zip", sc_small, {"images/fig1.jpg": b"JPEG"})


def test_convert_mineru_zip(tmp_path, zip_small):
    events = []
    res = pipeline.convert_mineru_zip(zip_small, tmp_path / "out", progress=events.append)
    assert res.status == "ok" and res.route == "mineru" and res.slug == "small" and res.pages == 2
    d = tmp_path / "out" / "small"
    paper = (d / "paper.md").read_text(encoding="utf-8")
    assert paper.startswith('---\ntitle: "A Small Paper"\nsource: small.zip (MinerU 9.9 standard, txt)\npages: 2\n'
                            'references: references.md (1)\n---\n\n<!-- p.1 -->')
    assert "next page and ends here." in paper and "![](images/fig1.jpg)" in paper
    assert (d / "images" / "fig1.jpg").read_bytes() == b"JPEG"
    assert (d / "references.md").read_text(encoding="utf-8") == "# References\n\n- [1] B. Author. A book.\n"
    doc = Document.from_json((d / "document.json").read_text(encoding="utf-8"))
    assert doc.meta.title == "A Small Paper"
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["route"] == "mineru" and meta["tokens"]["paper"] > 0 and meta["references"] == 1
    # 결과와 진행 알림은 JSON으로 옮길 수 있다
    out = json.loads(json.dumps(res.to_dict()))
    assert out["outputs"]["paper"].endswith("paper.md") and set(out["outputs"]) >= {
        "paper", "references", "images", "document_json", "structured_content", "meta"}
    json.dumps(events)
    stages = [e["stage"] for e in events]
    assert stages[0] == "plan" and stages[-1] == "finish" and "done" in stages and "export" in stages
    assert all(set(e) >= {"stage", "message", "level", "doc", "current", "total"} for e in events)


def test_formats_option(tmp_path, zip_small):
    res = pipeline.convert_mineru_zip(zip_small, tmp_path / "out", formats="markdown")
    assert "document_json" not in res.outputs
    with pytest.raises(UnknownComponent):
        pipeline.convert_mineru_zip(zip_small, tmp_path / "out", formats="markdown,nope")
    with pytest.raises(InvalidOption):
        pipeline.convert_mineru_zip(zip_small, tmp_path / "out", source="web")


def test_processor_chain_configurable(tmp_path, zip_small):
    opts = pipeline.Options(processors={"mineru": []})
    res = pipeline.convert_mineru_zip(zip_small, tmp_path / "out", options=opts)
    paper = (tmp_path / "out" / "small" / "paper.md").read_text(encoding="utf-8")
    assert res.done and "*References:" not in paper  # references 처리기를 뺐다


def test_bad_zip_fails_with_code(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    res = pipeline.convert_mineru_zip(bad, tmp_path / "out")
    assert res.status == "failed" and res.error["code"] == "mineru_output_invalid"
    with pytest.raises(InputNotFound):
        pipeline.convert_mineru_zip(tmp_path / "missing.zip", tmp_path / "out")


def test_run_input_errors(tmp_path):
    with pytest.raises(InputNotFound) as e:
        pipeline.run([str(tmp_path / "nope.pdf")], tmp_path / "out")
    assert e.value.to_dict()["code"] == "input_not_found"
    with pytest.raises(UnsupportedInput):
        pipeline.run(["hello"], tmp_path / "out")
    (tmp_path / "empty").mkdir()
    with pytest.raises(UnsupportedInput):
        pipeline.run([str(tmp_path / "empty")], tmp_path / "out")


def test_mineru_failure_is_per_document(tmp_path, monkeypatch):
    from paperparse import mineru
    from paperparse.errors import MinerUFailed

    pdf = tmp_path / "p.pdf"
    import pymupdf

    with pymupdf.open() as d:
        d.new_page().insert_text((72, 72), "Hello")
        d.save(pdf)

    def boom(*a, **k):
        raise MinerUFailed("MinerU 실패(exit 1)", exit_code=1)

    monkeypatch.setattr(mineru, "run", boom)
    [res] = pipeline.run([str(pdf)], tmp_path / "out", source="pdf")
    assert res.status == "failed" and res.error["code"] == "mineru_failed"
    assert json.loads((tmp_path / "out" / "p" / "meta.json").read_text(encoding="utf-8"))["error_code"] == "mineru_failed"


def test_cli_from_zip(tmp_path, zip_small, capsys):
    rc = cli.main(["--from-mineru-zip", str(zip_small), "-o", str(tmp_path / "o")])
    assert rc == 0 and "small" in capsys.readouterr().out
    rc = cli.main(["--from-mineru-zip", str(zip_small), "-o", str(tmp_path / "o"), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["ok"] and data["results"][0]["status"] == "ok"


def test_cli_error_code(tmp_path, capsys):
    rc = cli.main([str(tmp_path / "nope.pdf"), "-o", str(tmp_path / "o"), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 2 and data["error"]["code"] == "input_not_found"
