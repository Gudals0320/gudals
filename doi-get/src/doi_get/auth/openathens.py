"""캠퍼스 지점으로 OpenAthens 세션을 시작하는 주소(sessionInitiatorUrl) 받기.

이 주소를 브라우저로 열면 그 지점의 OpenAthens 세션이 생기고 returnUrlPath로 돌아온다.
여는 일은 fetch/browser.py(M3)가 한다.
"""

from __future__ import annotations

from typing import Any

from ..redact import register_secret
from .library import LibraryClient, LibraryError, _one_line

CODE_RETRIEVED = "success.retrieved"


class OpenAthensError(LibraryError):
    """oa-auth가 실패했을 때. code에 서버 응답 코드가 있다."""


def session_initiator_url(library: LibraryClient, token: str, target_url: str) -> str:
    """target_url(논문 주소)을 학외접속 주소로 감싸 oa-auth에 넘기고 세션 시작 주소를 받는다."""
    inst = library.institution
    body = {
        "returnUrlType": inst.return_url_type,
        "branchId": inst.branch_id,
        "returnUrlPath": inst.redirect_url(target_url),
    }
    data = library.post_json(inst.oa_auth_url, body, token=token)
    code = str(data.get("code") or "") or None
    outer: Any = data.get("data")
    inner = outer.get("data") if isinstance(outer, dict) else None
    status = str(outer.get("statusCode")) if isinstance(outer, dict) else None
    url = inner.get("sessionInitiatorUrl") if isinstance(inner, dict) else None

    if data.get("success") is True and status == "200" and isinstance(url, str) and url:
        register_secret(url)  # 한 번 쓰는 세션 시작 주소라 로그에 남기지 않는다
        return url

    message = _one_line(data.get("message"))
    detail = ", ".join(
        x
        for x in (f"code={code}" if code else "", f"statusCode={status}" if status else "", message)
        if x
    )
    raise OpenAthensError(
        f"{inst.name} 지점의 OpenAthens 세션을 열지 못했습니다"
        + (f" ({detail})" if detail else ""),
        code=code,
    )
