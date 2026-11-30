"""repair 처리기: 합성 MinerU 결과와 가짜 재처리(MinerU를 돌리지 않는다)."""
from pathlib import Path

from conftest import block, make_zip
from paperparse import mineru
from paperparse.core.context import Context
from paperparse.exporters.markdown import body
from paperparse.importers.mineru_pdf import from_structured
from paperparse.processors.repair import find_issues, repair

GARBLED = ('<table><tr><td>33××33,, 6644</td><td>113×××113,,,2665446</td>'
           '<td>131×××131,,, 115221882</td></tr></table>')
CLEAN = "<table><tr><td>3×3, 64</td><td>1×1, 64</td></tr></table>"
TBOX = [0.1, 0.4, 0.9, 0.6]


def sc(pages, mode="txt"):
    return {"extensions": {"mineru": {"tier": "standard", "parse_mode": mode}}, "pages": pages}


def fake_run(tmp_path, alt_sc, images=None):
    calls = []

    def run(pdfs, outdir, **kw):
        calls.append(kw)
        return {pdfs[0]: make_zip(tmp_path / "alt.zip", alt_sc, images)}

    return run, calls


def test_table_block_replaced(tmp_path, monkeypatch):
    doc = from_structured(sc([{"page_idx": 0, "blocks": [block("text", "Intro."), block("table", GARBLED, bbox=TBOX)]}]))
    run, calls = fake_run(tmp_path, sc([{"page_idx": 0, "blocks": [block("table", CLEAN, bbox=[0.1, 0.41, 0.9, 0.6])]}], "ocr"))
    monkeypatch.setattr(mineru, "run", run)
    ctx = Context(slug="t", pdf=Path("x.pdf"), workdir=tmp_path, fix=True, _layers=[""])
    doc = repair(doc, ctx)
    assert calls[0]["ocr_mode"] == "ocr" and calls[0]["pages"] == "1"
    assert [i.kind for i in doc.issues] == ["table"]
    assert len(doc.fixes) == 1 and doc.fixes[0].startswith("p.1 table (") and doc.fixes[0].endswith("→ ocr 모드 블록으로 교체")
    t = next(b for b in doc.blocks if b.type == "table")
    assert t.content == CLEAN and t.source == "mineru:ocr" and t.cells[0][0] == {"text": "3×3, 64"}


def test_no_fix_only_warns(tmp_path):
    rep = "The same phrase again " * 12
    doc = from_structured(sc([{"page_idx": 0, "blocks": [block("text", rep)]}]))
    doc = repair(doc, Context(pdf=None, fix=False))
    assert [i.kind for i in doc.issues] == ["repeat"]
    assert doc.warnings and "반복 구간을 줄임" in doc.warnings[0]
    assert "repeated" in body(doc)


LAYER = " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}" for i in range(120)).replace("word", "lexeme")


def test_low_recall_page_replaced(tmp_path, monkeypatch):
    good = LAYER
    doc = from_structured(sc([
        {"page_idx": 0, "blocks": [block("text", "Unrelated short output only.")]},
        {"page_idx": 1, "blocks": [block("text", "Second page stays.")]},
    ]))
    images = {"images/p1.jpg": b"IMG"}
    alt = sc([{"page_idx": 0, "blocks": [block("text", good), block("image", "", image_source="images/p1.jpg")]}], "ocr")
    run, _ = fake_run(tmp_path, alt, images)
    monkeypatch.setattr(mineru, "run", run)
    ctx = Context(slug="t", pdf=Path("x.pdf"), workdir=tmp_path, fix=True, _layers=[good, ""])
    issues, scores = find_issues(doc, ctx.text_layer())
    assert [i.kind for i in issues] == ["low_recall"] and scores[1][0] < 0.6
    doc = repair(doc, ctx)
    assert doc.fixes and "ocr 모드 쪽으로 교체" in doc.fixes[0]
    md = body(doc)
    assert good in md and "Unrelated" not in md and md.index(good) < md.index("Second page stays.")
    assert "![](images/fix_p1.jpg)" in md and doc.asset("images/fix_p1.jpg").read() == b"IMG"


def test_scanned_page_not_replaced():
    doc = from_structured(sc([{"page_idx": 0, "blocks": [block("text", "Unrelated short output only.")]}], "ocr"))
    doc = repair(doc, Context(pdf=None, fix=True, _layers=[LAYER]))
    assert doc.warnings == ["p.1 low_recall (recall 0.00) → 스캔본이라 그대로 둠"]
