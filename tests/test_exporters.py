import json
import re
import shutil
import zipfile

import pytest
from exporter_fixtures import sample_doc

from paperparse import cli, pipeline
from paperparse.core import registry
from paperparse.core.document import Block, Document, Meta, Reference
from paperparse.errors import InvalidOption
from paperparse.exporters import _inline, _layout, _texmath, assets, bibtex, html, json_chunks, latex, typst
from paperparse.util import count_tokens

NEEDS_PANDOC = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc 없음")


# 인라인 파서 ------------------------------------------------------------------------------------

def test_inline_parse_mixed():
    n = _inline.parse("**Kim**<sup>1</sup>, $x_1$ and $$y$$ *it* _u_ conv3_x [t](http://a/b(c)) [^2] SiO<sub>2</sub> \\~5 &amp;")
    kinds = [x.kind for x in n]
    assert kinds[:3] == ["strong", "sup", "text"]
    assert any(x.kind == "math" and x.text == "x_1" and not x.display for x in n)
    assert any(x.kind == "math" and x.text == "y" and x.display for x in n)
    assert any(x.kind == "em" for x in n)
    assert any(x.kind == "link" and x.url == "http://a/b(c)" for x in n)
    assert any(x.kind == "fnref" and x.text == "2" for x in n)
    assert "conv3_x" in _inline.plain(n) and "~5 &" in _inline.plain(n)


def test_inline_dollar_rules():
    assert [x.kind for x in _inline.parse("costs $5 and $6 total")] == ["text"]
    assert [x.kind for x in _inline.parse("224$\\times$224")] == ["text", "math", "text"]


def test_paragraph_lists():
    parts = _layout.paragraph_parts("Intro:\n1.  1.\n    *A*: first\n2.  second\n    - sub")
    assert [p.kind for p in parts] == ["text", "list"]
    items = parts[1].items
    assert [i.marker for i in items] == ["1.", "2."] and items[0].text == "*A*: first"
    assert items[1].children[0].text == "sub"


# 수식 다듬기 ------------------------------------------------------------------------------------

@pytest.mark.parametrize("src,want", [
    ("x _ {a} _ {b}", "x _ {a} {}_ {b}"),
    ("\\frac{a}{b}}", "\\frac{a}{b}"),
    ("\\left( a", "( a"),
    ("a & = b \\\\ c & = d", "\\begin{aligned}a & = b \\\\ c & = d\\end{aligned}"),
    ("\\begin{align} a &= b \\end{align}", "\\begin{aligned} a &= b \\end{aligned}"),
    ("\\begin{array} a & b \\end{array}", "\\begin{array}{cc} a & b \\end{array}"),
    ("50% 한글 × 3 x_", "50\\% \\text{한글} \\times  3 x_{}"),
])
def test_sanitize(src, want):
    assert _texmath.sanitize(src) == want


def test_sanitize_unrecoverable_and_tag():
    assert _texmath.sanitize("\\begin{array}{c} x \\end{matrix}") is None
    assert _texmath.split_tag("a=b \\label{e} \\tag{2a}") == ("a=b", "2a")


# LaTeX ------------------------------------------------------------------------------------------

def test_latex_escaping_and_inline():
    tex = latex.render(sample_doc())
    assert r"Costs 50\% \& \$5 for \#1 item\_a \textasciitilde{} \^{} \textbackslash{} \{x\}" in tex
    assert r"\textbf{bold}" in tex and r"\emph{it}" in tex
    assert r"H\textsubscript{2}O" in tex and r"x\textsuperscript{2}" in tex
    assert r"\href{http://example.com/a_b?x=1\&y=2\#frag}{a link}" in tex
    assert r"\footnote[1]{An arXiv note with $y$.}" in tex  # 참조된 각주는 그 자리에
    assert r"\footnotetext[2]{A MinerU footnote.}" in tex  # 참조 없는 각주는 번호를 살려
    assert "Running head" not in tex and "\\section*{1. Intro \\& Scope}" in tex


def test_latex_equation_table_figure_refs():
    tex = latex.render(sample_doc(), {"images/fig 1.png": "figures/fig_1.png"})
    assert "\\begin{equation*}\nE = mc^2\n\\tag{3}\n\\end{equation*}" in tex
    assert r"\multicolumn{2}{c}{Group A}" in tex and r"\multirow{2}{*}{Err\textsuperscript{2}}" in tex
    assert r"1 \& 2 & 50\% & \#3" in tex
    assert r"\caption*{Table 1: Spans.}" in tex and tex.index("Table 1: Spans.") < tex.index("Group A")
    assert r"\includegraphics[width=\linewidth,height=0.42\textheight,keepaspectratio]{figures/fig_1.png}" in tex
    assert r"\bibitem[1]{ref1} G. Bae" in tex and "\\begin{thebibliography}" in tex
    assert r"\item[1.] first $a$" in tex and r"\item[-] nested" in tex


def test_latex_korean_and_body_only():
    doc = sample_doc()
    full = latex.render(doc)
    assert "\\usepackage{kotex}" in full and "\\setmainhangulfont{Malgun Gothic}" in full
    assert "$x_{\\text{한}}$" in full
    frag = latex.render(doc, body_only=True)
    assert "\\documentclass" not in frag and "\\begin{document}" not in frag and "Costs 50\\%" in frag
    plain = Document(meta=Meta(title="T"), blocks=[Block("paragraph", "ascii only")])
    assert "kotex" not in latex.render(plain)


def test_latex_bad_math_falls_back():
    doc = Document(blocks=[Block("equation", "\\begin{array}{c} x \\end{matrix}")])
    assert "\\texttt{" in latex.render(doc)


def test_latex_export_writes_figures(tmp_path):
    out = latex.export(sample_doc(), tmp_path)
    assert (tmp_path / "paper.tex").exists() and len(out["latex_figures"]) == 1
    assert (tmp_path / "figures" / "fig_1.png").read_bytes()[:4] == b"\x89PNG"


# Typst ------------------------------------------------------------------------------------------

def test_typst_escape():
    assert typst.escape("a#b*c_d$e<f>@g[h]") == "a\\#b\\*c\\_d\\$e\\<f\\>\\@g\\[h\\]"


@NEEDS_PANDOC
def test_typst_render():
    t = typst.render(sample_doc(), {"images/fig 1.png": "figures/fig_1.png"})
    assert "#strong[bold];" in t and "#sub[2];" in t and "#footnote[" in t
    assert "table.cell(colspan: 2)[Group A]" in t and "table.cell(rowspan: 2)[Err#super[2];]" in t
    assert re.search(r"#grid\(columns: \(1fr, auto\).*\[\$ E = m c\^2 \$\], \[\(3\)\]\);", t)
    assert '"한"' in t  # 수식 속 한글은 글자로
    assert '#image("figures/fig_1.png"' in t and 'lang: "ko"' in t
    assert "Running head" not in t


# HTML -------------------------------------------------------------------------------------------

def test_html_render(tmp_path):
    out = html.export(sample_doc(), tmp_path)
    h = (tmp_path / "paper.html").read_text(encoding="utf-8")
    assert '<span class="math inline">x_{한}</span>' in h
    assert '<span class="math display">E = mc^2 \\tag{3}</span>' in h
    assert '<td colspan="2">Group A</td>' in h and 'rowspan="2"' in h
    assert 'data-page="1"' in h and 'data-pages="1,2"' in h and "data-bbox=" in h
    assert 'href="#fn-1"' in h and 'id="fn-1"' in h
    assert '<script src="katex/katex.min.js">' in h
    assert (tmp_path / "katex" / "katex.min.js").exists() and any((tmp_path / "katex" / "fonts").glob("*.woff2"))
    css = (tmp_path / "katex" / "katex.min.css").read_text(encoding="utf-8")
    assert ".woff)" not in css and ".ttf)" not in css
    assert out["html"].endswith("paper.html")


def test_html_embed_single_file(tmp_path):
    html.export(sample_doc(), tmp_path, embed=True)
    h = (tmp_path / "paper.html").read_text(encoding="utf-8")
    assert "data:font/woff2;base64," in h and "data:image/png;base64," in h
    assert not (tmp_path / "katex").exists()


# docx -------------------------------------------------------------------------------------------

@NEEDS_PANDOC
def test_docx(tmp_path):
    from paperparse.exporters import docx

    out = docx.export(sample_doc(), tmp_path)
    with zipfile.ZipFile(out["docx"]) as z:
        x = z.read("word/document.xml").decode("utf-8")
        names = z.namelist()
    assert "<m:oMath" in x and "w:gridSpan" in x and "w:vMerge" in x
    assert "word/footnotes.xml" in names and any(n.startswith("word/media/") for n in names)
    assert "(3)" in x and "Running head" not in x


# json_chunks ------------------------------------------------------------------------------------

def _long_doc() -> Document:
    words = " ".join(f"word{i}." if i % 15 == 14 else f"word{i}" for i in range(900))
    doc = Document(meta=Meta(title="Long"))
    doc.add(Block("heading", "1 Intro", level=2, page=1))
    doc.add(Block("paragraph", words, page=1, bbox=[0, 0, 1, 0.5]))
    doc.add(Block("heading", "1.1 Sub", level=3, page=2))
    doc.add(Block("paragraph", "short one", page=2, bbox=[0, 0, 1, 0.1]))
    doc.add(Block("paragraph", "short two", page=3, bbox=[0, 0.2, 1, 0.3]))
    doc.add(Block("heading", "References", level=2, page=3))
    doc.add(Block("references", page=3))
    doc.references = [Reference(f"[{i}] Ref {i}.", page=3) for i in range(1, 4)]
    return doc


def test_chunks_split_without_overlap():
    cs = json_chunks.chunks(_long_doc(), max_tokens=100)
    body = [c for c in cs if c["kind"] == "body"]
    assert all(c["tokens"] <= 100 for c in cs)
    assert all(c["tokens"] == count_tokens(c["text"]) for c in cs)
    first = [c for c in body if c["heading_path"] == ["1 Intro"]]
    joined = " ".join(c["text"] for c in first).split()
    assert joined == [w for w in _long_doc().blocks[1].content.split()]  # 겹침도 빠짐도 없음
    sub = [c for c in body if c["heading_path"] == ["1 Intro", "1.1 Sub"]]
    assert len(sub) == 1 and sub[0]["text"] == "short one\n\nshort two"
    assert (sub[0]["page_start"], sub[0]["page_end"]) == (2, 3) and len(sub[0]["bboxes"]) == 2
    refs = [c for c in cs if c["kind"] == "references"]
    assert refs and refs[0]["heading_path"] == ["References"] and "[2] Ref 2." in refs[0]["text"]
    assert not [c for c in json_chunks.chunks(_long_doc(), references=False) if c["kind"] == "references"]


def test_chunks_export_jsonl(tmp_path):
    out = json_chunks.export(sample_doc(), tmp_path, max_tokens=64)
    lines = (tmp_path / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(l) for l in lines]
    assert out["chunks"].endswith("chunks.jsonl") and rows[0]["id"] == "c0001"
    span = next(r for r in rows if "Long paragraph" in r["text"])
    assert {b["page"] for b in span["bboxes"]} == {1, 2}
    assert all("Running head" not in r["text"] for r in rows)


# assets -----------------------------------------------------------------------------------------

def test_assets(tmp_path):
    out = assets.export(sample_doc(), tmp_path)
    figs = json.loads((tmp_path / "figures.json").read_text(encoding="utf-8"))
    tabs = json.loads((tmp_path / "tables.json").read_text(encoding="utf-8"))
    assert figs[0]["label"] == "Figure 1" and figs[0]["caption"] == "Figure 1: A tiny figure."
    assert figs[0]["file"] == "figures/fig_1.png" and figs[0]["page"] == 2 and figs[0]["bytes"] > 0
    t = tabs[0]
    assert t["label"] == "Table 1" and (t["rows"], t["cols"]) == (3, 3)
    assert {"row": 0, "col": 0, "rowspan": 1, "colspan": 2} in t["spans"]
    assert {"row": 0, "col": 2, "rowspan": 2, "colspan": 1} in t["spans"]
    csv = (tmp_path / t["file"]).read_text(encoding="utf-8").splitlines()
    assert csv == ["Group A,,Err2", "x,$\\alpha$,", "1 & 2,50%,#3"]
    assert out["tables"] and out["figures"]


# bibtex -----------------------------------------------------------------------------------------

def test_bibtex_parse_styles():
    es = bibtex.entries(sample_doc())
    ieee, ml, ax = es
    assert ieee["type"] == "inproceedings" and ieee["title"] == "3nm GAA technology"
    assert ieee["authors"] == ["G. Bae", "others"] and ieee["year"] == "2018" and ieee["doi"] == "10.1109/IEDM.2018.8614629"
    assert ieee["confidence"] == "high" and ieee["pages"] == "28.7.1--28.7.4"
    assert ml["authors"] == ["Y. Bengio", "P. Simard", "P. Frasconi"] and ml["type"] == "article"
    assert ml["title"].startswith("Learning long-term") and (ml["volume"], ml["number"], ml["pages"]) == ("5", "2", "157--166")
    assert ax["eprint"] == "2506.08500" and ax["type"] == "misc"
    assert len({e["key"] for e in es}) == 3
    bib = bibtex.to_bibtex(ieee)
    assert bib.startswith("@inproceedings{bae2018nm,") and "note = {[1] G. Bae" in bib and "confidence = {high}" in bib


def test_bibtex_physics_style_and_hook(tmp_path):
    doc = Document(references=[Reference("$^{1}$ G. S. Oehrlein and H. L. Williams, J. Appl. Phys. 62, 662 (1987)."),
                               Reference("Some unparseable thing")])
    calls = []

    def enrich(entry, ref):
        calls.append(ref.text)
        entry["doi"] = entry.get("doi") or "10.0/fake"
        return entry

    out = bibtex.export(doc, tmp_path, enrich=enrich)
    es = json.loads((tmp_path / "references.json").read_text(encoding="utf-8"))
    assert es[0]["authors"] == ["G. S. Oehrlein", "H. L. Williams"] and es[0]["venue"] == "J. Appl. Phys."
    assert es[1]["confidence"] == "low" and len(calls) == 2 and es[1]["doi"] == "10.0/fake"
    assert out["bibtex"].endswith("references.bib")
    assert "@misc{" in (tmp_path / "references.bib").read_text(encoding="utf-8")


def test_bib_value_escaping():
    assert bibtex._bib("A & B 50% {x") == "A \\& B 50\\% {x}"


# 등록부·파이프라인·CLI ------------------------------------------------------------------------------

ALL = {"assets", "bibtex", "document_json", "docx", "html", "json_chunks", "latex", "markdown", "typst"}


def test_exporter_info_lists_all():
    info = {e["name"]: e for e in registry.exporter_info()}
    assert ALL <= set(info)
    for e in info.values():
        assert e["label"] and e["extensions"] and e["description"] and e["when"]
        assert isinstance(e["available"], bool) and isinstance(e["tools"], list)
        json.dumps(e)
    assert info["docx"]["tools"] == ["pandoc"] and "xelatex" in info["latex"]["optional_tools"]
    assert "body_only" in info["latex"]["options"]


def test_exporter_info_missing_tool(monkeypatch):
    monkeypatch.setattr(registry, "tool_path", lambda t: None)
    info = {e["name"]: e for e in registry.exporter_info()}
    assert info["docx"]["available"] is False and info["docx"]["missing_tools"] == ["pandoc"]
    assert info["latex"]["available"] is True


def test_options_export_options_validation():
    o = pipeline.Options(formats=("all",), export_options={"latex": {"body_only": True}}).validate()
    assert set(o.formats) >= ALL
    with pytest.raises(InvalidOption) as e:
        pipeline.Options(export_options={"latex": {"nope": 1}}).validate()
    assert e.value.code == "invalid_option"


def test_cli_export_options_and_list(capsys):
    assert cli.parse_export_options(["latex.body_only=true", "json_chunks.max_tokens=800", "html.x=abc"]) == {
        "latex": {"body_only": True}, "json_chunks": {"max_tokens": 800}, "html": {"x": "abc"}}
    with pytest.raises(ValueError):
        cli.parse_export_options(["latex"])
    assert cli.main(["--list-formats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert ALL <= {e["name"] for e in data["exporters"]}


def test_pipeline_formats_through_convert(tmp_path):
    from conftest import make_zip
    sc = {"pages": [{"page_idx": 0, "blocks": [
        {"type": "doc_title", "content": "Zip Paper", "bbox": [0.1, 0.1, 0.9, 0.2]},
        {"type": "text", "content": "Body with $x^2$ and 한글.", "bbox": [0.1, 0.3, 0.9, 0.4]},
        {"type": "equation", "content": "a=b \\tag{1}", "bbox": [0.1, 0.5, 0.9, 0.6]}]}]}
    z = make_zip(tmp_path / "p.zip", sc)
    r = pipeline.convert_mineru_zip(z, tmp_path / "out", formats=("latex", "html", "json_chunks", "assets", "bibtex"),
                                    export_options={"latex": {"body_only": True}})
    assert r.done, r.error
    for k in ("latex", "html", "chunks", "figures_json", "tables_json", "bibtex"):
        assert k in r.outputs
    assert "\\documentclass" not in open(r.outputs["latex"], encoding="utf-8").read()
