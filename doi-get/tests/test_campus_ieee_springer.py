"""IEEE·Springer를 cli까지 예시 응답으로 재현한다(가짜 브라우저, 가짜 HTTP)."""

import json
from pathlib import Path

import httpx
import pytest
from browser_fakes import FakeBrowser, FakeSession, page, probe
from library_fakes import fixture

from doi_get import cli
from doi_get.auth.session import TokenStore

API = "https://lib.hanyang.ac.kr/pyxis-api"
CROSSREF = Path(__file__).parent / "fixtures" / "crossref"
IJCV = "10.1007/s11263-015-0816-y"
RJNT = "10.1134/s1061830920080082"
PROC_IEEE = "10.1109/5.726791"
TE = "10.1109/te.2005.856149"
WORKS = {
    IJCV: "springer_s11263",
    RJNT: "springer_s10618",
    PROC_IEEE: "ieee726791",
    TE: "ieee1532370",
}


class Net:
    """Crossref와 도서관 API를 흉내 낸다. oa-auth에 넘긴 돌아올 주소를 남긴다."""

    def __init__(self):
        self.returns = []

    def handler(self, request):
        host, path = request.url.host, request.url.path
        if host == "api.crossref.org":
            name = WORKS[path.removeprefix("/works/")]
            text = (CROSSREF / f"{name}.json").read_text(encoding="utf-8")
            return httpx.Response(200, json=json.loads(text))
        if host == "lib.hanyang.ac.kr":
            if path.endswith("/api/validate"):
                return httpx.Response(200, json=fixture("validate_success"))
            if path.endswith("/api/oa-auth"):
                self.returns.append(json.loads(request.content)["returnUrlPath"])
                return httpx.Response(200, json=fixture("oa_auth_success"))
        return httpx.Response(404)


@pytest.fixture
def net(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "config.toml").write_text(
        "request_interval = [0, 0]\nopen_access = false\n", encoding="utf-8"
    )
    TokenStore().save(API, "tok-saved-abc")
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


def test_springer_ok_seoul(use, net, capsys):
    browser = use(FakeSession(page("springer_article"), pdf=probe("springer_pdf")))
    code, data = run([IJCV, "--json"], capsys)
    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "seoul"
    assert data["pdf_url"] == f"https://link.springer.com/content/pdf/{IJCV}.pdf"
    # Crossref의 link.springer.com/<DOI>를 /article/<DOI>로 바꿔 넘긴다
    assert net.returns == [
        "https://go.openathens.net/redirector/hanyang.ac.kr?url="
        "https%3A%2F%2Flink.springer.com%2Farticle%2F10.1007%2Fs11263-015-0816-y"
    ]
    (s,) = browser.used
    assert len(s.opened) == 1  # 세션 시작이 곧바로 논문에 닿았다


def test_springer_not_subscribed_both(use, capsys):
    def paywall():
        return FakeSession(page("springer_paywall"), pdf=probe("springer_paywall_pdf"))

    browser = use(paywall(), paywall())
    code, data = run([RJNT, "--json"], capsys)
    assert code == 1
    assert data["code"] == "NOT_SUBSCRIBED"
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [
        ("seoul", "NOT_SUBSCRIBED"),
        ("erica", "NOT_SUBSCRIBED"),
    ]
    assert all("구매·구독 권유 화면" in a["reason"] for a in data["attempts"])
    assert len(browser.used) == 2


def test_ieee_blocked_stops(use, net, capsys):
    browser = use(FakeSession(page("ieee_blocked")))
    code, data = run([TE, "--json"], capsys)
    assert code == 1
    assert data["code"] == "BLOCKED"
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [("seoul", "BLOCKED")]
    assert "우회하지 않습니다" in data["reason"]
    assert data["attempts"][0]["url"].startswith("https://ieeexplore.ieee.org/servlet/wayf.jsp")
    (s,) = browser.used
    assert len(s.opened) == 1 and s.probed == []  # ERICA로도, PDF로도 가지 않는다
    assert net.returns[0].endswith("url=https%3A%2F%2Fieeexplore.ieee.org%2Fdocument%2F1532370")


def test_ieee_ok_by_rule(use, net, capsys):
    # 논문 페이지에 citation_pdf_url이 없으면 출판사 규칙(getPDF.jsp)으로 PDF를 확인한다
    browser = use(FakeSession(page("ieee_article"), pdf=probe("ieee_pdf")))
    code, data = run([PROC_IEEE, "--json"], capsys)
    assert code == 0 and data["code"] == "OK"
    (s,) = browser.used
    assert s.probed == ["https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=726791&ref="]
    # Crossref의 http://…/document/726791/을 https 정식 주소로 바꿔 넘긴다
    assert net.returns[0].endswith("url=https%3A%2F%2Fieeexplore.ieee.org%2Fdocument%2F726791")
