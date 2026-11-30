"""도서관 로그인 API(Pyxis): 로그인, 토큰 확인.

비밀번호와 토큰은 로그·예외 글에 남기지 않는다. 틀린 로그인을 스스로 다시 시도하지 않는다
(다섯 번 틀리면 10분 잠긴다).
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from ..fetch.ratelimit import RateLimiter
from ..institution import Institution
from ..pipeline import StageVerdict
from ..redact import redact, register_secret
from ..verdict import Code

log = logging.getLogger(__name__)

CODE_LOGGED_IN = "success.loggedIn"
CODE_NEED_LOGIN = "error.authentication.needLogin"
CODE_INVALID_CREDENTIAL = "warning.authentication.invalidCredential"
VAULT_HINT = "'doi-get vault set'으로 자격증명을 다시 넣으세요"
DEFAULT_TIMEOUT = 20.0

# 2단계 인증을 요구하는 응답 코드에 들어갈 만한 낱말
_SECOND_FACTOR = re.compile(r"(?i)otp|mfa|2fa|two.?factor|second.?factor|additional.?auth")


class LibraryError(Exception):
    """네트워크 오류, 5xx, 알아볼 수 없는 응답. 흐름에서 ERROR가 된다."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code  # 서버가 준 응답 코드(있으면)


def _one_line(text: Any) -> str:
    return redact(" ".join(str(text or "").split()))


class LibraryClient:
    """기관 하나의 도서관 API. httpx.Client와 요청 간격(RateLimiter)을 주입받는다."""

    def __init__(
        self,
        institution: Institution,
        client: httpx.Client | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.institution = institution
        self._client = client if client is not None else httpx.Client(timeout=DEFAULT_TIMEOUT)
        self._limiter = limiter

    def post_json(self, url: str, body: dict[str, Any], token: str | None = None) -> dict[str, Any]:
        """JSON을 보내고 JSON 객체를 받는다. 네트워크 오류·5xx·JSON 아님은 LibraryError."""
        headers = {"Accept": "application/json"}
        if token is not None:
            headers[self.institution.token_header] = token
        what = url.removeprefix(self.institution.api_base) or url
        try:
            if self._limiter is not None:
                with self._limiter.slot(url):
                    resp = self._client.post(url, json=body, headers=headers)
            else:
                resp = self._client.post(url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise LibraryError(
                f"도서관 API({what})에 요청하지 못했습니다: {type(e).__name__}: {_one_line(e)}"
            ) from None
        if resp.status_code >= 500:
            raise LibraryError(f"도서관 API({what})가 HTTP {resp.status_code}로 응답했습니다")
        try:
            data = resp.json()
        except ValueError:
            raise LibraryError(
                f"도서관 API({what})의 응답이 JSON이 아닙니다 (HTTP {resp.status_code})"
            ) from None
        if not isinstance(data, dict):
            raise LibraryError(f"도서관 API({what})의 응답 꼴이 다릅니다 (HTTP {resp.status_code})")
        log.debug("도서관 API %s: HTTP %s, code=%s", what, resp.status_code, data.get("code"))
        return data

    def login(self, user_id: str, password: str) -> str:
        """로그인해 토큰을 돌려준다. 실패하면 StageVerdict(AUTH_FAILED). 다시 시도하지 않는다."""
        register_secret(password)
        inst = self.institution
        data = self.post_json(
            inst.login_url,
            {"loginId": user_id, "password": password, "isFamilyLogin": False, "isMobile": False},
        )
        code = str(data.get("code") or "")
        message = _one_line(data.get("message"))
        payload = data.get("data")
        token = payload.get("accessToken") if isinstance(payload, dict) else None

        if data.get("success") is True and isinstance(token, str) and token:
            register_secret(token)
            return token

        server = f" (서버: {message})" if message else (f" (서버 코드: {code})" if code else "")
        if _SECOND_FACTOR.search(code):
            reason = (
                f"2단계 인증이 필요합니다{server}. "
                "브라우저로 한 번 로그인해 인증한 뒤 다시 실행하세요"
            )
        elif data.get("success") is True:
            reason = f"로그인 응답에 토큰이 없습니다(추가 인증이 필요할 수 있습니다){server}"
        elif code.startswith(CODE_INVALID_CREDENTIAL):
            reason = f"아이디 또는 비밀번호가 틀렸습니다{server}. {VAULT_HINT}"
        else:
            reason = f"도서관 로그인이 거절됐습니다{server}. {VAULT_HINT}"
        raise StageVerdict(Code.AUTH_FAILED, reason)

    def validate(self, token: str) -> bool:
        """토큰이 살아 있으면 True. 만료(needLogin)나 그 밖의 거절은 False."""
        register_secret(token)
        data = self.post_json(self.institution.validate_url, {}, token=token)
        return data.get("success") is True and data.get("code") == CODE_LOGGED_IN
