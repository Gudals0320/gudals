import json

import pytest
from library_fakes import FakeServer, fixture

from doi_get.auth.library import LibraryClient
from doi_get.auth.openathens import OpenAthensError, session_initiator_url
from doi_get.institution import load_institution
from doi_get.redact import redact

PAPER = "https://www.nature.com/articles/s41586-000-0000-0"


def make(campus, routes):
    server = FakeServer(routes)
    return server, LibraryClient(load_institution(campus), client=server.client())


@pytest.mark.parametrize(
    "campus, path, branch, kind",
    [
        ("seoul", "/pyxis-api/1/api/oa-auth", 3, "PAIKNAM_PROXY"),
        ("erica", "/pyxis-api/2/api/oa-auth", 9, "ERICA_PROXY"),
    ],
)
def test_success(campus, path, branch, kind):
    server, lib = make(campus, {path: [fixture("oa_auth_success")]})
    url = session_initiator_url(lib, "tok-1", PAPER)
    assert url == fixture("oa_auth_success")["data"]["data"]["sessionInitiatorUrl"]
    req = server.requests[0]
    assert req.url.path == path and req.headers["pyxis-auth-token"] == "tok-1"
    assert json.loads(req.content) == {
        "returnUrlType": kind,
        "branchId": branch,
        "returnUrlPath": lib.institution.redirect_url(PAPER),
    }
    assert redact(url) == "***"  # 한 번 쓰는 주소는 로그에 남기지 않는다


@pytest.mark.parametrize(
    "body, expect",
    [
        (fixture("validate_need_login"), "code=error.authentication.needLogin"),
        (
            {"success": True, "code": "success.retrieved", "data": {"statusCode": "500"}},
            "statusCode=500",
        ),
        (
            {
                "success": True,
                "code": "success.retrieved",
                "data": {"statusCode": "200", "data": {}},
            },
            "OpenAthens 세션을 열지 못했습니다",
        ),
    ],
)
def test_failure(body, expect):
    _, lib = make("seoul", {"/pyxis-api/1/api/oa-auth": [body]})
    with pytest.raises(OpenAthensError, match=expect) as e:
        session_initiator_url(lib, "tok-1", PAPER)
    assert e.value.code == body["code"]
