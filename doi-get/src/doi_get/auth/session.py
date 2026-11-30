"""도서관 토큰 저장·읽기·지우기와 살아 있는 토큰 얻기.

토큰 파일은 이 모듈만 읽고 쓴다. 자리는 config.session_dir()(리포 밖 사용자 설정 폴더).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from ..config import session_dir
from ..pipeline import StageVerdict
from ..redact import register_secret
from ..verdict import Code
from .credentials import ENV_ID, ENV_PASSWORD, Credentials, find_credentials
from .library import LibraryClient

log = logging.getLogger(__name__)

TOKEN_FILE = "library-token.json"
NO_CREDENTIALS = (
    f"자격증명이 없습니다. 'doi-get vault set'으로 넣거나 환경변수 {ENV_ID}·{ENV_PASSWORD}를 두세요"
)


class Saved(StrEnum):
    """저장한 토큰의 상태."""

    ALIVE = "alive"
    EXPIRED = "expired"
    NONE = "none"


SAVED_LABELS = {Saved.ALIVE: "살아 있음", Saved.EXPIRED: "만료됨", Saved.NONE: "없음"}


@dataclass(frozen=True)
class LiveToken:
    token: str = field(repr=False)
    saved: Saved  # 확인한 저장 토큰의 상태
    fresh: bool  # 방금 로그인해서 얻었으면 True


class TokenStore:
    """도서관 토큰 파일. 소유자만 읽게 쓴다(권한을 둘 수 있는 OS에서)."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = session_dir() if directory is None else directory

    @property
    def path(self) -> Path:
        return self.directory / TOKEN_FILE

    def load(self, api_base: str) -> str | None:
        """그 API의 토큰. 없거나 다른 API의 것이거나 깨졌으면 None."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.warning("저장한 세션 파일을 읽지 못해 무시합니다: %s", self.path)
            return None
        if not isinstance(data, dict) or data.get("api_base") != api_base:
            return None
        token = data.get("token")
        if not isinstance(token, str) or not token:
            return None
        register_secret(token)
        return token

    def save(self, api_base: str, token: str) -> None:
        register_secret(token)
        self.directory.mkdir(parents=True, exist_ok=True)
        _owner_only(self.directory, 0o700)
        text = json.dumps({"api_base": api_base, "token": token})
        fd, tmp = tempfile.mkstemp(prefix=".token-", dir=self.directory)
        try:
            _owner_only(Path(tmp), 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        _owner_only(self.path, 0o600)

    def clear(self) -> bool:
        """지운 것이 있으면 True."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            return False
        return True


def _owner_only(path: Path, mode: int) -> None:
    # Windows는 사용자 폴더(%APPDATA%) 권한을 따른다
    if sys.platform != "win32":
        os.chmod(path, mode)


def check_saved(library: LibraryClient, store: TokenStore) -> tuple[Saved, str | None]:
    """저장한 토큰을 validate로 확인한다. 살아 있으면 (ALIVE, 토큰)."""
    api_base = library.institution.api_base
    token = store.load(api_base)
    if token is None:
        return Saved.NONE, None
    if library.validate(token):
        return Saved.ALIVE, token
    log.info("저장한 도서관 세션이 만료됐습니다")
    return Saved.EXPIRED, None


def login_and_save(library: LibraryClient, store: TokenStore, credentials: Credentials) -> str:
    """로그인해 토큰을 저장한다. 실패하면 StageVerdict(AUTH_FAILED)."""
    token = library.login(credentials.user_id, credentials.password)
    store.save(library.institution.api_base, token)
    return token


def get_live_token(
    library: LibraryClient,
    store: TokenStore | None = None,
    credentials: Callable[[], Credentials | None] = find_credentials,
) -> LiveToken:
    """살아 있는 토큰. 저장한 것이 살아 있으면 그것, 아니면 자격증명으로 한 번 로그인한다.

    자격증명이 없거나 로그인이 거절되면 StageVerdict(AUTH_FAILED), 네트워크 문제는 LibraryError.
    """
    store = TokenStore() if store is None else store
    saved, token = check_saved(library, store)
    if token is not None:
        return LiveToken(token, saved, fresh=False)
    creds = credentials()
    if creds is None:
        raise StageVerdict(Code.AUTH_FAILED, NO_CREDENTIALS)
    return LiveToken(login_and_save(library, store, creds), saved, fresh=True)
