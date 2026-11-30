"""자격증명 읽기: 환경변수 → OS 보안 저장소(keyring) 순서.

자격증명은 이 모듈만 읽고 쓴다.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from ..redact import register_secret

log = logging.getLogger(__name__)

SERVICE = "doi-get"
ENV_ID = "DOIGET_HYU_ID"
ENV_PASSWORD = "DOIGET_HYU_PASSWORD"
# keyring 안에서 쓰는 이름(값이 아니라 항목 이름)
KEY_ID = "hyu-id"
KEY_PASSWORD = "hyu-password"


class Source(StrEnum):
    ENV = "env"
    KEYRING = "keyring"
    NONE = "none"


SOURCE_LABELS: Mapping[Source, str] = {
    Source.ENV: "환경변수",
    Source.KEYRING: "OS 보안 저장소",
    Source.NONE: "없음",
}


class CredentialError(Exception):
    """OS 보안 저장소를 쓸 수 없을 때."""


class Backend(Protocol):
    """keyring 모듈과 같은 꼴. 시험에서는 가짜를 넣는다."""

    def get_password(self, service_name: str, username: str) -> str | None: ...

    def set_password(self, service_name: str, username: str, password: str) -> None: ...

    def delete_password(self, service_name: str, username: str) -> None: ...


@dataclass(frozen=True)
class Credentials:
    user_id: str = field(repr=False)
    password: str = field(repr=False)
    source: Source


def get_backend() -> Backend:
    import keyring

    return keyring  # type: ignore[return-value]


def _keyring_errors() -> tuple[type[BaseException], ...]:
    try:
        from keyring.errors import KeyringError
    except ImportError:  # pragma: no cover
        return (RuntimeError,)
    return (KeyringError, RuntimeError)


def _from_env(env: Mapping[str, str]) -> Credentials | None:
    user_id = env.get(ENV_ID, "").strip()
    password = env.get(ENV_PASSWORD, "")
    if user_id and password:
        return Credentials(user_id, password, Source.ENV)
    return None


def _from_keyring(backend: Backend) -> Credentials | None:
    try:
        user_id = backend.get_password(SERVICE, KEY_ID)
        password = backend.get_password(SERVICE, KEY_PASSWORD)
    except _keyring_errors() as e:
        log.warning("OS 보안 저장소를 읽지 못했습니다: %s", type(e).__name__)
        return None
    if user_id and password:
        return Credentials(user_id.strip(), password, Source.KEYRING)
    return None


def find_credentials(
    env: Mapping[str, str] | None = None, backend: Backend | None = None
) -> Credentials | None:
    """환경변수 두 개가 다 있으면 그것, 아니면 OS 보안 저장소. 없으면 None.

    읽은 비밀번호는 마스킹에 등록한다.
    """
    env = os.environ if env is None else env
    creds = _from_env(env) or _from_keyring(get_backend() if backend is None else backend)
    if creds is not None:
        register_secret(creds.password)
    return creds


def credential_source(
    env: Mapping[str, str] | None = None, backend: Backend | None = None
) -> Source:
    creds = find_credentials(env, backend)
    return Source.NONE if creds is None else creds.source


def env_has_credentials(env: Mapping[str, str] | None = None) -> bool:
    return _from_env(os.environ if env is None else env) is not None


def store_credentials(user_id: str, password: str, backend: Backend | None = None) -> None:
    """OS 보안 저장소에 넣는다. 못 쓰면 CredentialError."""
    user_id = user_id.strip()
    if not user_id or not password:
        raise ValueError("아이디와 비밀번호가 모두 있어야 합니다")
    register_secret(password)
    backend = get_backend() if backend is None else backend
    try:
        backend.set_password(SERVICE, KEY_ID, user_id)
        backend.set_password(SERVICE, KEY_PASSWORD, password)
    except _keyring_errors() as e:
        raise CredentialError(_describe(e)) from None


def clear_credentials(backend: Backend | None = None) -> bool:
    """OS 보안 저장소에서 지운다. 지운 것이 있으면 True."""
    backend = get_backend() if backend is None else backend
    errors = _keyring_errors()
    removed = False
    for key in (KEY_ID, KEY_PASSWORD):
        try:
            if backend.get_password(SERVICE, key) is None:
                continue
            backend.delete_password(SERVICE, key)
            removed = True
        except errors as e:
            if _is_missing(e):
                continue
            raise CredentialError(_describe(e)) from None
    return removed


def _is_missing(e: BaseException) -> bool:
    try:
        from keyring.errors import PasswordDeleteError
    except ImportError:  # pragma: no cover
        return False
    return isinstance(e, PasswordDeleteError)


def _describe(e: Any) -> str:
    # 백엔드 오류 글에 값이 섞이지 않게 종류 이름만 낸다
    return f"OS 보안 저장소를 쓸 수 없습니다 ({type(e).__name__})"
