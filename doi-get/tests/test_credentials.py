import pytest
from keyring.errors import KeyringError
from library_fakes import FakeKeyring

from doi_get.auth import credentials as cr
from doi_get.redact import redact


@pytest.fixture
def ring():
    return FakeKeyring()


def put(ring, user_id="kim", password="pw-123"):
    ring.set_password(cr.SERVICE, cr.KEY_ID, user_id)
    ring.set_password(cr.SERVICE, cr.KEY_PASSWORD, password)


def test_env_first(ring):
    put(ring, "ring-id", "ring-pw")
    env = {cr.ENV_ID: "env-id", cr.ENV_PASSWORD: "env-pw"}
    creds = cr.find_credentials(env, ring)
    assert (creds.user_id, creds.password, creds.source) == ("env-id", "env-pw", cr.Source.ENV)
    assert redact("비밀번호 env-pw") == "비밀번호 ***"


@pytest.mark.parametrize("env", [{}, {cr.ENV_ID: "env-id"}, {cr.ENV_PASSWORD: "env-pw"}])
def test_keyring_when_env_incomplete(ring, env):
    put(ring)
    creds = cr.find_credentials(env, ring)
    assert (creds.user_id, creds.password, creds.source) == ("kim", "pw-123", cr.Source.KEYRING)
    assert redact("pw-123") == "***"


def test_none(ring):
    assert cr.find_credentials({}, ring) is None
    assert cr.credential_source({}, ring) is cr.Source.NONE
    put(ring)
    assert cr.credential_source({}, ring) is cr.Source.KEYRING


def test_keyring_error_reads_as_none():
    class Broken(FakeKeyring):
        def get_password(self, service_name, username):
            raise KeyringError("백엔드 없음")

    assert cr.find_credentials({}, Broken()) is None


def test_repr_hides_values():
    creds = cr.Credentials("kim", "pw-123", cr.Source.ENV)
    assert "kim" not in repr(creds) and "pw-123" not in repr(creds)


def test_store_and_clear(ring):
    cr.store_credentials(" kim ", "pw-123", ring)
    assert ring.data == {(cr.SERVICE, cr.KEY_ID): "kim", (cr.SERVICE, cr.KEY_PASSWORD): "pw-123"}
    assert cr.clear_credentials(ring) is True
    assert ring.data == {}
    assert cr.clear_credentials(ring) is False


def test_store_needs_both(ring):
    with pytest.raises(ValueError):
        cr.store_credentials("", "pw", ring)
    with pytest.raises(ValueError):
        cr.store_credentials("kim", "", ring)


def test_store_error_hides_value():
    class Broken(FakeKeyring):
        def set_password(self, service_name, username, password):
            raise KeyringError(f"쓰지 못함 {password}")

    with pytest.raises(cr.CredentialError) as e:
        cr.store_credentials("kim", "pw-123", Broken())
    assert "pw-123" not in str(e.value) and "OS 보안 저장소" in str(e.value)


def test_default_backend_is_keyring():
    import keyring

    assert cr.get_backend() is keyring
