from conftest import block

from paperparse.exporters.markdown import body, images
from paperparse.importers.mineru_pdf import from_structured
from paperparse.processors.covers import drop_covers
from paperparse.processors.references import place_references

SC = {"pages": [
    {"page_idx": 0, "blocks": [
        block("aside_text", "arXiv:1512.03385v1 [cs.CV] 10 Dec 2015"),
        block("header", "Running head"),
        block("doc_title", "Deep Residual Learning", level=1),
        block("paragraph_title", "1. Introduction", level=2),
        block("text", "Deeper networks are hard to opti-"),
        block("page_footnote", "1 A footnote."),
        block("page_number", "1"),
    ]},
    {"page_idx": 1, "blocks": [
        block("text", "mize in practice.", continues_prev=True),
        block("table", '<table border="1" style="x"><tbody><tr><td class="c" colspan="2">a</td></tr></tbody></table>',
              bbox=[0.1, 0.3, 0.9, 0.5],
              captions=[{"content": "Table 1: Above.", "bbox": [0.1, 0.2, 0.9, 0.25]},
                        {"content": "Note below.", "bbox": [0.1, 0.55, 0.9, 0.6]}]),
        block("equation", r"y = F(x) + x \tag{1}"),
        block("image", "", image_source="images/page_2_image_1.jpg",
              captions=[{"content": "Figure 1: A block.", "bbox": [0.1, 0.7, 0.9, 0.75]}]),
        block("paragraph_title", "References", level=2),
        block("ref_text", "[1] Y. Bengio. Learning long-term dependencies."),
        block("ref_text", "[2] C. Bishop. Pattern recognition."),
    ]},
]}


def render(sc):
    doc = place_references(drop_covers(from_structured(sc)))
    return doc, body(doc)


def test_render_structure():
    doc, md = render(SC)
    assert doc.meta.arxiv_id == "1512.03385v1" and doc.meta.title == "Deep Residual Learning"
    assert "Running head" not in md and "\n1\n" not in md
    assert md.index("<!-- p.1 -->") < md.index("# Deep Residual Learning")
    # 쪽을 넘어 이어진 문단은 하이픈을 지우고 합친다
    assert "hard to optimize in practice." in md
    assert "> 1 A footnote." in md
    # 각주는 이어진 문단 뒤, 다음 쪽 표시 앞
    assert md.index("optimize in practice.") < md.index("> 1 A footnote.") < md.index("<!-- p.2 -->")
    # 표: 속성 제거, colspan 유지, 캡션 위/아래 순서
    assert '<table><tr><td colspan="2">a</td></tr></table>' in md
    assert md.index("Table 1: Above.") < md.index("<table>") < md.index("Note below.")
    assert "$$\ny = F(x) + x \\tag{1}\n$$" in md
    assert "![](images/page_2_image_1.jpg)" in md and images(doc) == ["images/page_2_image_1.jpg"]
    # 참고문헌은 본문에서 빠지고 안내 한 줄만 남는다
    assert len(doc.references) == 2 and "Bengio" not in md
    assert "*References: 2 entries in references.md*" in md


def test_ir_positions_and_links():
    doc, _ = render(SC)
    para = next(b for b in doc.blocks if b.content.startswith("Deeper"))
    assert [s.page for s in para.spans] == [1, 2] and para.page == 1
    assert para.spans[1].content == "mize in practice."
    table = next(b for b in doc.blocks if b.type == "table")
    assert table.cells == [[{"text": "a", "colspan": 2}]]
    caps = [b for b in doc.blocks if b.type == "caption" and b.parent == table.id]
    assert [c.extra["position"] for c in caps] == ["above", "below"]
    assert {b.type for b in doc.blocks} >= {"aside", "header", "page_number", "footnote", "references"}
    assert doc.references[0].page == 2
    assert doc.blocks[doc.blocks.index(next(b for b in doc.blocks if b.type == "references")) - 1].content == "References"


def test_references_appended_without_heading():
    sc = {"pages": [{"page_idx": 0, "blocks": [block("text", "Body."), block("ref_text", "[1] X.")]}]}
    _, md = render(sc)
    assert md.endswith("Body.\n\n## References\n\n*References: 1 entries in references.md*\n")


def test_cover_page_dropped():
    sc = {"pages": [
        {"page_idx": 0, "blocks": [block("text", "To cite this article: X et al 2017"), block("paragraph_title", "You may also like", level=2)]},
        {"page_idx": 1, "blocks": [block("doc_title", "Real Title", level=1)]},
    ]}
    doc, md = render(sc)
    assert "cite this article" not in md and md.startswith("<!-- p.2 -->")
    assert doc.pages[0].kind == "cover"
    # 'You may also like' 없이 광고만 붙은 IOP 표지(2012년 판 등)
    sc["pages"][0]["blocks"] = [block("text", "To cite this article: M Andrasch et al 2012"), block("text", "View the [article online](https://doi.org/x) for updates and enhancements.")]
    assert render(sc)[1].startswith("<!-- p.2 -->")


def test_cover_unmerges_continued_paragraph():
    sc = {"pages": [
        {"page_idx": 0, "blocks": [block("text", "To cite this article: X. You may also like ads")]},
        {"page_idx": 1, "blocks": [block("text", "Real start.", continues_prev=True), block("text", "More.", continues_prev=True)]},
    ]}
    doc, md = render(sc)
    assert md == "<!-- p.2 -->\n\nReal start. More.\n"


def test_meta_from_mineru(sc_small):
    doc = from_structured(sc_small)
    assert doc.meta.tools["mineru"] == {"version": "9.9", "tier": "standard", "parse_mode": "txt"}
    assert doc.meta.authors == ["A. Author"] and doc.meta.pages == 2
    assert (doc.pages[0].width, doc.pages[0].height) == (600, 800)
    assert all(b.source == "mineru:txt" for b in doc.blocks)
