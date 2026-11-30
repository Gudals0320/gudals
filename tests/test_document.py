import json

import pytest

from paperparse.core.document import SCHEMA_VERSION, Asset, Block, Document, Issue, Meta, Page, Reference, Span
from paperparse.errors import SchemaError


def sample() -> Document:
    doc = Document(meta=Meta(title="T", authors=["A"], route="mineru", input="x.pdf", pdf="x.pdf", pages=2,
                             tools={"mineru": {"version": "1", "parse_mode": "txt"}}))
    doc.pages = [Page(1, 600, 800), Page(2, 600, 800, kind="cover")]
    t = doc.add(Block("table", "| a | b |", page=1, bbox=[0.1, 0.2, 0.9, 0.3], cells=[[{"text": "a"}, {"text": "b"}]]))
    doc.add(Block("caption", "Table 1: x", page=1, parent=t.id, label="Table 1", extra={"position": "above"}))
    doc.add(Block("paragraph", "one two", page=1, spans=[Span(1, [0, 0, 1, 0.1], "one"), Span(2, None, "two")]))
    doc.add(Block("equation", "x^2", page=2, source="mineru:txt"))
    doc.references.append(Reference("[1] R.", page=2, label="1"))
    doc.assets.append(Asset("images/a.jpg", path="z.zip", member="images/a.jpg", data=b"skip"))
    doc.issues.append(Issue(1, "table", "2 cells", block=t.id))
    doc.fixes.append("f")
    doc.warnings.append("w")
    doc.page_scores[1] = (0.9, 0.95)
    return doc


def test_round_trip():
    doc = sample()
    text = doc.to_json()
    d = json.loads(text)
    assert d["schema_version"] == SCHEMA_VERSION
    assert "data" not in d["assets"][0]
    back = Document.from_json(text)
    assert back.to_json() == text
    assert back.blocks[2].spans[1].page == 2 and back.page_scores == {1: (0.9, 0.95)}
    assert back.issues[0].block == back.blocks[0].id
    # 새 블록 id가 겹치지 않는다
    assert back.add(Block("paragraph", "new")).id not in {b.id for b in back.blocks[:-1]}


def test_schema_version_checked():
    d = sample().to_dict()
    d["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(SchemaError) as e:
        Document.from_dict(d)
    assert e.value.code == "schema_unsupported"


def test_remove_page_keeps_other_pieces():
    doc = sample()
    doc.remove_page(1)
    assert [b.type for b in doc.blocks] == ["paragraph", "equation"]
    p = doc.blocks[0]
    assert (p.content, p.page, p.spans) == ("two", 2, [])
    assert doc.assets == []  # 쓰는 그림이 없으면 뺀다


def test_asset_read(tmp_path):
    import zipfile

    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("images/a.jpg", b"JPG")
    assert Asset("images/a.jpg", path=str(z), member="images/a.jpg").read() == b"JPG"
    assert Asset("images/b.jpg", path=str(z), member="images/b.jpg").read() is None
    assert Asset("x", data=b"1").read() == b"1"
