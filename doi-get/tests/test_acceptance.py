"""v0 수용 기준(BRIEF "v0 수용 기준" 표) 여섯 가지를 표의 순서대로 cli까지 재현한다.

모두 저장한 예시 응답(tests/fixtures/)과 가짜 부품(가짜 HTTP, 가짜 브라우저, 가짜 보안 저장소)으로
돌린다. 실제 네트워크는 쓰지 않는다. 같은 상황의 세부 시험은 test_campus_cli.py, test_cli_auth.py에
흩어져 있고, 이 파일은 기준마다 하나씩 모은 묶음이다.
"""

import json
from pathlib import Path

import httpx
import pytest
from browser_fakes import FakeBrowser, FakeSession, page, probe
from library_fakes import FakeKeyring, fixture

from doi_get import cli
from doi_get.auth import credentials as cr
from doi_get.auth.session import TokenStore

FIXTURES = Path(__file__).parent / "fixtures"
API = "https://lib.hanyang.ac.kr/pyxis-api"
TOKEN_HEADER = "pyxis-auth-token"
SAVED_TOKEN = "tok-saved-abc"
FRESH_TOKEN = fixture("login_success")["data"]["accessToken"]
PASSWORD = "pw-secret-123"

NATURE = "10.1038/nature14539"  # Nature: 서울·ERICA 모두 끝까지 되는 출판사
NATURE_PDF = "https://www.nature.com/articles/nature14539.pdf"
OA_PDF = "https://example.org/articles/oa-best.pdf"  # unpaywall/oa_best_pdf.json의 공개 PDF
FAKE_PDF = b"%PDF-1.4\n% fake\n"  # 공개 PDF로 주는 몇 바이트짜리 가짜

LOGIN = "/pyxis-api/api/login"
VALIDATE = "/pyxis-api/api/validate"
OA_AUTH_SEOUL = "/pyxis-api/1/api/oa-auth"
OA_AUTH_ERICA = "/pyxis-api/2/api/oa-auth"


def _json(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class Net:
    """Crossref·Unpaywall·도서관 API를 예시 응답으로 흉내 낸다. 받은 요청을 남긴다."""

    def __init__(self):
        self.requests = []
        self.validate = [fixture("validate_success")]
        self.login = [fixture("login_success")]
        self.unpaywall = None  # None이면 404

    def handler(self, request):
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        if host == "api.crossref.org" and path == f"/works/{NATURE}":
            return httpx.Response(200, json=_json("crossref/nature14539.json"))
        if str(request.url) == OA_PDF:
            return httpx.Response(
                200, content=FAKE_PDF, headers={"content-type": "application/pdf"}
            )
        if host == "api.unpaywall.org":
            if self.unpaywall is None:
                return httpx.Response(404, json=_json("unpaywall/not_found.json"))
            return httpx.Response(200, json=_json(f"unpaywall/{self.unpaywall}.json"))
        if host == "lib.hanyang.ac.kr":
            if path == VALIDATE:
                return httpx.Response(200, json=self._next(self.validate))
            if path == LOGIN:
                return httpx.Response(200, json=self._next(self.login))
            if path in (OA_AUTH_SEOUL, OA_AUTH_ERICA):
                return httpx.Response(200, json=fixture("oa_auth_success"))
        return httpx.Response(404)

    @staticmethod
    def _next(queue):
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def library_paths(self):
        return [r.url.path for r in self.requests if r.url.host == "lib.hanyang.ac.kr"]

    def hosts(self):
        return {r.url.host for r in self.requests}


@pytest.fixture
def ring(monkeypatch):
    """자격증명은 가짜 OS 보안 저장소에 있다(환경변수는 비운다)."""
    ring = FakeKeyring()
    monkeypatch.setattr(cr, "get_backend", lambda: ring)
    monkeypatch.delenv(cr.ENV_ID, raising=False)
    monkeypatch.delenv(cr.ENV_PASSWORD, raising=False)
    cr.store_credentials("kim", PASSWORD, ring)
    return ring


def write_config(text=""):
    cfg = Path(TokenStore().directory).parent  # DOIGET_CONFIG_DIR(conftest가 임시 폴더로 둔다)
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "config.toml").write_text("request_interval = [0, 0]\n" + text, encoding="utf-8")


@pytest.fixture
def net(ring):
    write_config("open_access = false\n")
    return Net()


@pytest.fixture
def use(monkeypatch, net):
    """cli.build_stages에 가짜 HTTP와 가짜 브라우저(캠퍼스마다 각본 하나)를 끼운다."""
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


def subscribed():
    """구독하는 캠퍼스: 논문 페이지에 citation_pdf_url, 그 주소가 PDF를 준다."""
    return FakeSession(page("nature_article"), pdf=probe("nature_pdf"))


def not_subscribed():
    """구독하지 않는 캠퍼스: 구매 권유 화면, PDF 주소도 PDF를 주지 않는다."""
    return FakeSession(page("nature_paywall"), pdf=probe("nature_paywall_pdf"))


def no_secrets(*texts):
    return all(PASSWORD not in t and FRESH_TOKEN not in t and SAVED_TOKEN not in t for t in texts)


def test_criterion_1_seoul_subscribed_is_ok_seoul(use, net, capsys):
    """기준 1. 서울 구독 저널의 DOI → OK (서울)."""
    TokenStore().save(API, SAVED_TOKEN)
    browser = use(subscribed())

    code, out, err = run([NATURE, "--json"], capsys)
    data = json.loads(out)

    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "seoul"
    assert data["pdf_url"] == NATURE_PDF
    assert Path(data["file"]).read_bytes().startswith(b"%PDF")  # 가짜 다운로드 폴더에 저장
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [("seoul", "OK")]
    assert len(browser.used) == 1  # ERICA는 시도하지 않는다
    assert net.library_paths() == [VALIDATE, OA_AUTH_SEOUL]  # 저장한 세션을 쓰고 로그인하지 않는다
    assert no_secrets(out, err)


def test_criterion_2_erica_only_is_ok_erica(use, net, capsys):
    """기준 2. 서울은 안 되고 ERICA에서만 되는 DOI → OK (ERICA)."""
    TokenStore().save(API, SAVED_TOKEN)
    browser = use(not_subscribed(), subscribed())

    code, out, err = run([NATURE, "--json"], capsys)
    data = json.loads(out)

    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "erica"
    assert data["pdf_url"] == NATURE_PDF
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [
        ("seoul", "NOT_SUBSCRIBED"),
        ("erica", "OK"),
    ]
    assert len(browser.used) == 2  # 캠퍼스마다 새 브라우저 컨텍스트
    assert [p for p in net.library_paths() if p.endswith("/oa-auth")] == [
        OA_AUTH_SEOUL,
        OA_AUTH_ERICA,
    ]

    # 사람이 읽는 출력도 ERICA를 통했다고 알린다
    use(not_subscribed(), subscribed())
    code, out, _ = run([NATURE], capsys)
    assert code == 0 and out.startswith("[OK] ERICA 경로로 PDF에 접근했습니다.")


def test_criterion_3_neither_subscribed_is_not_subscribed_with_alternatives(use, capsys):
    """기준 3. 둘 다 구독하지 않는 저널 → NOT_SUBSCRIBED와 대안 안내."""
    TokenStore().save(API, SAVED_TOKEN)
    use(not_subscribed(), not_subscribed())

    code, out, _ = run([NATURE, "--json"], capsys)
    data = json.loads(out)

    assert code == 1
    assert data["code"] == "NOT_SUBSCRIBED" and data["pdf_url"] is None
    assert data["publisher"] == "Springer Science and Business Media LLC"
    assert data["journal"] == "Nature"
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [
        ("seoul", "NOT_SUBSCRIBED"),
        ("erica", "NOT_SUBSCRIBED"),
    ]
    alternatives = " ".join(data["alternatives"])
    assert "원문복사서비스" in alternatives and "저자에게 사본 요청" in alternatives

    # 사람이 읽는 출력: 출판사·저널, 시도한 경로, 대안
    use(not_subscribed(), not_subscribed())
    code, out, _ = run([NATURE], capsys)
    assert code == 1 and out.startswith("[NOT_SUBSCRIBED]")
    assert "출판사: Springer Science and Business Media LLC" in out and "저널: Nature" in out
    assert "서울: NOT_SUBSCRIBED" in out and "ERICA: NOT_SUBSCRIBED" in out
    assert "대안:" in out


def test_criterion_4_open_access_is_open_access(use, net, capsys):
    """기준 4. 오픈 액세스 논문 → OPEN_ACCESS (로그인·캠퍼스 시도 없이)."""
    write_config('unpaywall_email = "me@example.org"\n')
    net.unpaywall = "oa_best_pdf"
    browser = use()  # 브라우저를 열면 각본이 없어 실패한다

    code, out, err = run([NATURE, "--json"], capsys)
    data = json.loads(out)

    assert code == 0
    assert data["code"] == "OPEN_ACCESS" and data["pdf_url"] == OA_PDF
    assert data["campus"] is None and data["attempts"] == []
    assert Path(data["file"]).read_bytes() == FAKE_PDF
    assert browser.used == [] and net.library_paths() == []
    assert "me@example.org" not in err  # 이메일은 로그에 남기지 않는다


def test_criterion_5_wrong_password_is_auth_failed(use, net, capsys):
    """기준 5. 틀린 비밀번호 → AUTH_FAILED (다시 시도하지 않고 ERICA로도 넘어가지 않는다)."""
    net.login = [fixture("login_invalid_credential")]
    browser = use()

    code, out, err = run([NATURE, "--json"], capsys)
    data = json.loads(out)

    assert code == 1
    assert data["code"] == "AUTH_FAILED"
    assert "아이디 또는 비밀번호가 틀렸습니다" in data["reason"]
    assert "doi-get vault set" in data["reason"]
    assert [(a["campus"], a["code"]) for a in data["attempts"]] == [("seoul", "AUTH_FAILED")]
    assert net.library_paths().count(LOGIN) == 1  # 계정이 잠기지 않게 한 번만
    assert browser.used == []
    assert TokenStore().load(API) is None
    assert no_secrets(out, err)

    # 사람이 읽는 출력은 vault set을 안내한다
    use()
    code, out, _ = run([NATURE], capsys)
    assert code == 1 and out.startswith("[AUTH_FAILED]")
    assert "'doi-get vault set'" in out


def test_criterion_6_expired_session_logs_in_again_and_continues(use, net, capsys):
    """기준 6. 세션이 만료된 상태에서 실행 → 자동으로 다시 로그인한 뒤 진행(OK)."""
    TokenStore().save(API, "tok-expired")
    net.validate = [fixture("validate_need_login")]
    use(subscribed())

    code, out, err = run([NATURE, "--json"], capsys)
    data = json.loads(out)

    assert code == 0
    assert data["code"] == "OK" and data["campus"] == "seoul"
    assert net.library_paths() == [VALIDATE, LOGIN, OA_AUTH_SEOUL]
    oa_auth = next(r for r in net.requests if r.url.path == OA_AUTH_SEOUL)
    assert oa_auth.headers[TOKEN_HEADER] == FRESH_TOKEN  # 새 토큰으로 진행한다
    assert TokenStore().load(API) == FRESH_TOKEN  # 다음 실행을 위해 저장한다
    assert no_secrets(out, err)
