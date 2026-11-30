"""차단 대체 경로(실제 브라우저)를 cli까지 예시 응답으로 재현한다(가짜 Aside와 가짜 브라우저)."""

import json
from pathlib import Path

import httpx
import pytest
from aside_fakes import FakeRepl, aside_factory, data, pdf_tab
from browser_fakes import FakeBrowser, FakeSession, page
from library_fakes import fixture

from doi_get import cli
from doi_get.auth.session import TokenStore
from doi_get.fetch.aside import NOTICE
from doi_get.fetch.browser import BrowserError, BrowserUnavailable, PageSnapshot

API = "https://lib.hanyang.ac.kr/pyxis-api"
TOKEN = "tok-saved-abc"
CROSSREF = Path(__file__).parent / "fixtures" / "crossref"
CELL = "10.1016/j.cell.2018.02.010"
NATURE = "10.1038/nature14539"
WILEY = "10.1002/anie.201915233"
NAMES = {CELL: "cell2018", NATURE: "nature14539", WILEY: "anie201915233"}
SD_ARTICLE = "https://www.sciencedirect.com/science/article/pii/S0092867418301545"
MANUAL = (
    "https://go.openathens.net/redirector/hanyang.ac.kr?url=https%3A%2F%2Fwww.sciencedirect.com"
    "%2Fscience%2Farticle%2Fpii%2FS0092867418301545"
)


class Net:
    def __init__(self):
        self.requests = []

    def handler(self, request):
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host == "api.crossref.org":
            name = NAMES[path.removeprefix("/works/")]
            text = (CROSSREF / f"{name}.json").read_text(encoding="utf-8")
            return httpx.Response(200, json=json.loads(text))
        if host == "lib.hanyang.ac.kr":
            if path.endswith("/api/validate"):
                return httpx.Response(200, json=fixture("validate_success"))
            if path.endswith("/api/oa-auth"):
                return httpx.Response(200, json=fixture("oa_auth_success"))
        return httpx.Response(404)

    def oa_auth_count(self):
        return sum(r.url.path.endswith("/oa-auth") for r in self.requests)


def write_config(text=""):
    cfg = Path(TokenStore().directory).parent
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "config.toml").write_text(
        "request_interval = [0, 0]\nopen_access = false\n" + text, encoding="utf-8"
    )


@pytest.fixture
def net():
    write_config()
    TokenStore().save(API, TOKEN)
    return Net()


@pytest.fixture
def use(monkeypatch, net):
    """가짜 창 없는 브라우저와 가짜 실제 브라우저(repls가 None이면 실제 브라우저 없음)를 끼운다."""
    real = cli.build_stages

    def install(sessions=(), repls=None, **kw):
        browser = FakeBrowser(*sessions)
        transport = httpx.MockTransport(net.handler)
        real_browser = None if repls is None else aside_factory(*repls, **kw)
        monkeypatch.setattr(
            cli,
            "build_stages",
            lambda cfg: real(cfg, transport=transport, browser=browser, real_browser=real_browser),
        )
        return browser

    return install


def run(argv, capsys):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def sd_article():
    return data(page("sciencedirect_article"))


def sd_challenge():
    return data(page("sciencedirect_challenge"))


def sd_pdf():
    return pdf_tab("sciencedirect_pdf")


def test_blocking_publisher_opens_real_browser_first(use, net, capsys):
    tab, head = sd_pdf()
    repl = FakeRepl(open=[sd_article(), tab], head=[head])
    browser = use(repls=[repl])
    code, out, err = run([CELL, "--json"], capsys)
    data_ = json.loads(out)
    assert code == 0
    assert data_["code"] == "OK" and data_["campus"] == "seoul"
    # 결과의 PDF 주소는 열 수 있게 서명 값(md5, pid)까지 그대로 준다
    assert data_["pdf_url"] == f"{SD_ARTICLE}/pdfft?md5=EXAMPLEMD5&pid=1-s2.0-EXAMPLE-main.pdf"
    assert data_["manual_url"] is None
    assert browser.used == []  # 막힐 줄 아는 창 없는 브라우저는 열지 않는다
    # 세션 시작 주소 → 논문(같은 출판사라 redirector를 따로 열지 않는다) → PDF 탭 → 그 탭 안에서
    # 전체를 한 번 받아(grab) 조각으로 넘겨받는다
    assert repl.ops() == ["open", "close", "open", "grab", "chunk", "close"]
    saved = Path(data_["file"])
    assert saved.read_bytes() == head["head"].encode("latin-1")
    assert repl.calls[0][1]["url"].startswith("https://login.openathens.net/account/sso")
    assert repl.calls[2][1]["url"].startswith(f"{SD_ARTICLE}/pdfft?md5=EXAMPLEMD5")
    assert repl.closed
    assert NOTICE.split("(")[0] not in err  # 확인 화면이 없었으니 알리지 않는다


def test_challenge_then_person_passes(use, capsys):
    tab, head = sd_pdf()
    light = {**sd_article(), "html": ""}
    repl = FakeRepl(
        open=[sd_challenge(), tab],
        poll=[sd_challenge(), light],  # 사람이 누른 뒤 둘째 읽기에서 논문이 나온다
        read=[sd_article()],
        head=[head],
    )
    use(repls=[repl])
    code, out, err = run([CELL, "--json"], capsys)
    assert code == 0 and json.loads(out)["code"] == "OK"  # --json 출력은 깨끗하다
    assert "Aside에서 '잠시만 기다리십시오…' 탭을 열어 사람 확인을 눌러 주세요(10초" in err
    assert err.count("\a") == 1  # 벨 한 번
    ops = repl.ops()
    assert ops[:5] == ["open", "poll", "poll", "read", "close"]
    assert "click" not in " ".join(ops)  # 누르지 않는다


def test_challenge_never_passes_is_blocked_with_manual_url(use, capsys):
    # 확인 화면 주소의 긴 쿼리(일회용 토큰, 원래 주소)는 결과에 싣지 않는다
    crasolve = {**sd_challenge(), "url": f"{SD_ARTICLE}/pdfft?crasolve=1&token=EXAMPLE&original=x"}
    repl = FakeRepl(
        open=[sd_challenge()],
        poll=[sd_challenge()] * 20,
        read=[crasolve],
    )
    use(repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1
    assert d["code"] == "BLOCKED"
    assert d["reason"].startswith("실제 브라우저에서도 봇 차단·캡차 화면")
    assert d["manual_url"] == MANUAL
    assert [a["code"] for a in d["attempts"]] == ["BLOCKED"]
    assert d["attempts"][0]["url"] == f"{SD_ARTICLE}/pdfft"
    assert repl.ops()[-2:] == ["read", "close"]


def test_challenge_never_passes_text(use, capsys):
    repl = FakeRepl(open=[sd_challenge()], poll=[sd_challenge()] * 20, read=[sd_challenge()])
    use(repls=[repl])
    code, out, _ = run([CELL], capsys)
    assert code == 1 and out.startswith("[BLOCKED]")
    assert f"직접 열 주소: {MANUAL}" in out


def test_no_real_browser_headless_blocked_with_manual_url(use, capsys):
    # conftest가 aside 명령을 없는 것으로 둔다: 창 없는 브라우저로 가서 막힌다
    browser = use(sessions=[FakeSession(page("sciencedirect_blocked"))])
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1
    assert d["code"] == "BLOCKED" and d["manual_url"] == MANUAL
    assert "우회하지 않습니다" in d["reason"]
    assert len(browser.used) == 1


def test_fallback_browser_none(use, capsys):
    write_config('fallback_browser = "none"\n')
    repl = FakeRepl()
    browser = use(sessions=[FakeSession(page("sciencedirect_blocked"))], repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1 and d["code"] == "BLOCKED" and d["manual_url"] == MANUAL
    assert len(browser.used) == 1 and repl.calls == []


def test_headless_blocked_then_real_browser_ok(use, net, capsys):
    # 막는다고 알려지지 않은 출판사(Nature)가 창 없는 브라우저에서 막히면 실제 브라우저로 한 번 더
    challenge = PageSnapshot(
        url="https://www.nature.com/articles/nature14539",
        status=403,
        title="Just a moment...",
        text="Verify you are human",
    )
    tab, head = pdf_tab("nature_pdf")
    repl = FakeRepl(open=[data(page("nature_article")), tab], head=[head])
    browser = use(sessions=[FakeSession(challenge)], repls=[repl])
    code, out, _ = run([NATURE, "--json"], capsys)
    d = json.loads(out)
    assert code == 0 and d["code"] == "OK" and d["campus"] == "seoul"
    assert d["pdf_url"] == "https://www.nature.com/articles/nature14539.pdf"
    assert len(browser.used) == 1
    assert net.oa_auth_count() == 2  # 세션 시작 주소는 일회용이라 새로 받는다


def test_real_browser_unavailable_falls_back_to_headless(use, capsys):
    browser = use(
        sessions=[FakeSession(page("sciencedirect_blocked"))],
        repls=[BrowserUnavailable("aside가 뜨지 않음")],
    )
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1 and d["code"] == "BLOCKED" and d["manual_url"] == MANUAL
    assert len(browser.used) == 1


def test_real_browser_error_midway_does_not_knock_headless(use, capsys):
    repl = FakeRepl(open=[sd_article(), BrowserError("탭이 닫혔습니다")])
    browser = use(repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1 and d["code"] == "ERROR"
    assert "실제 브라우저에서 오류" in d["reason"]
    assert browser.used == []  # 창 없는 브라우저로 다시 두드리지 않는다
    assert repl.ops()[-1] == "close"  # 연 탭은 닫는다


def test_pdf_opened_as_download_is_not_ok(use, capsys):
    repl = FakeRepl(open=[sd_article(), {"gone": True}])
    use(repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1 and d["code"] == "NOT_FOUND"
    assert "파일 내려받기" in d["reason"]


def test_pdf_head_unreadable_is_not_ok(use, capsys):
    tab, _ = sd_pdf()
    repl = FakeRepl(open=[sd_article(), tab], head=[{"fetch_error": "TypeError: Failed to fetch"}])
    use(repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    d = json.loads(out)
    assert code == 1 and d["code"] == "NOT_FOUND"
    assert "PDF인지 확인하지 못했습니다" in d["reason"]


def test_wiley_reader_url_is_fixed_to_pdfdirect(use, capsys):
    tab, head = pdf_tab("wiley_pdf")
    repl = FakeRepl(open=[data(page("wiley_article")), tab], head=[head])
    use(repls=[repl])
    code, out, _ = run([WILEY, "--json"], capsys)
    d = json.loads(out)
    assert code == 0 and d["code"] == "OK"
    assert d["pdf_url"] == "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/anie.201915233"


def test_no_one_time_values_in_output(use, capsys):
    repl = FakeRepl(open=[sd_challenge()], poll=[sd_challenge()] * 20, read=[sd_challenge()])
    use(repls=[repl])
    _, out, err = run([CELL, "--json", "--verbose"], capsys)
    secret = fixture("oa_auth_success")["data"]["data"]["sessionInitiatorUrl"]
    for text in (out, err):
        assert TOKEN not in text and secret not in text and "EXAMPLE-ONE-TIME-TOKEN" not in text


def test_ok_pdf_url_is_openable_but_hides_login_values(use, capsys):
    tab, head = sd_pdf()
    article = sd_article()
    signed = "pdfft?md5=EXAMPLEMD5&amp;pid=1-s2.0-EXAMPLE-main.pdf"
    article["html"] = article["html"].replace(signed, signed + "&amp;token=SECRET-TOKEN")
    repl = FakeRepl(open=[article, tab], head=[head])
    use(repls=[repl])
    code, out, err = run([CELL, "--json", "--verbose"], capsys)
    got = json.loads(out)["pdf_url"]
    assert code == 0
    assert got == f"{SD_ARTICLE}/pdfft?md5=EXAMPLEMD5&pid=1-s2.0-EXAMPLE-main.pdf&token=***"
    assert "SECRET-TOKEN" not in out and "SECRET-TOKEN" not in err
    assert "EXAMPLEMD5" not in err  # 로그에서는 서명 값도 가린다
