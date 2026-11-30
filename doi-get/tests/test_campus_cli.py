"""캠퍼스 접근을 cli까지 예시 응답으로 재현한다(가짜 브라우저, 가짜 HTTP)."""

import json
from pathlib import Path

import httpx
import pytest
from browser_fakes import FakeBrowser, FakeSession, page, probe
from library_fakes import fixture

from doi_get import cli
from doi_get.auth.session import TokenStore

API = "https://lib.hanyang.ac.kr/pyxis-api"
TOKEN = "tok-saved-abc"
CROSSREF = Path(__file__).parent / "fixtures" / "crossref"
NATURE = "10.1038/nature14539"
CELL = "10.1016/j.cell.2018.02.010"


class Net:
    """Crossref와 도서관 API를 흉내 낸다. 받은 요청을 남긴다."""

    def __init__(self):
        self.requests = []

    def handler(self, request):
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host == "api.crossref.org":
            name = {f"/works/{NATURE}": "nature14539", f"/works/{CELL}": "cell2018"}[path]
            text = (CROSSREF / f"{name}.json").read_text(encoding="utf-8")
            return httpx.Response(200, json=json.loads(text))
        if host == "lib.hanyang.ac.kr":
            if path.endswith("/api/validate"):
                return httpx.Response(200, json=fixture("validate_success"))
            if path.endswith("/api/oa-auth"):
                return httpx.Response(200, json=fixture("oa_auth_success"))
        return httpx.Response(404)

    def oa_auth_paths(self):
        return [r.url.path for r in self.requests if r.url.path.endswith("/oa-auth")]


@pytest.fixture
def net(monkeypatch, tmp_path):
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
    out = capsys.readouterr()
    return code, out.out, out.err


def ok_session():
    return FakeSession(page("nature_article"), pdf=probe("nature_pdf"))


def paywall_session():
    return FakeSession(page("nature_paywall"), pdf=probe("nature_paywall_pdf"))


def test_ok_seoul(use, net, capsys):
    browser = use(ok_session())
    code, out, _ = run([NATURE, "--json"], capsys)
    data = json.loads(out)
    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "seoul"
    assert data["pdf_url"] == "https://www.nature.com/articles/nature14539.pdf"
    assert [a["campus"] for a in data["attempts"]] == ["seoul"]
    # 세션 시작이 곧바로 논문에 닿았으니 redirector를 따로 열지 않는다
    (s,) = browser.used
    assert len(s.opened) == 1 and s.probed == ["https://www.nature.com/articles/nature14539.pdf"]
    assert net.oa_auth_paths() == ["/pyxis-api/1/api/oa-auth"]


def test_ok_seoul_text(use, capsys):
    use(ok_session())
    code, out, _ = run([NATURE], capsys)
    assert code == 0
    assert out.startswith("[OK] 서울 경로로 PDF에 접근했습니다.")
    assert "PDF: https://www.nature.com/articles/nature14539.pdf" in out


def test_start_404_then_redirector(use, capsys):
    # 세션 시작 주소가 OpenAthens 404에 닿아도 세션은 생긴 것: redirector를 따로 연다
    browser = use(FakeSession(page("openathens_404"), page("nature_article"), probe("nature_pdf")))
    code, out, _ = run([NATURE, "--json"], capsys)
    assert code == 0 and json.loads(out)["code"] == "OK"
    (s,) = browser.used
    assert s.opened[1].startswith(
        "https://go.openathens.net/redirector/hanyang.ac.kr?url=https%3A%2F%2Fwww.nature.com"
    )


def test_seoul_not_subscribed_then_erica_ok(use, net, capsys):
    browser = use(paywall_session(), ok_session())
    code, out, _ = run([NATURE, "--json"], capsys)
    data = json.loads(out)
    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "erica"
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [
        ("seoul", "NOT_SUBSCRIBED"),
        ("erica", "OK"),
    ]
    assert "구매·구독 권유 화면" in data["attempts"][0]["reason"]
    assert len(browser.used) == 2  # 캠퍼스마다 새 컨텍스트
    assert net.oa_auth_paths() == ["/pyxis-api/1/api/oa-auth", "/pyxis-api/2/api/oa-auth"]


def test_both_not_subscribed(use, capsys):
    use(paywall_session(), paywall_session())
    code, out, _ = run([NATURE], capsys)
    assert code == 1
    assert out.startswith("[NOT_SUBSCRIBED]")
    assert "출판사: Springer Science and Business Media LLC" in out and "저널: Nature" in out
    assert "서울: NOT_SUBSCRIBED" in out and "ERICA: NOT_SUBSCRIBED" in out
    assert "대안:" in out and "원문복사서비스" in out and "저자에게 사본 요청" in out


def test_blocked_stops(use, capsys):
    browser = use(FakeSession(page("sciencedirect_blocked")))
    code, out, _ = run([CELL, "--json"], capsys)
    data = json.loads(out)
    assert code == 1
    assert data["code"] == "BLOCKED"
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [("seoul", "BLOCKED")]
    assert "우회하지 않습니다" in data["reason"]
    assert len(browser.used) == 1  # ERICA로 넘어가지 않는다
    (s,) = browser.used
    assert s.probed == []


def test_blocked_text(use, capsys):
    use(FakeSession(page("sciencedirect_blocked")))
    code, out, _ = run([CELL], capsys)
    assert code == 1 and out.startswith("[BLOCKED]")
    # 실제 브라우저가 없으면 직접 열 학외접속 주소를 안내한다
    assert (
        "직접 열 주소: https://go.openathens.net/redirector/hanyang.ac.kr?url=https%3A%2F%2F"
        "www.sciencedirect.com%2Fscience%2Farticle%2Fpii%2FS0092867418301545"
    ) in out
    assert "OpenAthens 화면에서 도서관 계정으로 로그인" in out


def test_elsevier_address_rewritten(use, capsys):
    # Crossref의 linkinghub 주소를 ScienceDirect 주소로 바꿔 넘긴다
    browser = use(FakeSession(page("openathens_404"), page("sciencedirect_blocked")))
    run([CELL, "--json"], capsys)
    (s,) = browser.used
    assert s.opened[1].endswith(
        "url=https%3A%2F%2Fwww.sciencedirect.com%2Fscience%2Farticle%2Fpii%2FS0092867418301545"
    )


def test_not_found_openathens_404(use, capsys):
    browser = use(FakeSession(page("openathens_404"), page("openathens_404")))
    code, out, _ = run([NATURE, "--json"], capsys)
    data = json.loads(out)
    assert code == 1
    assert data["code"] == "NOT_FOUND"
    assert "OpenAthens: 404" in data["reason"]
    assert len(browser.used) == 1  # NOT_FOUND는 ERICA로 넘어가지 않는다


def test_login_screen_retries_once_then_auth_failed(use, net, capsys):
    login = page("openathens_login")
    browser = use(FakeSession(page("openathens_404"), [login, login]))
    code, out, _ = run([NATURE, "--json"], capsys)
    data = json.loads(out)
    assert code == 1
    assert data["code"] == "AUTH_FAILED"
    assert "다시 열었지만" in data["reason"]
    (s,) = browser.used
    assert len(s.opened) == 4  # (세션 시작, redirector) 두 번
    assert len(net.oa_auth_paths()) == 2
    assert "t=***" in data["attempts"][0]["url"]


def test_login_screen_then_ok(use, capsys):
    article = page("nature_article")
    browser = use(
        FakeSession(
            page("openathens_404"), [page("openathens_login"), article], probe("nature_pdf")
        )
    )
    code, out, _ = run([NATURE, "--json"], capsys)
    assert code == 0 and json.loads(out)["code"] == "OK"
    assert len(browser.used[0].opened) == 4


def test_no_token_values_in_output(use, capsys):
    use(FakeSession(page("openathens_404"), [page("openathens_login")] * 2))
    _, out, err = run([NATURE, "--json", "--verbose"], capsys)
    secret = fixture("oa_auth_success")["data"]["data"]["sessionInitiatorUrl"]
    for text in (out, err):
        assert TOKEN not in text and secret not in text and "EXAMPLE-ONE-TIME-TOKEN" not in text
