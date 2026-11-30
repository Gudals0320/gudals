from doi_get import publishers
from doi_get.fetch.browser import PageSnapshot
from doi_get.publishers import COMMON, Publisher, elsevier

PII = "S0092867418301545"


def test_registry_finds_modules():
    names = [p.name for p in publishers.all_publishers()]
    assert "Elsevier" in names
    assert all(isinstance(p, Publisher) for p in publishers.all_publishers())


def test_for_url_by_host():
    assert (
        publishers.for_url(f"https://linkinghub.elsevier.com/retrieve/pii/{PII}").name == "Elsevier"
    )
    assert publishers.for_url("https://www.sciencedirect.com/x").name == "Elsevier"
    assert publishers.for_url("https://notsciencedirect.com/x") is None
    assert publishers.for_url("https://www.nature.com/articles/x") is None
    assert publishers.for_url(None) is None


def test_elsevier_article_url():
    url = f"https://linkinghub.elsevier.com/retrieve/pii/{PII}"
    assert publishers.article_url(url) == f"https://www.sciencedirect.com/science/article/pii/{PII}"
    # 이미 ScienceDirect 주소면 그대로 같은 꼴
    sd = f"https://www.sciencedirect.com/science/article/pii/{PII}"
    assert publishers.article_url(sd) == sd
    # 모르는 출판사는 그대로
    assert publishers.article_url("https://www.nature.com/articles/x") == (
        "https://www.nature.com/articles/x"
    )


def test_elsevier_pdf_url_rules():
    base = f"https://www.sciencedirect.com/science/article/pii/{PII}"
    href = PageSnapshot(
        url=base, html=f'<a href="/science/article/pii/{PII}/pdfft?md5=x&amp;pid=y">PDF</a>'
    )
    assert elsevier.pdf_url(href) == f"{base}/pdfft?md5=x&pid=y"
    bare = PageSnapshot(url=base, html="<html></html>")
    assert elsevier.pdf_url(bare) == f"{base}/pdfft"
    assert elsevier.pdf_url(PageSnapshot(url="https://www.sciencedirect.com/", html="")) is None


def test_phrases_for():
    got = publishers.phrases_for("https://www.sciencedirect.com/x", None, "https://a.example/")
    assert got[0] is COMMON and got[1] is elsevier.PUBLISHER.phrases and len(got) == 2
