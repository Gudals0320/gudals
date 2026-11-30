import json
import sys

import pytest
from library_fakes import LOGIN, VALIDATE, FakeServer, fixture

from doi_get.auth.credentials import Credentials, Source
from doi_get.auth.library import LibraryClient
from doi_get.auth.session import (
    TOKEN_FILE,
    Saved,
    TokenStore,
    check_saved,
    get_live_token,
)
from doi_get.config import session_dir
from doi_get.institution import load_institution
from doi_get.pipeline import StageVerdict
from doi_get.verdict import Code

API = "https://lib.hanyang.ac.kr/pyxis-api"
NEW_TOKEN = fixture("login_success")["data"]["accessToken"]


def creds():
    return Credentials("kim", "pw-123", Source.ENV)


def make(routes):
    server = FakeServer(routes)
    return server, LibraryClient(load_institution("seoul"), client=server.client())


def test_default_dir_is_session_dir():
    assert TokenStore().path == session_dir() / TOKEN_FILE


def test_roundtrip(tmp_path):
    store = TokenStore(tmp_path / "s")
    assert store.load(API) is None
    store.save(API, "tok-1")
    assert store.load(API) == "tok-1"
    assert store.load("https://other/api") is None
    assert store.clear() is True and store.load(API) is None
    assert store.clear() is False


def test_broken_file_is_ignored(tmp_path):
    store = TokenStore(tmp_path)
    store.path.write_text("{깨짐", encoding="utf-8")
    assert store.load(API) is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows는 사용자 폴더 권한을 따른다")
def test_owner_only(tmp_path):
    store = TokenStore(tmp_path / "s")
    store.save(API, "tok-1")
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert store.directory.stat().st_mode & 0o777 == 0o700


def test_alive_saved_token_skips_login(tmp_path):
    store = TokenStore(tmp_path)
    store.save(API, "tok-old")
    server, lib = make({VALIDATE: [fixture("validate_success")]})
    live = get_live_token(lib, store, credentials=lambda: pytest.fail("자격증명을 읽으면 안 됨"))
    assert (live.token, live.saved, live.fresh) == ("tok-old", Saved.ALIVE, False)
    assert server.paths() == [VALIDATE]


def test_expired_session_logs_in_again(tmp_path):
    # 수용 기준: 세션이 만료된 상태에서 실행 → 자동으로 다시 로그인한 뒤 진행
    store = TokenStore(tmp_path)
    store.save(API, "tok-old")
    server, lib = make(
        {VALIDATE: [fixture("validate_need_login")], LOGIN: [fixture("login_success")]}
    )
    live = get_live_token(lib, store, credentials=creds)
    assert (live.token, live.saved, live.fresh) == (NEW_TOKEN, Saved.EXPIRED, True)
    assert server.paths() == [VALIDATE, LOGIN]
    assert store.load(API) == NEW_TOKEN
    assert json.loads(store.path.read_text(encoding="utf-8"))["api_base"] == API


def test_no_saved_token_logs_in(tmp_path):
    store = TokenStore(tmp_path)
    server, lib = make({LOGIN: [fixture("login_success")]})
    live = get_live_token(lib, store, credentials=creds)
    assert (live.saved, live.fresh) == (Saved.NONE, True)
    assert server.paths() == [LOGIN]


def test_no_credentials(tmp_path):
    server, lib = make({})
    with pytest.raises(StageVerdict) as e:
        get_live_token(lib, TokenStore(tmp_path), credentials=lambda: None)
    assert e.value.code is Code.AUTH_FAILED and "doi-get vault set" in e.value.reason
    assert server.requests == []


def test_wrong_password_keeps_nothing(tmp_path):
    store = TokenStore(tmp_path)
    server, lib = make({LOGIN: [fixture("login_invalid_credential")]})
    with pytest.raises(StageVerdict) as e:
        get_live_token(lib, store, credentials=creds)
    assert e.value.code is Code.AUTH_FAILED
    assert server.paths() == [LOGIN] and store.load(API) is None


def test_check_saved(tmp_path):
    store = TokenStore(tmp_path)
    _, lib = make({VALIDATE: [fixture("validate_need_login")]})
    assert check_saved(lib, store) == (Saved.NONE, None)
    store.save(API, "tok")
    assert check_saved(lib, store) == (Saved.EXPIRED, None)
