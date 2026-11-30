"""M4 출판사 규칙: Wiley, ACS, Taylor & Francis. 예시 응답으로 cli까지 재현한다."""

import json
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
from browser_fakes import FakeBrowser, FakeSession, page, probe
from library_fakes import fixture

from doi_get import cli, publishers
from doi_get.auth.session import TokenStore
from doi_get.fetch.browser import PageSnapshot
from doi_get.institution import load_institution
from doi_get.judge import Screen, classify, probe_as_page
from doi_get.locate import find_pdf_url
from doi_get.publishers import acs, tandf, wiley

API = "https://lib.hanyang.ac.kr/pyxis-api"
TOKEN = "tok-saved-abc"
CROSSREF = Path(__file__).parent / "fixtures" / "crossref"
WILEY = "10.1002/anie.201915233"
ACS = "10.1021/jacs.9b11333"
TANDF = "10.1080/01621459.2020.1759990"
NAMES = {WILEY: "anie201915233", ACS: "jacs9b11333", TANDF: "jasa1759990"}


# --- 등록과 호스트 ---


def test_registered():
    names = {p.name for p in publishers.all_publishers()}
    assert {"Wiley", "ACS", "Taylor & Francis"} <= names


@pytest.mark.parametrize(
    "url, name",
    [
        ("https://onlinelibrary.wiley.com/doi/10.1002/anie.201915233", "Wiley"),
        ("https://agupubs.onlinelibrary.wiley.com/doi/10.1029/2019GL1", "Wiley"),
        ("http://doi.wiley.com/10.1002/app.49508", "Wiley"),
        ("https://pubs.acs.org/doi/10.1021/jacs.9b11333", "ACS"),
        ("https://www.tandfonline.com/doi/full/10.1080/1", "Taylor & Francis"),
        ("https://tandfonline.com/doi/abs/10.1080/1", "Taylor & Francis"),
    ],
)
def test_for_url(url, name):
    assert publishers.for_url(url).name == name


def test_for_url_not_lookalike():
    assert publishers.for_url("https://notwiley.com/doi/10.1002/x") is None
    assert publishers.for_url("https://acs.org.example.com/doi/10.1021/x") is None


# --- 논문 주소 바꾸기 ---


@pytest.mark.parametrize(
    "given, want",
    [
        # Crossref가 주는 꼴은 redirector가 그대로 받는다
        (
            "https://onlinelibrary.wiley.com/doi/10.1002/anie.201915233",
            "https://onlinelibrary.wiley.com/doi/10.1002/anie.201915233",
        ),
        (
            "http://doi.wiley.com/10.1002/app.49508",
            "https://onlinelibrary.wiley.com/doi/10.1002/app.49508",
        ),
        (
            "https://agupubs.onlinelibrary.wiley.com/doi/abs/10.1029/2019GL085000",
            "https://onlinelibrary.wiley.com/doi/10.1029/2019GL085000",
        ),
        (
            "https://pubs.acs.org/doi/10.1021/jacs.9b11333",
            "https://pubs.acs.org/doi/10.1021/jacs.9b11333",
        ),
        (
            "http://pubs.acs.org/doi/abs/10.1021/ie000000x",
            "https://pubs.acs.org/doi/10.1021/ie000000x",
        ),
        (
            "https://www.tandfonline.com/doi/full/10.1080/01621459.2020.1759990",
            "https://www.tandfonline.com/doi/full/10.1080/01621459.2020.1759990",
        ),
        (
            "http://tandfonline.com/doi/abs/10.1080/00207543.2020.1743894",
            "https://www.tandfonline.com/doi/full/10.1080/00207543.2020.1743894",
        ),
    ],
)
def test_article_url(given, want):
    assert publishers.article_url(given) == want


def test_article_url_without_doi_is_kept():
    for url in ("https://onlinelibrary.wiley.com/", "https://pubs.acs.org/journal/jacsat"):
        assert publishers.article_url(url) == url


# --- PDF 주소 ---


def test_acs_real_page_uses_citation_pdf_url():
    got = find_pdf_url(page("acs_article"))
    assert got == "https://pubs.acs.org/jacsat/article-pdf/141/43/17023/15186139/ja9b11333.pdf"


def test_acs_rule_without_meta():
    snap = page("acs_article")
    # citation 태그가 없어도 PDF 단추의 href로 같은 주소
    bare = PageSnapshot(url=snap.url, html=snap.html.replace("citation_pdf_url", "x"))
    assert find_pdf_url(bare) == (
        "https://pubs.acs.org/jacsat/article-pdf/141/43/17023/15186139/ja9b11333.pdf"
    )
    # 단추도 없으면 citation_doi로 /doi/pdf/
    meta_only = PageSnapshot(url=snap.url, html='<meta name="citation_doi" content="10.1021/x.1">')
    assert acs.pdf_url(meta_only) == "https://pubs.acs.org/doi/pdf/10.1021/x.1"
    old = PageSnapshot(url="https://pubs.acs.org/doi/abs/10.1021/x.2", html="")
    assert acs.pdf_url(old) == "https://pubs.acs.org/doi/pdf/10.1021/x.2"
    assert acs.pdf_url(PageSnapshot(url="https://pubs.acs.org/", html="")) is None


def test_wiley_rule():
    snap = PageSnapshot(url="https://onlinelibrary.wiley.com/doi/full/10.1002/anie.201915233")
    assert (
        wiley.pdf_url(snap)
        == "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/anie.201915233"
    )
    meta = PageSnapshot(
        url="https://onlinelibrary.wiley.com/toc/x",
        html='<meta name="citation_doi" content="10.1002/app.49508">',
    )
    assert wiley.pdf_url(meta) == "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/app.49508"
    assert wiley.pdf_url(PageSnapshot(url="https://onlinelibrary.wiley.com/")) is None


def test_tandf_rule():
    snap = PageSnapshot(url="https://www.tandfonline.com/doi/full/10.1080/01621459.2020.1759990")
    assert tandf.pdf_url(snap) == (
        "https://www.tandfonline.com/doi/pdf/10.1080/01621459.2020.1759990"
    )
    meta = PageSnapshot(
        url="https://www.tandfonline.com/toc/x",
        html='<meta name="dc.Identifier" scheme="doi" content="10.1080/00207543.2020.1743894">',
    )
    assert tandf.pdf_url(meta) == (
        "https://www.tandfonline.com/doi/pdf/10.1080/00207543.2020.1743894"
    )
    assert tandf.pdf_url(PageSnapshot(url="https://www.tandfonline.com/")) is None


# --- 판정 문구 ---


def see(snap):
    pages = load_institution("seoul").pages
    return classify(snap, pages, publishers.phrases_for(snap.url))


@pytest.mark.parametrize("name", ["wiley_blocked", "tandf_blocked", "acs_blocked"])
def test_cloudflare_screens_are_blocked(name):
    assert see(page(name)).screen is Screen.BLOCKED


def test_cloudflare_text_without_title_is_blocked():
    snap = page("wiley_blocked")
    untitled = PageSnapshot(url=snap.url, title="", text=snap.text)
    assert see(untitled).screen is Screen.BLOCKED


def test_acs_subscribed_page_is_not_paywall():
    assert see(page("acs_article")).screen is Screen.OTHER


def test_acs_pdf_cloudflare_is_blocked():
    assert see(probe_as_page(probe("acs_pdf_blocked"))).screen is Screen.BLOCKED


# --- cli까지 ---


class Net:
    def __init__(self):
        self.requests = []

    def handler(self, request):
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host == "api.crossref.org":
            doi = path.removeprefix("/works/")
            text = (CROSSREF / f"{NAMES[doi]}.json").read_text(encoding="utf-8")
            return httpx.Response(200, json=json.loads(text))
        if host == "lib.hanyang.ac.kr":
            if path.endswith("/api/validate"):
                return httpx.Response(200, json=fixture("validate_success"))
            if path.endswith("/api/oa-auth"):
                return httpx.Response(200, json=fixture("oa_auth_success"))
        return httpx.Response(404)

    def return_urls(self):
        return [
            unquote(json.loads(r.content)["returnUrlPath"])
            for r in self.requests
            if r.url.path.endswith("/oa-auth")
        ]


@pytest.fixture
def net(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "config.toml").write_text(
        "request_interval = [0, 0]\nopen_access = false\n", encoding="utf-8"
    )
    TokenStore().save(API, TOKEN)
    return Net()


@pytest.fixture
def use(monkeypatch, net):
    real = cli.build_stages

    def install(*sessions):
        browser = FakeBrowser(*sessions)
        transport = httpx.MockTransport(net.handler)
        monkeypatch.setattr(
            cli, "build_stages", lambda cfg: real(cfg, transport=transport, browser=browser)
        )
        return browser

    return install


def run(argv, capsys):
    code = cli.main(argv)
    return code, json.loads(capsys.readouterr().out)


def test_acs_ok(use, net, capsys):
    browser = use(FakeSession(page("acs_article"), pdf=probe("acs_pdf")))
    code, data = run([ACS, "--json"], capsys)
    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "seoul"
    assert data["pdf_url"] == (
        "https://pubs.acs.org/jacsat/article-pdf/141/43/17023/15186139/ja9b11333.pdf"
    )
    (s,) = browser.used
    assert len(s.opened) == 1  # 세션 시작이 곧바로 ACS 논문에 닿았다
    assert net.return_urls()[0].endswith("url=https://pubs.acs.org/doi/10.1021/jacs.9b11333")


def test_acs_pdf_cloudflare_blocked(use, capsys):
    browser = use(FakeSession(page("acs_article"), pdf=probe("acs_pdf_blocked")))
    code, data = run([ACS, "--json"], capsys)
    assert code == 1
    assert data["code"] == "BLOCKED"
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [("seoul", "BLOCKED")]
    assert "우회하지 않습니다" in data["reason"]
    assert len(browser.used) == 1  # ERICA로 넘어가지 않는다


def test_acs_login_cloudflare_blocked(use, capsys):
    browser = use(FakeSession(page("acs_blocked")))
    code, data = run([ACS, "--json"], capsys)
    assert code == 1 and data["code"] == "BLOCKED"
    assert browser.used[0].probed == []


@pytest.mark.parametrize(
    "doi, screen, target",
    [
        (WILEY, "wiley_blocked", "https://onlinelibrary.wiley.com/doi/10.1002/anie.201915233"),
        (
            TANDF,
            "tandf_blocked",
            "https://www.tandfonline.com/doi/full/10.1080/01621459.2020.1759990",
        ),
    ],
)
def test_ssostart_cloudflare_blocked(use, net, capsys, doi, screen, target):
    browser = use(FakeSession(page(screen)))
    code, data = run([doi, "--json"], capsys)
    assert code == 1
    assert data["code"] == "BLOCKED"
    assert "just a moment..." in data["reason"]
    assert [a["campus"] for a in data["attempts"]] == ["seoul"]
    (s,) = browser.used
    assert len(s.opened) == 1 and s.probed == []
    assert net.return_urls()[0].endswith("url=" + target)
