"""로그·출력에서 비밀 값과 쿠키·인증 머리 값을 가린다."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable, Mapping
from urllib.parse import parse_qsl, quote, quote_plus, unquote_plus, urlencode, urlsplit, urlunsplit

MASK = "***"
# 로그인·세션 값(일회용 토큰, SAML, 세션 번호): 로그에도 사용자에게 주는 결과에도 남기지 않는다
SESSION_QUERY_KEYS = frozenset(
    {
        "t",
        "token",
        "access_token",
        "samlrequest",
        "samlresponse",
        "relaystate",
        "signature",
        "sigalg",
        "code",
        "state",
        "ticket",
        "session",
        "sessionid",
        "sid",
    }
)
# 파일 주소의 서명 값: 그 주소를 여는 데 필요해 결과(pdf_url)에는 그대로 두고 로그에서만 가린다
SIGNED_LINK_QUERY_KEYS = frozenset(
    {"md5", "pid", "x-amz-security-token", "x-amz-signature", "x-amz-credential"}
)
# 로그에서 가리는 쿼리 값 전부
SENSITIVE_QUERY_KEYS = SESSION_QUERY_KEYS | SIGNED_LINK_QUERY_KEYS
SENSITIVE_HEADERS = frozenset({"cookie", "set-cookie", "authorization", "proxy-authorization"})

_NAMES = r"set-cookie|cookie|proxy-authorization|authorization"
# 'Cookie': 'a=b' 같은 dict·JSON 표기
_HEADER_QUOTED = re.compile(rf"""(?i)(["'])({_NAMES})\1(\s*:\s*)(["'])(?:\\.|(?!\4).)*\4""")
# Cookie: a=b 같은 머리 줄(줄 끝까지 가린다)
_HEADER_LINE = re.compile(rf"(?i)\b({_NAMES})(\s*:\s*)[^\r\n]+")


class Redactor:
    """등록한 비밀 값과 민감한 머리 값을 가린다."""

    def __init__(self, mask: str = MASK) -> None:
        self.mask = mask
        self._secrets: set[str] = set()
        self._pattern: re.Pattern[str] | None = None
        self._lock = threading.Lock()

    def add(self, *values: str | None) -> None:
        """비밀 값을 등록한다. 빈 값은 무시하고 URL 인코딩한 꼴도 함께 가린다."""
        with self._lock:
            for v in values:
                if v:
                    self._secrets.update({v, quote(v, safe=""), quote_plus(v)})
            self._pattern = None

    def clear(self) -> None:
        with self._lock:
            self._secrets.clear()
            self._pattern = None

    def _compiled(self) -> re.Pattern[str] | None:
        with self._lock:
            if self._pattern is None and self._secrets:
                parts = sorted(self._secrets, key=len, reverse=True)
                self._pattern = re.compile("|".join(map(re.escape, parts)))
            return self._pattern

    def redact(self, text: str) -> str:
        if not text:
            return text
        pattern = self._compiled()
        if pattern is not None:
            text = pattern.sub(self.mask, text)
        text = _HEADER_QUOTED.sub(
            lambda m: f"{m[1]}{m[2]}{m[1]}{m[3]}{m[4]}{self.mask}{m[4]}", text
        )
        return _HEADER_LINE.sub(lambda m: f"{m[1]}{m[2]}{self.mask}", text)

    def redact_headers(
        self, headers: Mapping[str, str] | Iterable[tuple[str, str]]
    ) -> list[tuple[str, str]]:
        """머리 목록을 로그에 남길 꼴로 바꾼다."""
        items = headers.items() if isinstance(headers, Mapping) else headers
        return [
            (k, self.mask if k.lower() in SENSITIVE_HEADERS else self.redact(v)) for k, v in items
        ]


class RedactFilter(logging.Filter):
    """로그 레코드의 메시지·예외·스택을 가린다. 핸들러에 붙인다."""

    def __init__(self, redactor: Redactor | None = None) -> None:
        super().__init__()
        self.redactor = default_redactor if redactor is None else redactor

    def filter(self, record: logging.LogRecord) -> bool:
        r = self.redactor
        record.msg = r.redact(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = r.redact(record.exc_text)
        if record.stack_info:
            record.stack_info = r.redact(record.stack_info)
        return True


default_redactor = Redactor()


def register_secret(*values: str | None) -> None:
    default_redactor.add(*values)


def redact(text: str) -> str:
    return default_redactor.redact(text)


def redact_headers(
    headers: Mapping[str, str] | Iterable[tuple[str, str]],
) -> list[tuple[str, str]]:
    return default_redactor.redact_headers(headers)


def redact_url(url: str | None) -> str:
    """주소의 민감한 쿼리 값(토큰, SAML, 서명)을 가리고 조각(#…)을 지운 뒤 등록한 비밀도 가린다."""
    if not url:
        return url or ""
    try:
        parts = urlsplit(url)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return redact(url)
    if pairs:
        masked = [(k, MASK if k.lower() in SENSITIVE_QUERY_KEYS else v) for k, v in pairs]
        query = urlencode(masked, safe="*/:")
    else:
        query = parts.query
    return redact(urlunsplit((parts.scheme, parts.netloc, parts.path, query, "")))


def public_url(url: str | None) -> str:
    """사용자에게 주는 결과의 주소(pdf_url). 열 수 있게 그대로 두되 로그인·세션 값과 비밀만 가린다.

    가릴 값이 없으면 주소를 한 글자도 바꾸지 않는다(다시 인코딩하지 않는다).
    """
    if not url:
        return url or ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return redact(url)
    if parts.query:
        pieces = []
        for piece in parts.query.split("&"):
            key, eq, _ = piece.partition("=")
            if eq and unquote_plus(key).lower() in SESSION_QUERY_KEYS:
                piece = f"{key}={MASK}"
            pieces.append(piece)
        url = urlunsplit(parts._replace(query="&".join(pieces)))
    return redact(url)
