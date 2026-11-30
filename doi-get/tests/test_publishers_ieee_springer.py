"""IEEE·Springer 출판사 규칙: 주소 바꾸기, PDF 주소 찾기, 판정 문구."""

from browser_fakes import page

from doi_get import publishers
from doi_get.fetch.browser import PageSnapshot
from doi_get.institution import Pages
from doi_get.judge import Screen, classify
from doi_get.locate import find_pdf_url
from doi_get.publishers import ieee, springer

XPLORE = "https://ieeexplore.ieee.org"
LINK = "https://link.springer.com"


def test_registry_has_both():
    names = [p.name for p in publishers.all_publishers()]
    assert "IEEE" in names and "Springer" in names
    assert publishers.for_url("http://ieeexplore.ieee.org/document/726791/").name == "IEEE"
    assert publishers.for_url(f"{LINK}/article/10.1007/x").name == "Springer"
    assert publishers.for_url("https://fsso.springer.com/saml/login").name == "Springer"
    assert publishers.for_url("https://ieee.org/") is None


def test_ieee_article_url():
    # Crossref의 http, 끝 / 꼴을 https 정식 주소로
    assert publishers.article_url("http://ieeexplore.ieee.org/document/726791/") == (
        f"{XPLORE}/document/726791"
    )
    assert ieee.article_url(f"{XPLORE}/abstract/document/1532370") == f"{XPLORE}/document/1532370"
    assert ieee.article_url(f"{XPLORE}/stamp/stamp.jsp?tp=&arnumber=726791") == (
        f"{XPLORE}/document/726791"
    )
    assert ieee.article_url(f"{XPLORE}/Xplore/home.jsp") is None
    # 바꾸지 못하면 원래 주소 그대로
    assert publishers.article_url(f"{XPLORE}/Xplore/home.jsp") == f"{XPLORE}/Xplore/home.jsp"


def test_ieee_pdf_url_from_stamp_frame():
    stamp = PageSnapshot(
        url=f"{XPLORE}/stamp/stamp.jsp?tp=&arnumber=726791",
        html='<iframe src="https://ieeexplore.ieee.org/ielx4/5/15641/00726791.pdf'
        '?tp=&amp;arnumber=726791&amp;isnumber=15641" frameborder=0></iframe>',
    )
    assert ieee.pdf_url(stamp) == (
        f"{XPLORE}/ielx4/5/15641/00726791.pdf?tp=&arnumber=726791&isnumber=15641"
    )


def test_ieee_pdf_url_from_article_number():
    # 논문 페이지에 citation_pdf_url이 없으면 PDF를 바로 주는 getPDF.jsp
    assert find_pdf_url(page("ieee_article")) == (
        f"{XPLORE}/stampPDF/getPDF.jsp?tp=&arnumber=726791&ref="
    )
    assert ieee.pdf_url(PageSnapshot(url=f"{XPLORE}/", html="")) is None


def test_springer_article_url():
    # Crossref의 link.springer.com/<DOI> 꼴
    assert publishers.article_url("http://link.springer.com/10.1007/s11263-015-0816-y") == (
        f"{LINK}/article/10.1007/s11263-015-0816-y"
    )
    assert springer.article_url(f"{LINK}/10.1134/S1061830920080082") == (
        f"{LINK}/article/10.1134/S1061830920080082"
    )
    # 책의 장
    assert springer.article_url("http://link.springer.com/10.1007/978-3-319-24574-4_28") == (
        f"{LINK}/chapter/10.1007/978-3-319-24574-4_28"
    )
    # 이미 정식 주소면 같은 꼴
    for kind in ("article", "chapter"):
        url = f"{LINK}/{kind}/10.1007/978-3-319-24574-4_28"
        assert springer.article_url(url) == url
    assert springer.article_url(f"{LINK}/journal/11263") is None


def test_springer_uses_citation_pdf_url():
    assert find_pdf_url(page("springer_article")) == (
        f"{LINK}/content/pdf/10.1007/s11263-015-0816-y.pdf"
    )


def test_springer_pdf_url_rules():
    url = f"{LINK}/article/10.1007/s11263-015-0816-y"
    button = PageSnapshot(
        url=url, html='<a href="/content/pdf/10.1007/s11263-015-0816-y.pdf" download>PDF</a>'
    )
    assert springer.pdf_url(button) == f"{LINK}/content/pdf/10.1007/s11263-015-0816-y.pdf"
    bare = PageSnapshot(url=url, html="<html></html>")
    assert springer.pdf_url(bare) == f"{LINK}/content/pdf/10.1007/s11263-015-0816-y.pdf"
    assert springer.pdf_url(PageSnapshot(url=f"{LINK}/", html="")) is None


def test_ieee_blocked_screen():
    snap = page("ieee_blocked")
    seen = classify(snap, Pages(), publishers.phrases_for(snap.url))
    assert seen.screen is Screen.BLOCKED


def test_ieee_blocked_by_own_phrase():
    # 공통 문구가 없어도 IEEE 문구로 차단을 알아본다
    snap = PageSnapshot(
        url=f"{XPLORE}/document/1", title="IEEE Xplore", text="Unusual Traffic Detected (Error 418)"
    )
    seen = classify(snap, Pages(), (ieee.PUBLISHER.phrases,))
    assert seen.screen is Screen.BLOCKED and seen.phrase == "unusual traffic detected"


def test_springer_paywall_screen():
    snap = page("springer_paywall")
    seen = classify(snap, Pages(), publishers.phrases_for(snap.url))
    assert seen.screen is Screen.NOT_SUBSCRIBED
    only = classify(snap, Pages(), (springer.PUBLISHER.phrases,))
    assert only.screen is Screen.NOT_SUBSCRIBED


def test_springer_article_is_not_paywall():
    snap = page("springer_article")
    assert classify(snap, Pages(), publishers.phrases_for(snap.url)).screen is Screen.OTHER
