from browser_fakes import page

from doi_get.fetch.browser import PageSnapshot
from doi_get.locate import citation_pdf_url, find_pdf_url, meta_contents


def test_citation_pdf_url_from_fixture():
    assert find_pdf_url(page("nature_article")) == "https://www.nature.com/articles/nature14539.pdf"


def test_relative_and_property():
    snap = PageSnapshot(
        url="https://pub.example/a/1",
        html='<meta property="CITATION_PDF_URL" content=" /a/1.pdf ">',
    )
    assert citation_pdf_url(snap) == "https://pub.example/a/1.pdf"


def test_first_of_many_and_entities():
    html = (
        '<meta name="citation_pdf_url" content="https://x.example/p.pdf?a=1&amp;b=2">'
        '<meta name="citation_pdf_url" content="https://x.example/other.pdf">'
    )
    assert meta_contents(html, "citation_pdf_url")[0] == "https://x.example/p.pdf?a=1&b=2"


def test_no_tag_unknown_publisher():
    snap = PageSnapshot(url="https://unknown.example/a", html="<html><body>hi</body></html>")
    assert find_pdf_url(snap) is None


def test_broken_html():
    snap = PageSnapshot(
        url="https://x.example/", html='<meta name="citation_pdf_url" content="/p.pdf"><<<'
    )
    assert find_pdf_url(snap) == "https://x.example/p.pdf"


def test_falls_back_to_publisher_rule():
    snap = PageSnapshot(
        url="https://www.sciencedirect.com/science/article/pii/S0092867418301545",
        html='<script>{"linkToPdf":"\\u002Fscience\\u002Farticle\\u002Fpii\\u002FS0092867418301545\\u002Fpdfft?md5=ab&pid=1-s2.0-S0092867418301545-main.pdf"}</script>',
    )
    assert find_pdf_url(snap) == (
        "https://www.sciencedirect.com/science/article/pii/S0092867418301545/pdfft"
        "?md5=ab&pid=1-s2.0-S0092867418301545-main.pdf"
    )
