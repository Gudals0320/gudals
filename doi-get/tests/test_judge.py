from browser_fakes import page, probe

from doi_get.fetch.browser import PageSnapshot, PdfProbe
from doi_get.institution import load_institution
from doi_get.judge import Screen, classify, html_text, is_pdf, probe_as_page
from doi_get.publishers import phrases_for

PAGES = load_institution("seoul").pages


def seen(snap):
    return classify(snap, PAGES, phrases_for(snap.url)).screen


def test_is_pdf():
    assert is_pdf(probe("nature_pdf"))
    assert is_pdf(PdfProbe(url="u", content_type="Application/PDF; qs=1", head=b"%PDF-1.4"))
    assert not is_pdf(PdfProbe(url="u", content_type="application/pdf", head=b"<html>"))
    assert not is_pdf(PdfProbe(url="u", content_type="text/html", head=b"%PDF-1.4"))
    assert not is_pdf(PdfProbe(url="u", content_type=None, head=b"%PDF-1.4"))


def test_fixtures_classified():
    assert seen(page("sciencedirect_blocked")) is Screen.BLOCKED
    assert seen(page("openathens_404")) is Screen.PROXY_NOT_FOUND
    assert seen(page("openathens_login")) is Screen.LOGIN
    assert seen(page("nature_paywall")) is Screen.NOT_SUBSCRIBED
    assert seen(page("nature_article")) is Screen.OTHER


def test_blocked_wins_over_not_subscribed():
    snap = PageSnapshot(
        url="https://x.example/", title="Buy this article", text="Verify you are human"
    )
    assert seen(snap) is Screen.BLOCKED


def test_blocked_by_url():
    assert seen(PageSnapshot(url="https://x.example/captcha?r=1")) is Screen.BLOCKED


def test_login_by_url():
    snap = PageSnapshot(url="https://login.openathens.net/saml/2/sso/x", title="Wait")
    assert seen(snap) is Screen.LOGIN


def test_phrase_match_ignores_case_and_spaces():
    snap = PageSnapshot(url="https://x.example/", text="ACCESS   THROUGH\nyour institution")
    assert seen(snap) is Screen.NOT_SUBSCRIBED


def test_probe_as_page():
    got = probe_as_page(probe("nature_paywall_pdf"))
    assert got.title == "Deep learning | Nature"
    assert "authorization" not in got.text  # script는 뺀다
    assert classify(got, PAGES, phrases_for(got.url)).screen is Screen.NOT_SUBSCRIBED


def test_html_text_cut_script():
    assert "captcha" not in html_text("<p>hi</p><script>var captcha = 1; ...")
