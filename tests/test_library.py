"""서재 색인(FTS5 검색), 참고문헌 식별·서재 안 인용, Crossref(가짜 응답, 네트워크 없음)."""
import json

import pytest

from paperparse.core.document import Block, Document, Meta, Reference
from paperparse.library import LibraryIndex, SearchError, crossref
from paperparse.library import refs as R
from paperparse.library.index import fts_query


def write_doc(root, did, doc, **rec):
    d = root / did
    d.mkdir(parents=True, exist_ok=True)
    (d / "document.json").write_text(doc.to_json(), encoding="utf-8")
    return {"id": did, "slug": did, "title": doc.meta.title, "out_dir": str(d), "route": rec.pop("route", "mineru"),
            "updated": rec.pop("updated", "2026-11-30T00:00:00Z"), **rec}


def resnet():
    d = Document(meta=Meta(title="Deep Residual Learning for Image Recognition", arxiv_id="1512.03385v1",
                           route="arxiv-html"))
    d.add(Block("title", "Deep Residual Learning for Image Recognition"))
    d.add(Block("heading", "3 Deep Residual Learning", level=2))
    d.add(Block("heading", "3.1 Residual Learning", level=3))
    d.add(Block("paragraph", "We let the stacked layers fit a **residual** mapping $F(x) = H(x) - x$.", page=3))
    d.add(Block("equation", r"\mathbf{y} = \mathcal{F}(\mathbf{x}, \{W_i\}) + \mathbf{x}", page=3))
    d.add(Block("table", "<table><tr><td>layer name</td><td>output size</td></tr><tr><td>conv1</td><td>112x112</td></tr></table>",
                page=5))
    d.add(Block("caption", "Figure 2: Residual learning: a building block.", page=2))
    d.add(Block("page_number", "3", page=3))
    d.add(Block("heading", "References", level=2))
    d.add(Block("references"))
    d.references = [Reference("[1] K. Simonyan and A. Zisserman. Very deep convolutional networks for large-scale "
                              "image recognition. In ICLR, 2015.", page=9)]
    return d


def citing(title, ref_text, **meta):
    d = Document(meta=Meta(title=title, **meta))
    d.add(Block("paragraph", "본문에서 잔차 연결을 쓴다. Residual nets are deep.", page=1))
    d.add(Block("heading", "References", level=2))
    d.add(Block("references"))
    d.references = [Reference(ref_text, page=2), Reference("[2] A. Nobody. Unrelated work on cats. 2001.", page=2)]
    return d


@pytest.fixture
def lib(tmp_path):
    ix = LibraryIndex(tmp_path / "library.sqlite")
    yield ix
    ix.close()


def test_fts_query():
    assert fts_query("residual learning") == '"residual"* AND "learning"*'
    assert fts_query('"deep residual" -cats') == '"deep residual" NOT "cats"*'
    assert fts_query("ResNet-50") == '"ResNet 50"*'
    with pytest.raises(SearchError):
        fts_query("  ?? ")


def test_index_search_types_and_sync(lib, tmp_path):
    a = write_doc(tmp_path / "docs", "dA", resnet(), route="arxiv-html")
    b = write_doc(tmp_path / "docs", "dB", citing("Korean Notes", "[1] X. Y. Some other paper. 2020."))
    assert lib.sync([a, b]) == {"indexed": 2, "removed": 0, "total": 2}
    assert lib.sync([a, b])["indexed"] == 0  # 바뀐 것이 없으면 다시 넣지 않는다
    r = lib.search("residual mapping")
    hit = r["hits"][0]
    assert r["total"] == 1 and hit["doc"] == "dA" and hit["type"] == "paragraph" and hit["page"] == 3
    assert hit["heading"] == "3 Deep Residual Learning › 3.1 Residual Learning"
    assert "<mark>residual</mark>" in hit["snippet_html"] and "<" not in hit["snippet"]
    assert hit["block"] and hit["title"] == "Deep Residual Learning for Image Recognition"
    # 수식(LaTeX 낱말), 표 칸, 캡션, 참고문헌, 한글
    assert lib.search("mathcal")["hits"][0]["type"] == "equation"
    assert lib.search("conv1")["hits"][0]["type"] == "table"
    assert lib.search("building block", types="figure")["hits"][0]["type"] == "caption"
    ref = lib.search("Simonyan", types="references")["hits"][0]
    assert ref["type"] == "reference" and ref["ref"] == 0 and ref["page"] == 9 and ref["block"]
    assert lib.search("잔차")["hits"][0]["doc"] == "dB"
    # 문서·종류로 거르기, 머리글·쪽 번호는 색인하지 않음
    assert {h["doc"] for h in lib.search("residual")["hits"]} == {"dA", "dB"}
    assert {h["doc"] for h in lib.search("residual", doc="dB")["hits"]} == {"dB"}
    assert lib.search("residual", types="heading")["total"] == 2
    assert lib.search("recognition", types="title")["hits"][0]["block"]
    with pytest.raises(SearchError):
        lib.search("residual", types="nope")
    # 지운 문서는 sync가 뺀다
    assert lib.sync([b])["removed"] == 1 and lib.search("mathcal")["total"] == 0
    # document.json이 바뀌면 다시 넣는다
    d2 = citing("Korean Notes", "[1] X. Y. Some other paper. 2020.")
    d2.add(Block("paragraph", "brand new sentence about transformers", page=1))
    (tmp_path / "docs" / "dB" / "document.json").write_text(d2.to_json(), encoding="utf-8")
    assert lib.index_record(dict(b, updated="2026-12-01T00:00:00Z")) and lib.search("transformers")["total"] == 1


def test_reference_keys_and_match():
    k = R.reference_keys(Reference("[3] K. He, X. Zhang, S. Ren, and J. Sun. Deep residual learning for image "
                                   "recognition. In CVPR, 2016."))
    assert k["norm_title"] == "deep residual learning for image recognition" and k["first_author"] == "he"
    assert k["year"] == "2016" and k["doi"] is None
    k2 = R.reference_keys(Reference("Kingma D P and Welling M 2013 Auto-encoding variational Bayes arXiv:1312.6114v10"))
    assert k2["arxiv"] == "1312.6114"
    k3 = R.reference_keys(Reference("J. Doe, “A title,” J. Appl. Phys., vol. 1, 2000, doi: 10.1063/1.350346."))
    assert k3["doi"] == "10.1063/1.350346" and k3["source"] == "text"
    doc = {"doi": "10.1063/1.350346", "arxiv": "1512.03385", "norm_title": "deep residual learning for image recognition"}
    assert R.match(k, doc) == "title" and R.match(k3, doc) == "doi"
    assert R.match({"arxiv": "1512.03385"}, doc) == "arxiv"
    # 참고문헌 글을 풀지 못해도 긴 제목이 글 속에 있으면 맞춘다(짧은 제목은 안 함)
    assert R.match({"text_norm": "he k et al 2016 deep residual learning for image recognition cvpr"}, doc) == "title"
    assert R.match({"text_norm": "a deep net"}, {"norm_title": "deep net"}) is None
    assert R.surname("He, Kaiming") == "he" and R.surname("Bang J-Y") == "bang"


def test_citations_and_graph(lib, tmp_path):
    root = tmp_path / "docs"
    a = write_doc(root, "dA", resnet())
    b = write_doc(root, "dB", citing("Paper B", "[1] K. He, X. Zhang, S. Ren, and J. Sun. Deep residual learning for "
                                                 "image recognition. In CVPR, 2016."))
    c = write_doc(root, "dC", citing("Paper C", "[1] He et al. Some title. arXiv:1512.03385, 2015."))
    dd = Document(meta=Meta(title="Paper D"))
    dd.add(Block("paragraph", "Published in J. Test. DOI: 10.1234/abcd.5678", page=1))
    d = write_doc(root, "dD", dd)
    e = write_doc(root, "dE", citing("Paper E", "[1] Q. Q. Cited by DOI. J. X, 2020. doi:10.1234/ABCD.5678"))
    lib.sync([a, b, c, d, e])
    ca = lib.citations("dA")
    assert {x["doc"]: x["via"] for x in ca["cited_by"]} == {"dB": "title", "dC": "arxiv"} and ca["cites"] == []
    cb = lib.citations("dB")
    assert cb["cites"][0]["doc"] == "dA" and cb["cites"][0]["ref"] == 0 and "Deep residual" in cb["cites"][0]["ref_text"]
    assert lib.citations("dE")["cites"][0] == {**lib.citations("dE")["cites"][0], "doc": "dD", "via": "doi"}
    g = lib.graph()
    assert {n["id"] for n in g["nodes"]} == {"dA", "dB", "dC", "dD", "dE"}
    assert {(x["source"], x["target"]) for x in g["edges"]} == {("dB", "dA"), ("dC", "dA"), ("dE", "dD")}
    assert next(n for n in g["nodes"] if n["id"] == "dA")["cited_by"] == 2
    lib.remove("dA")
    assert {(x["source"], x["target"]) for x in lib.graph()["edges"]} == {("dE", "dD")}


# Crossref --------------------------------------------------------------------------

ITEM_RESNET = {"DOI": "10.1109/CVPR.2016.90", "title": ["Deep Residual Learning for Image Recognition"],
               "author": [{"family": "He", "given": "Kaiming"}, {"family": "Zhang"}],
               "issued": {"date-parts": [[2016, 6]]}}
ITEM_ARXIV = {"DOI": "10.48550/arXiv.1312.6114", "title": ["Auto-Encoding Variational Bayes"],
              "author": [{"family": "Kingma"}], "issued": {"date-parts": [[2013]]}}
ITEM_OTHER = {"DOI": "10.1/other", "title": ["Deep Residual Learning for Image Recognition"],
              "author": [{"family": "Smith"}], "issued": {"date-parts": [[2016]]}}


class FakeFetch:
    def __init__(self, items_for):
        self.items_for, self.urls = items_for, []

    def __call__(self, url):
        self.urls.append(url)
        for key, items in self.items_for.items():
            if key.lower() in url.lower().replace("+", " ").replace("%20", " "):
                return {"status": "ok", "message": {"items": items}}
        return {"status": "ok", "message": {"items": []}}


def test_crossref_verify_and_cache(tmp_path):
    from paperparse.exporters.bibtex import parse

    fetch = FakeFetch({"residual": [ITEM_OTHER, ITEM_RESNET], "variational": [ITEM_ARXIV]})
    cl = crossref.Client(tmp_path / "cache", fetch=fetch, interval=0)
    f = parse(Reference("[3] K. He, X. Zhang, S. Ren, and J. Sun. Deep residual learning for image recognition. "
                        "In CVPR, 2016."))
    got = crossref.resolve(f, cl)
    assert got["doi"] == "10.1109/cvpr.2016.90" and got["via"] == "crossref" and got["score"] >= 0.9  # Smith는 저자가 달라 버림
    assert crossref.resolve(f, cl)["doi"] == got["doi"] and cl.requests == 1  # 캐시
    assert "User-Agent" not in fetch.urls[0] and "mailto" not in fetch.urls[0]
    # 연도가 다르면 버린다
    f2 = parse(Reference("[3] K. He. Deep residual learning for image recognition. In CVPR, 1999."))
    assert crossref.resolve(f2, cl) is None
    # arXiv DOI면 arXiv ID도
    f3 = parse(Reference("[9] D. P. Kingma and M. Welling. Auto-encoding variational Bayes. In ICLR, 2014."))
    assert crossref.resolve(f3, cl)["arxiv_id"] == "1312.6114"
    # 아무 후보도 안 맞으면 None
    assert crossref.resolve(parse(Reference("[1] A. Nobody. Unrelated work on cats and dogs. 2001.")), cl) is None


def test_crossref_resolve_document_and_bibtex(tmp_path):
    from paperparse.exporters import bibtex

    doc = Document(meta=Meta(title="T"))
    doc.references = [
        Reference("[1] K. He, X. Zhang, S. Ren, and J. Sun. Deep residual learning for image recognition. In CVPR, 2016."),
        Reference("[2] J. Doe, “A known one,” J. Appl. Phys., vol. 1, 2000, doi: 10.1063/1.350346."),
        Reference("[3] A. Nobody. Unrelated work on cats and dogs. 2001."),
    ]
    d = tmp_path / "doc"
    d.mkdir()
    (d / "document.json").write_text(doc.to_json(), encoding="utf-8")
    bibtex.export(doc, d)
    cl = crossref.Client(tmp_path / "cache", fetch=FakeFetch({"residual": [ITEM_RESNET]}), interval=0)
    stats = crossref.resolve_document(d, cl)
    assert stats == {"resolved": 1, "text": 1, "unresolved": 1, "requests": 2}
    js = json.loads((d / "references.json").read_text(encoding="utf-8"))
    assert js[0]["doi"] == "10.1109/cvpr.2016.90" and js[0]["doi_source"] == "crossref" and js[0]["crossref_score"]
    assert js[1]["doi_source"] == "text" and "doi" not in js[2]
    bib = (d / "references.bib").read_text(encoding="utf-8")
    assert "doi = {10.1109/cvpr.2016.90}" in bib and "doi_source = {crossref}" in bib
    saved = Document.from_json((d / "document.json").read_text(encoding="utf-8"))
    assert saved.references[0].extra["resolved"]["via"] == "crossref"
    # 이미 찾은 항목은 다시 묻지 않는다
    assert crossref.resolve_document(d, cl)["requests"] == 0


def test_crossref_network_error_stops(tmp_path):
    import urllib.error

    def broken(url):
        raise urllib.error.URLError("no route")

    doc = Document()
    doc.references = [Reference(f"[{i}] A. B. A long enough reference title number {i}. 2001.") for i in range(3)]
    cl = crossref.Client(tmp_path / "c", fetch=broken, interval=0)
    stats = crossref.resolve_references(doc, cl)
    assert "error" in stats and stats["requests"] == 0


def test_crossref_enricher_hook(tmp_path):
    from paperparse.exporters import bibtex

    cl = crossref.Client(tmp_path / "c", fetch=FakeFetch({"residual": [ITEM_RESNET]}), interval=0)
    doc = Document()
    doc.references = [Reference("[1] K. He, X. Zhang. Deep residual learning for image recognition. In CVPR, 2016.")]
    bibtex.ENRICHERS.append(crossref.enricher(cl))
    try:
        es = bibtex.entries(doc)
    finally:
        bibtex.ENRICHERS.clear()
    assert es[0]["doi"] == "10.1109/cvpr.2016.90" and es[0]["doi_source"] == "crossref"


def test_crossref_processor(tmp_path, monkeypatch):
    from paperparse.core.registry import processor
    from paperparse.jobs.runner import make_options

    fetch = FakeFetch({"residual": [ITEM_RESNET]})
    monkeypatch.setattr(crossref, "_http_get", fetch)
    monkeypatch.setattr(crossref, "MIN_INTERVAL", 0)
    doc = Document()
    doc.references = [Reference("[1] K. He, X. Zhang. Deep residual learning for image recognition. In CVPR, 2016.")]
    out = processor("crossref")(doc, None)
    assert out.references[0].extra["doi"] == "10.1109/cvpr.2016.90" and out.extra["crossref"]["resolved"] == 1
    o = make_options({"network_lookups": True}, tmp_path)
    assert o.chain("mineru")[-1] == "crossref" and o.chain("arxiv-html") == ["references", "crossref"]
    assert "crossref" not in make_options({}, tmp_path).chain("mineru")
