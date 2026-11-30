"""새 입력: DOCX·PPTX·XLSX(MinerU flash), 그림(PDF로 감싸 MinerU), LaTeX 원본(로컬·arXiv e-print). MinerU·네트워크 없이."""
import io
import json
import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest

from conftest import make_zip
from paperparse import arxiv, mineru, pipeline, texsource
from paperparse.core import registry
from paperparse.core.registry import detect_input
from paperparse.errors import LatexConversionFailed, UnsupportedInput
from paperparse.exporters import markdown as md
from paperparse.importers.image import to_pdf
from paperparse.importers.latex_source import LatexSource

FX = Path(__file__).parent / "fixtures" / "inputs"
HAS_PANDOC = shutil.which("pandoc") is not None
needs_pandoc = pytest.mark.skipif(not HAS_PANDOC, reason="pandoc 없음")


def page_png(path, text="A scanned page with some words"):
    import pymupdf

    d = pymupdf.open()
    d.new_page(width=300, height=200).insert_text((20, 40), text, fontsize=14)
    d[0].get_pixmap(dpi=72).save(path)
    return path


MAIN_TEX = r"""\documentclass{article}
\usepackage{amsmath,graphicx}
\newcolumntype{x}[1]{>{\centering}p{#1pt}}
\newcommand{\R}{\mathbb{R}}
\title{A Synthetic \LaTeX{} Paper}
\author{Ada Author \\ Some University}
\begin{document}
\maketitle
\begin{abstract}
We study a toy problem in $\R^n$.
\end{abstract}
\section{Introduction}\label{sec:intro}
As shown by \cite{knuth}, the identity \eqref{eq:one} holds.\footnote{A footnote with $x$.}
% a comment that should vanish
\begin{equation}\label{eq:one}
a + b = c
\end{equation}
\begin{align}
x &= y \label{eq:two} \\
u &= v \nonumber \\
p &= q
\end{align}
\input{sections/method}
\begin{figure}[t]
\centering
\includegraphics[width=0.5\linewidth]{figs/box}
\caption{A box figure.}\label{fig:box}
\end{figure}
\begin{tikzpicture}\draw (0,0) -- (1,1);\end{tikzpicture}
\begin{table}[t]
\caption{Results on the toy set.}\label{tab:res}
\resizebox{\linewidth}{!}{
\begin{tabular}{l|x{40}c}
Method & Score & Time \\
Ours & 1.0 & 2 \\
\end{tabular}}
\end{table}
See Table~\ref{tab:res}, Figure~\ref{fig:box} and Section~\ref{sec:intro}.
\bibliography{refs}
\appendix
\section{Extra}
More text here.
\end{document}
"""
METHOD_TEX = r"""\section{Method}
We minimise $\|x\|^2$ over $\R$ as in \cite{knuth,lamport}.
"""
BBL = r"""\begin{thebibliography}{1}
\bibitem{knuth} D.~Knuth. \newblock \emph{The \TeX book}. \newblock 1984.
\bibitem{lamport} L.~Lamport. \newblock {\LaTeX}: a document preparation system. \newblock 1994.
\end{thebibliography}
"""


def latex_project(root: Path) -> Path:
    (root / "sections").mkdir(parents=True)
    (root / "figs").mkdir()
    (root / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
    (root / "sections" / "method.tex").write_text(METHOD_TEX, encoding="utf-8")
    (root / "main.bbl").write_text(BBL, encoding="utf-8")
    page_png(root / "figs" / "box.png", "box")
    return root


def tarball(root: Path, dest: Path, extra: dict | None = None) -> Path:
    with tarfile.open(dest, "w:gz") as tf:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                tf.add(p, arcname=p.relative_to(root).as_posix())
        for name, data in (extra or {}).items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return dest


# 판별과 등록부 ----------------------------------------------------------------------

def test_detect_new_kinds(tmp_path):
    assert detect_input(str(FX / "sample.docx")).kind == "office"
    assert detect_input(str(FX / "slides.pptx")).kind == "office"
    assert detect_input(str(FX / "sheet.xlsx")).kind == "office"
    assert detect_input(str(FX / "sample.mineru.zip")).kind == "mineru_zip"
    for ext in ("png", "jpg", "tif", "tiff", "webp"):
        p = tmp_path / f"page.{ext}"
        p.write_bytes(b"x")
        assert detect_input(str(p)).kind == "image", ext
    proj = latex_project(tmp_path / "proj")
    assert detect_input(str(proj)).kind == "latex"  # 주 .tex가 있는 폴더
    assert detect_input(str(proj / "main.tex")).kind == "latex"
    tgz = tarball(proj, tmp_path / "arXiv-2611.22461v1.tar.gz")
    spec = detect_input(str(tgz))
    assert spec.kind == "latex" and spec.arxiv_id == "2611.22461v1"
    z = tmp_path / "proj.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(proj / "main.tex", "main.tex")
    assert detect_input(str(z)).kind == "latex"
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("readme.txt", "hi")
    with pytest.raises(UnsupportedInput):
        detect_input(str(bad))
    with pytest.raises(UnsupportedInput, match="받는 것"):
        detect_input(str(FX / "sample.md"))
    pdfdir = tmp_path / "pdfs"
    pdfdir.mkdir()
    (pdfdir / "a.pdf").write_bytes(b"%PDF")
    assert detect_input(str(pdfdir)).kind == "pdf_dir"


def test_importer_info():
    info = {i["name"]: i for i in registry.importer_info()}
    assert {"mineru_office", "image", "latex_source", "mineru_pdf", "arxiv_html"} <= set(info)
    assert info["mineru_office"]["kinds"] == ["office"] and ".pptx" in info["mineru_office"]["extensions"]
    assert info["image"]["requires"] == ["mineru"] and ".webp" in info["image"]["extensions"]
    assert info["latex_source"]["tools"] == ["pandoc"] and info["latex_source"]["when"]
    json.dumps(info)
    exts = registry.input_extensions()
    assert {".pdf", ".docx", ".pptx", ".xlsx", ".png", ".tex", ".tar.gz", ".zip"} <= set(exts)
    assert len(exts) == len(set(exts))


# Office -------------------------------------------------------------------------------

def test_office_importer_docx():
    doc = registry.importer("mineru_office")().load(FX / "sample.mineru.zip", source=FX / "sample.docx")
    assert doc.meta.route == "mineru-office" and doc.meta.extra["input_kind"] == "office"
    assert doc.meta.extra["page_unit"] == "page" and doc.meta.title == "A Small Synthetic Document"
    types = [b.type for b in doc.blocks]
    assert "equation" in types and "table" in types
    eq = next(b for b in doc.blocks if b.type == "equation")
    assert r"\frac{1}{3}" in eq.content
    cap = next(b for b in doc.blocks if b.type == "caption")
    tab = next(b for b in doc.blocks if b.type == "table")
    assert cap.content == "Table 1: Accuracy of the methods." and cap.parent == tab.id
    assert tab.cells and tab.cells[0][0]["text"] == "Method"


def test_office_importer_slides_and_sheets():
    pp = registry.importer("mineru_office")().load(FX / "slides.mineru.zip")
    assert pp.meta.pages == 4 and pp.meta.extra["page_unit"] == "slide"
    assert md.front_matter(pp).count("slides: 4") == 1
    assert {b.page for b in pp.blocks} == {1, 2, 3, 4}
    xl = registry.importer("mineru_office")().load(FX / "sheet.mineru.zip")
    assert xl.meta.extra["page_unit"] == "sheet" and sum(b.type == "table" for b in xl.blocks) == 2


def test_office_figure_alt_text_not_duplicated():
    doc = registry.importer("mineru_office")().load(FX / "withfig.mineru.zip")
    fig = next(b for b in doc.blocks if b.type == "figure")
    caps = [b for b in doc.blocks if b.type == "caption"]
    assert caps[0].content == "Figure 1: A synthetic blue box." and caps[0].parent == fig.id
    assert not any(b.extra.get("role") == "figure_content" for b in doc.blocks)
    assert doc.asset(fig.content).read()


# 그림 ------------------------------------------------------------------------------------

def test_image_to_pdf_png_and_tiff(tmp_path):
    import pymupdf
    from PIL import Image

    png = page_png(tmp_path / "p.png")
    pdf, n = to_pdf(png, tmp_path / "out" / "p.pdf")
    assert n == 1 and pymupdf.open(pdf).page_count == 1
    im = Image.open(png).convert("RGB")
    im.save(tmp_path / "multi.tiff", save_all=True, append_images=[im, im])
    _, n = to_pdf(tmp_path / "multi.tiff", tmp_path / "out" / "m.pdf")
    assert n == 3
    im.save(tmp_path / "p.webp")  # MuPDF가 못 읽는 형식 → Pillow로
    _, n = to_pdf(tmp_path / "p.webp", tmp_path / "out" / "w.pdf")
    assert n == 1
    (tmp_path / "bad.png").write_bytes(b"not an image")
    with pytest.raises(UnsupportedInput):
        to_pdf(tmp_path / "bad.png", tmp_path / "out" / "bad.pdf")


# LaTeX 도구 -------------------------------------------------------------------------------

def test_unpack_rejects_unsafe_members(tmp_path):
    proj = latex_project(tmp_path / "proj")
    evil = tarball(proj, tmp_path / "evil.tar.gz", {"../escape.tex": b"x"})
    with pytest.raises(UnsupportedInput):
        texsource.unpack(evil, tmp_path / "x1")
    assert not (tmp_path / "escape.tex").exists()
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("main.tex", MAIN_TEX)
        zf.writestr("../escape2.tex", "x")
        zf.writestr("/abs.tex", "x")
    root = texsource.unpack(z, tmp_path / "x2")
    assert (root / "main.tex").exists() and not (tmp_path / "escape2.tex").exists()
    assert sorted(p.name for p in root.rglob("*") if p.is_file()) == ["main.tex"]  # ..·절대 경로는 건너뜀
    gz = tmp_path / "single.gz"
    import gzip

    gz.write_bytes(gzip.compress(MAIN_TEX.encode()))
    assert (texsource.unpack(gz, tmp_path / "x3") / "main.tex").read_text(encoding="utf-8") == MAIN_TEX
    pdf = tmp_path / "e.src"
    pdf.write_bytes(b"%PDF-1.5 ...")
    with pytest.raises(UnsupportedInput):
        texsource.unpack(pdf, tmp_path / "x4")


def test_texsource_cleaning(tmp_path):
    assert texsource.norm_colspec(r"l|x{42}|c") == "l|c|c"
    assert texsource.norm_colspec(r"@{}l*{3}{c}>{\bfseries}r@{}") == "lcccr"
    assert texsource.norm_colspec(r"p{2cm}|X") == "p{2cm}|l"
    tex, n = texsource.drop_command(r"\newcolumntype{x}[1]{>{\centering}p{#1pt}} keep", "newcolumntype")
    assert n == 1 and tex.strip() == "keep"
    tex, n = texsource.unwrap_boxes(r"\resizebox{\linewidth}{!}{\begin{tabular}{c}a\end{tabular}}")
    assert n == 1 and tex == r"{\begin{tabular}{c}a\end{tabular}}"
    items = texsource.bib_items(r"\begin{thebibliography}{9}\bibitem[{Kingma and Welling(2014)}]{kw} D. Kingma. "
                                r"\newblock Title.\bibitem{b} B.\end{thebibliography}")
    assert items == [("kw", "{Kingma and Welling(2014)}", "D. Kingma.   Title."), ("b", None, "B.")]
    proj = latex_project(tmp_path / "proj")
    src = texsource.load(proj)
    assert src.main.name == "main.tex" and src.files == 2 and len(src.bib_items) == 2
    assert "We minimise" in src.tex and "a comment" not in src.tex and "tikzpicture" not in src.tex
    assert src.removed["tikzpicture"] == 1 and src.display_envs == 2
    assert "PPTCAP" in src.tex and "PPBIBX" in src.tex and "PPAPPENDIXX" in src.tex


@needs_pandoc
def test_latex_importer_project(tmp_path):
    proj = latex_project(tmp_path / "proj")
    doc = LatexSource().load(proj, workdir=tmp_path / "work", input=str(proj))
    assert doc.meta.route == "latex" and doc.meta.title == "A Synthetic LaTeX Paper"
    assert doc.meta.authors == ["Ada Author"]
    eqs = [b.content for b in doc.blocks if b.type == "equation"]
    assert eqs[0] == r"a + b = c \tag{1}"
    assert eqs[1].startswith(r"\begin{aligned}x &= y \qquad \text{(2)}") and r"\text{(3)}" in eqs[1]
    assert r"u &= v \\" in eqs[1] and r"u &= v \qquad" not in eqs[1]  # \nonumber 줄은 번호 없음
    body = md.body(doc, page_anchors=False)
    assert "As shown by [1], the identity (1) holds.[^1]" in body
    assert r"over $\mathbb{R}$ as in [1, 2]" in body  # \newcommand 매크로를 pandoc이 펼친다
    assert "See Table 1, Figure 1 and Section 1." in body
    assert "## 1 Introduction" in body and "## 2 Method" in body and "## A Extra" in body
    assert "## Abstract" in body and "[^1]: A footnote with $x$." in body
    fig = next(b for b in doc.blocks if b.type == "figure")
    cap = next(b for b in doc.blocks if b.type == "caption" and b.parent == fig.id)
    assert fig.content == "images/box.png" and cap.content == "Figure 1: A box figure." and doc.asset(fig.content).read()
    tab = next(b for b in doc.blocks if b.type == "table")
    tcap = next(b for b in doc.blocks if b.type == "caption" and b.parent == tab.id)
    assert tcap.content == "Table 1: Results on the toy set." and tab.cells[1][0]["text"] == "Ours"
    assert [r.text for r in doc.references][0].startswith("[1] D. Knuth.")
    assert any("tikzpicture 1" in w for w in doc.warnings)
    assert doc.meta.extra["counts"]["equations"] == 2 and doc.meta.tools["latex"]["display_envs"] == 2


@needs_pandoc
def test_latex_natbib_labels(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "ms.tex").write_text(r"""\documentclass{article}\begin{document}
\section{A} See \citet{kw} and \citep{kw}.
\begin{thebibliography}{1}
\bibitem[{Kingma and Welling(2014)}]{kw} D. Kingma and M. Welling. Auto-encoding variational Bayes. 2014.
\end{thebibliography}
\end{document}""", encoding="utf-8")
    doc = LatexSource().load(root / "ms.tex", workdir=tmp_path / "w")
    body = md.body(doc, page_anchors=False)
    assert "See Kingma and Welling (2014) and (Kingma and Welling, 2014)." in body
    assert doc.references[0].label == "Kingma and Welling, 2014"


@needs_pandoc
def test_latex_no_main(tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "part.tex").write_text(r"\section{x}", encoding="utf-8")
    with pytest.raises(LatexConversionFailed):
        LatexSource().load(tmp_path / "p", workdir=tmp_path / "w")


# 파이프라인 --------------------------------------------------------------------------------

def fake_mineru(zips: dict[str, Path], calls: list):
    """mineru.run 대신: 입력 stem → 미리 만든 zip을 복사한다."""

    def run(pdfs, outdir, *, exe=None, tier="standard", ocr_mode="auto", pages=None, log_name="mineru.log",
            on_tick=None, tick=5.0):
        calls.append({"inputs": [Path(p) for p in pdfs], "tier": tier})
        outdir.mkdir(parents=True, exist_ok=True)
        out = {}
        for p in pdfs:
            src = zips.get(Path(p).stem) or zips.get("*")
            if src:
                shutil.copy2(src, outdir / f"{Path(p).stem}.zip")
                out[p] = outdir / f"{Path(p).stem}.zip"
        return out

    return run


def test_pipeline_office_uses_flash(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(mineru, "run", fake_mineru({"sample": FX / "sample.mineru.zip",
                                                    "slides": FX / "slides.mineru.zip"}, calls))
    rs = pipeline.run([str(FX / "sample.docx"), str(FX / "slides.pptx")], tmp_path / "out", formats="markdown,document_json")
    assert [r.status for r in rs] == ["ok", "ok"] and calls[0]["tier"] == "flash" and len(calls) == 1
    assert all(p.parent.name == "inputs" for p in calls[0]["inputs"])  # 사본(작업 폴더)을 넣는다
    r = rs[0]
    assert r.route == "mineru-office" and r.input_kind == "office" and r.pages == 1
    assert r.sources["original"] == str((FX / "sample.docx").resolve()) and r.sources["mineru_zip"].endswith("sample.zip")
    meta = json.loads((tmp_path / "out" / "sample" / "meta.json").read_text(encoding="utf-8"))
    assert meta["route"] == "mineru-office" and meta["input_kind"] == "office"
    assert "slides: 4" in (tmp_path / "out" / "slides" / "paper.md").read_text(encoding="utf-8")


def test_pipeline_image_wraps_pdf(tmp_path, monkeypatch, sc_small):
    calls = []
    z = make_zip(tmp_path / "img.zip", sc_small, {"images/fig1.jpg": b"JPEG"})
    monkeypatch.setattr(mineru, "run", fake_mineru({"*": z}, calls))
    png = page_png(tmp_path / "scan.png")
    rs = pipeline.run([str(png)], tmp_path / "out")
    r = rs[0]
    assert r.status == "ok" and r.route == "mineru" and r.input_kind == "image", r.error
    assert calls[0]["tier"] == "standard" and calls[0]["inputs"][0].suffix == ".pdf"
    assert r.sources["pdf"].endswith("scan.pdf") and Path(r.sources["pdf"]).exists()
    doc = json.loads((tmp_path / "out" / "scan" / "document.json").read_text(encoding="utf-8"))
    assert doc["meta"]["extra"]["input_kind"] == "image" and doc["meta"]["pdf"].endswith("scan.pdf")


@needs_pandoc
def test_pipeline_local_latex(tmp_path):
    proj = latex_project(tmp_path / "proj")
    tgz = tarball(proj, tmp_path / "toy.tar.gz")
    rs = pipeline.run([str(tgz)], tmp_path / "out", formats="markdown,document_json")
    r = rs[0]
    assert r.status == "ok" and r.route == "latex" and r.input_kind == "latex" and r.slug == "toy", r.error
    d = tmp_path / "out" / "toy"
    paper = (d / "paper.md").read_text(encoding="utf-8")
    assert paper.startswith('---\ntitle: "A Synthetic LaTeX Paper"\nsource: toy.tar.gz (LaTeX 원본, pandoc ')
    assert (d / "images" / "box.png").exists() and "![](images/box.png)" in paper
    assert (d / "references.md").read_text(encoding="utf-8").startswith("# References\n\n- [1] D. Knuth.")


def text_pdf(path, text):
    import pymupdf

    d = pymupdf.open()
    page = d.new_page()
    page.insert_textbox(page.rect + (40, 40, -40, -40), text, fontsize=9)
    d.save(path)
    return path


@needs_pandoc
def test_pipeline_arxiv_latex_from_cache(tmp_path):
    """--source latex: 캐시의 e-print와 PDF로(네트워크 없이). 글자층 대조는 meta.latex_vs_pdf."""
    proj = latex_project(tmp_path / "proj")
    cache = tmp_path / "cache" / "arxiv"
    cache.mkdir(parents=True)
    tarball(proj, cache / "2611.00001v1.src")
    words_ = "toy problem introduction identity holds footnote method minimise extra more text results box figure"
    text_pdf(cache / "2611.00001v1.pdf", words_)
    rs = pipeline.run(["2611.00001v1"], tmp_path / "out", source="latex", cache=tmp_path / "cache")
    r = rs[0]
    assert r.status == "ok" and r.route == "latex" and r.arxiv_id == "2611.00001v1", r.error
    meta = json.loads((tmp_path / "out" / "2611.00001v1" / "meta.json").read_text(encoding="utf-8"))
    assert meta["latex_vs_pdf"]["recall"] >= 0.85 and meta["latex_vs_pdf"]["display_equations"] == 2
    assert r.sources["latex"].endswith("2611.00001v1.src")


@needs_pandoc
def test_pipeline_arxiv_latex_gate_rejects(tmp_path, monkeypatch):
    proj = latex_project(tmp_path / "proj")
    cache = tmp_path / "cache" / "arxiv"
    cache.mkdir(parents=True)
    tarball(proj, cache / "2611.00002v1.src")
    text_pdf(cache / "2611.00002v1.pdf", "completely different words " * 40)
    rs = pipeline.run(["2611.00002v1"], tmp_path / "out", source="latex", cache=tmp_path / "cache")
    r = rs[0]
    assert r.status == "failed" and r.error["code"] == "arxiv_unavailable"
    assert "회수율" in r.error["message"]
    meta = json.loads((tmp_path / "out" / "2611.00002v1" / "meta.json").read_text(encoding="utf-8"))
    assert any("회수율" in x for x in meta["latex_rejected"])


def test_eprint_pdf_only_is_none(tmp_path):
    c = arxiv.Client(tmp_path)
    (tmp_path / "arxiv").mkdir()
    (tmp_path / "arxiv" / "2611.00003v1.src").write_bytes(b"%PDF-1.4")
    assert c.eprint("2611.00003v1") is None


def test_options_source_latex():
    assert pipeline.Options(source="latex").validate().source == "latex"
    assert pipeline.Options().arxiv_latex is True
