import shutil

import pytest

from paperparse.exporters.markdown import body
from paperparse.importers.arxiv_html import from_converted
from paperparse.latexml import convert
from test_latexml import HTML

pytestmark = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc 없음")


def test_blocks_and_identical_markdown():
    conv = convert(HTML, "2401.00001v1")
    doc = from_converted(conv, "2401.00001v1", input="2401.00001v1")
    assert body(doc, page_anchors=False) == conv.markdown
    types = [b.type for b in doc.blocks]
    assert types[0] == "title" and "heading" in types and "references" in types
    eqs = [b for b in doc.blocks if b.type == "equation"]
    assert eqs and all(not b.content.startswith("$$") for b in eqs)
    tab = next(b for b in doc.blocks if b.type == "table")
    assert tab.cells[1] == [{"text": "ours"}, {"text": "$90\\%$"}] and tab.label == "Table 1"
    fig = next(b for b in doc.blocks if b.type == "figure")
    assert fig.content == "https://arxiv.org/html/2401.00001v1/x1.png" and fig.label == "Figure 1"
    cap = next(b for b in doc.blocks if b.type == "caption" and b.parent == fig.id)
    assert cap.content == "Figure 1: A plot."
    note = next(b for b in doc.blocks if b.type == "footnote")
    assert (note.label, note.content) == ("1", "A note.")
    assert [r.label for r in doc.references] == ["1"]
    assert doc.meta.tools["latexml"]["errors"] == 0 and doc.meta.route == "arxiv-html"
    assert doc.meta.extra["counts"] == {"figures": 1, "tables": 1, "equations": 2}


def test_pandoc_missing():
    from paperparse.errors import PandocMissing

    with pytest.raises(PandocMissing) as e:
        convert(HTML, "2401.00001v1", pandoc="no-such-pandoc-exe")
    assert e.value.code == "pandoc_missing"
