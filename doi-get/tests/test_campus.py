import pytest
from browser_fakes import FakeBrowser, FakeSession, page, probe

from doi_get.auth.library import LibraryError
from doi_get.campus import CampusAccess
from doi_get.fetch.browser import BrowserError, PdfProbe
from doi_get.pipeline import Paper
from doi_get.verdict import Code

NATURE = Paper(doi="10.1038/nature14539", url="https://www.nature.com/articles/nature14539")


class FakeLibrary:
    def __init__(self, inst, fail=None):
        self.institution = inst
        self.fail = fail

    def validate(self, token):
        if self.fail:
            raise self.fail
        return True

    def post_json(self, url, body, token=None):
        return {
            "success": True,
            "data": {
                "statusCode": "200",
                "data": {"sessionInitiatorUrl": "https://login.openathens.net/account/sso?t=one"},
            },
        }


class Store:
    def load(self, api_base):
        return "tok"

    def save(self, api_base, token):
        raise AssertionError("로그인하지 않아야 한다")


def make(browser, fail=None):
    return CampusAccess(browser, lambda inst: FakeLibrary(inst, fail), store=Store())


def test_no_url():
    out = make(FakeBrowser())(Paper(doi="10.1/x"), "seoul")
    assert out.code is Code.NOT_FOUND


def test_pdf_missing_on_page():
    snap = page("nature_article")
    bare = type(snap)(url=snap.url, title=snap.title, text="Deep learning", html="<html></html>")
    out = make(FakeBrowser(FakeSession(bare)))(NATURE, "seoul")
    assert out.code is Code.NOT_FOUND and "PDF 주소를 찾지 못했습니다" in out.reason


def test_pdf_missing_on_paywall_page():
    snap = page("nature_paywall")
    bare = type(snap)(url=snap.url, title=snap.title, text=snap.text, html="<html></html>")
    out = make(FakeBrowser(FakeSession(bare)))(NATURE, "seoul")
    assert out.code is Code.NOT_SUBSCRIBED


@pytest.mark.parametrize(
    "status, code",
    [(403, Code.NOT_SUBSCRIBED), (200, Code.NOT_FOUND), (500, Code.NOT_FOUND)],
)
def test_pdf_not_pdf_without_phrases(status, code):
    junk = PdfProbe(
        url="https://www.nature.com/x.pdf",
        status=status,
        content_type="text/html",
        head=b"<html><body>?</body></html>",
    )
    out = make(FakeBrowser(FakeSession(page("nature_article"), pdf=junk)))(NATURE, "seoul")
    assert out.code is code


def test_pdf_blocked():
    blocked = PdfProbe(
        url="https://www.nature.com/x.pdf",
        status=200,
        content_type="text/html",
        head=b"<title>Just a moment...</title>",
    )
    out = make(FakeBrowser(FakeSession(page("nature_article"), pdf=blocked)))(NATURE, "seoul")
    assert out.code is Code.BLOCKED


def test_ok_pdf_url_masked():
    snap = page("nature_article")
    html = snap.html.replace("nature14539.pdf", "nature14539.pdf?token=SECRET")
    s = type(snap)(url=snap.url, title=snap.title, text=snap.text, html=html)
    out = make(FakeBrowser(FakeSession(s, pdf=probe("nature_pdf"))))(NATURE, "seoul")
    assert out.code is Code.OK and "SECRET" not in out.pdf_url


def test_library_error_is_error():
    out = make(FakeBrowser(), fail=LibraryError("도서관 API가 HTTP 503으로 응답했습니다"))(
        NATURE, "seoul"
    )
    assert out.code is Code.ERROR and "503" in out.reason


def test_browser_error_is_error():
    class Broken(FakeSession):
        def open(self, url):
            raise BrowserError("주소를 열지 못했습니다: net::ERR_NAME_NOT_RESOLVED")

    out = make(FakeBrowser(Broken(None)))(NATURE, "seoul")
    assert out.code is Code.ERROR and "ERR_NAME_NOT_RESOLVED" in out.reason
