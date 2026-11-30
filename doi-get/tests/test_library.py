import httpx
import pytest
from library_fakes import LOGIN, VALIDATE, FakeServer, fixture

from doi_get.auth.library import LibraryClient, LibraryError
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.institution import load_institution
from doi_get.pipeline import StageVerdict
from doi_get.redact import redact
from doi_get.verdict import Code

PASSWORD = "pw-secret-123"


def make(routes, limiter=None):
    server = FakeServer(routes)
    lib = LibraryClient(load_institution("seoul"), client=server.client(), limiter=limiter)
    return server, lib


def test_login_success():
    server, lib = make({LOGIN: [fixture("login_success")]})
    token = lib.login("kim", PASSWORD)
    assert token == fixture("login_success")["data"]["accessToken"]
    req = server.requests[0]
    assert req.method == "POST" and str(req.url) == "https://lib.hanyang.ac.kr/pyxis-api/api/login"
    import json

    assert json.loads(req.content) == {
        "loginId": "kim",
        "password": PASSWORD,
        "isFamilyLogin": False,
        "isMobile": False,
    }
    assert "pyxis-auth-token" not in req.headers
    # 토큰·비밀번호는 마스킹에 등록된다
    assert redact(f"{token} {PASSWORD}") == "*** ***"


def test_wrong_password_is_auth_failed_once():
    server, lib = make({LOGIN: [fixture("login_invalid_credential")]})
    with pytest.raises(StageVerdict) as e:
        lib.login("kim", PASSWORD)
    assert e.value.code is Code.AUTH_FAILED
    reason = e.value.reason
    assert "아이디 또는 비밀번호가 틀렸습니다" in reason
    assert "Failed [1] times" in reason and "\n" not in reason
    assert "doi-get vault set" in reason
    assert PASSWORD not in reason
    assert len(server.requests) == 1  # 다시 시도하지 않는다


def test_other_rejection():
    body = {"success": False, "code": "warning.authentication.locked", "message": "잠김"}
    _, lib = make({LOGIN: [body]})
    with pytest.raises(StageVerdict) as e:
        lib.login("kim", PASSWORD)
    assert e.value.code is Code.AUTH_FAILED and "잠김" in e.value.reason
    assert "doi-get vault set" in e.value.reason


def test_second_factor():
    body = {"success": False, "code": "warning.authentication.needOtp", "message": "OTP"}
    _, lib = make({LOGIN: [body]})
    with pytest.raises(StageVerdict) as e:
        lib.login("kim", PASSWORD)
    assert e.value.code is Code.AUTH_FAILED and "2단계 인증" in e.value.reason


def test_success_without_token():
    _, lib = make({LOGIN: [{"success": True, "code": "success.loggedIn", "data": {}}]})
    with pytest.raises(StageVerdict) as e:
        lib.login("kim", PASSWORD)
    assert e.value.code is Code.AUTH_FAILED and "토큰이 없습니다" in e.value.reason


def test_validate():
    server, lib = make({VALIDATE: [fixture("validate_success"), fixture("validate_need_login")]})
    assert lib.validate("tok-alive") is True
    assert lib.validate("tok-dead") is False
    assert [r.headers["pyxis-auth-token"] for r in server.requests] == ["tok-alive", "tok-dead"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, text="busy"),
        httpx.Response(200, text="<html>점검 중</html>"),
        httpx.Response(200, json=["x"]),
        httpx.ConnectError("연결 실패"),
        httpx.ReadTimeout("시간 초과"),
    ],
)
def test_errors(response):
    _, lib = make({LOGIN: [response], VALIDATE: [response]})
    with pytest.raises(LibraryError) as e:
        lib.login("kim", PASSWORD)
    assert PASSWORD not in str(e.value) and "도서관 API(/api/login)" in str(e.value)
    with pytest.raises(LibraryError):
        lib.validate("tok")


def test_limiter_is_used():
    waits = []

    class Spy(RateLimiter):
        def wait(self, target):
            waits.append(target)
            return 0.0

    _, lib = make({VALIDATE: [fixture("validate_success")]}, limiter=Spy((0, 0)))
    lib.validate("tok")
    assert waits == ["https://lib.hanyang.ac.kr/pyxis-api/api/validate"]


@pytest.mark.network
def test_real_validate_rejects_fake_token():
    lib = LibraryClient(load_institution("seoul"))
    assert lib.validate("0" * 32) is False
