import importlib.util
from pathlib import Path

import httpx
import pytest
from library_fakes import LOGIN, VALIDATE, FakeKeyring, FakeServer, fixture

from doi_get import cli
from doi_get.auth import credentials as cr
from doi_get.auth.session import TokenStore

API = "https://lib.hanyang.ac.kr/pyxis-api"
PASSWORD = "pw-secret-123"
ROOT = Path(__file__).parents[1]


@pytest.fixture
def ring(monkeypatch):
    ring = FakeKeyring()
    monkeypatch.setattr(cr, "get_backend", lambda: ring)
    monkeypatch.delenv(cr.ENV_ID, raising=False)
    monkeypatch.delenv(cr.ENV_PASSWORD, raising=False)
    return ring


@pytest.fixture
def env_creds(monkeypatch, ring):
    monkeypatch.setenv(cr.ENV_ID, "kim")
    monkeypatch.setenv(cr.ENV_PASSWORD, PASSWORD)


@pytest.fixture
def server(monkeypatch, tmp_path):
    # 시험에서는 요청 간격을 두지 않는다
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "config.toml").write_text("request_interval = [0, 0]\n", encoding="utf-8")
    server = FakeServer()
    monkeypatch.setattr(cli, "_http_client", server.client)
    return server


def run(argv, capsys):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def no_values(text):
    token = fixture("login_success")["data"]["accessToken"]
    return PASSWORD not in text and token not in text and "kim" not in text


# vault set|clear


def test_vault_set(ring, monkeypatch, capsys):
    TokenStore().save(API, "tok-other-account")
    monkeypatch.setattr("builtins.input", lambda prompt: " kim ")
    prompts = []
    monkeypatch.setattr("getpass.getpass", lambda prompt: prompts.append(prompt) or PASSWORD)
    code, out, err = run(["vault", "set"], capsys)
    assert code == 0
    assert out.strip() == "자격증명을 OS 보안 저장소에 저장했습니다."
    assert ring.data == {(cr.SERVICE, cr.KEY_ID): "kim", (cr.SERVICE, cr.KEY_PASSWORD): PASSWORD}
    assert prompts and PASSWORD not in out + err
    assert TokenStore().load(API) is None  # 다른 계정의 세션을 지운다


def test_vault_set_notes_env(ring, env_creds, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "lee")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "pw2")
    code, out, _ = run(["vault", "set"], capsys)
    assert code == 0 and len(out.strip().splitlines()) == 1 and "환경변수" in out


def test_vault_set_empty(ring, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "kim")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    code, _, err = run(["vault", "set"], capsys)
    assert code == 1 and "저장하지 않았습니다" in err and ring.data == {}


def test_vault_set_interrupted(ring, monkeypatch, capsys):
    def stop(prompt):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", stop)
    code, _, err = run(["vault", "set"], capsys)
    assert code == 1 and "저장하지 않았습니다" in err and ring.data == {}


def test_vault_clear(ring, capsys):
    cr.store_credentials("kim", PASSWORD, ring)
    TokenStore().save(API, "tok")
    code, out, _ = run(["vault", "clear"], capsys)
    assert code == 0 and out.strip() == "OS 보안 저장소의 자격증명과 저장한 세션을 지웠습니다."
    assert ring.data == {} and TokenStore().load(API) is None
    code, out, _ = run(["vault", "clear"], capsys)
    assert code == 0 and out.strip() == "지울 자격증명이 없습니다."


def test_vault_backend_error(monkeypatch, capsys):
    from keyring.errors import NoKeyringError

    class Broken(FakeKeyring):
        def set_password(self, service_name, username, password):
            raise NoKeyringError("없음")

    monkeypatch.setattr(cr, "get_backend", Broken)
    monkeypatch.setattr("builtins.input", lambda prompt: "kim")
    monkeypatch.setattr("getpass.getpass", lambda prompt: PASSWORD)
    code, _, err = run(["vault", "set"], capsys)
    assert code == 1 and "OS 보안 저장소를 쓸 수 없습니다" in err and PASSWORD not in err


# login --check


def test_login_check_logs_in_then_reuses(env_creds, server, capsys):
    server.routes = {LOGIN: [fixture("login_success")], VALIDATE: [fixture("validate_success")]}
    code, out, err = run(["login", "--check"], capsys)
    assert code == 0
    assert out.splitlines() == [
        "자격증명: 환경변수",
        "저장한 세션: 없음",
        "로그인: 됨 (방금 로그인해 세션을 저장했습니다)",
    ]
    assert no_values(out + err) and server.paths() == [LOGIN]

    code, out, _ = run(["login", "--check"], capsys)
    assert code == 0
    assert out.splitlines()[1:] == ["저장한 세션: 살아 있음", "로그인: 됨 (저장한 세션을 씁니다)"]
    assert server.paths() == [LOGIN, VALIDATE]


def test_login_check_expired_session(ring, server, capsys):
    cr.store_credentials("kim", PASSWORD, ring)
    TokenStore().save(API, "tok-old")
    server.routes = {VALIDATE: [fixture("validate_need_login")], LOGIN: [fixture("login_success")]}
    code, out, err = run(["login", "--check"], capsys)
    assert code == 0
    assert out.splitlines() == [
        "자격증명: OS 보안 저장소",
        "저장한 세션: 만료됨",
        "로그인: 됨 (방금 로그인해 세션을 저장했습니다)",
    ]
    assert no_values(out + err) and server.paths() == [VALIDATE, LOGIN]
    assert TokenStore().load(API) == fixture("login_success")["data"]["accessToken"]


def test_login_check_wrong_password(env_creds, server, capsys):
    server.routes = {LOGIN: [fixture("login_invalid_credential")]}
    code, out, err = run(["login", "--check"], capsys)
    assert code == 1
    assert "로그인: 안 됨 — 아이디 또는 비밀번호가 틀렸습니다" in out
    assert "doi-get vault set" in out
    assert no_values(out + err) and server.paths() == [LOGIN]


def test_login_check_no_credentials(ring, server, capsys):
    code, out, _ = run(["login", "--check"], capsys)
    assert code == 1
    assert out.splitlines()[0] == "자격증명: 없음"
    assert "doi-get vault set" in out and server.requests == []


def test_login_check_network_error(env_creds, server, capsys):
    server.routes = {LOGIN: [httpx.ConnectError("연결 실패")]}
    code, out, _ = run(["login", "--check"], capsys)
    assert code == 1 and "로그인: 확인하지 못했습니다" in out and "ConnectError" in out


# scripts/dev_run.py


def test_dev_run_moves_env(monkeypatch):
    spec = importlib.util.spec_from_file_location("dev_run", ROOT / "scripts" / "dev_run.py")
    dev_run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dev_run)
    monkeypatch.delenv(cr.ENV_ID, raising=False)
    monkeypatch.delenv(cr.ENV_PASSWORD, raising=False)
    monkeypatch.setenv("HYU_SSO_ID", "kim")
    monkeypatch.setenv("HYU_SSO_PASSWORD", PASSWORD)
    seen = {}

    def fake_main(argv):
        import os

        seen.update(
            argv=argv,
            id=os.environ.get(cr.ENV_ID),
            pw=os.environ.get(cr.ENV_PASSWORD),
            left=os.environ.get("HYU_SSO_PASSWORD"),
        )
        return 0

    monkeypatch.setattr(cli, "main", fake_main)
    assert dev_run.main(["login", "--check"]) == 0
    assert seen == {"argv": ["login", "--check"], "id": "kim", "pw": PASSWORD, "left": None}
