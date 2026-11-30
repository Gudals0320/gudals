"""판정 코드, 결과 자료형, JSON·사람용 출력."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Code(StrEnum):
    OK = "OK"
    OPEN_ACCESS = "OPEN_ACCESS"
    NOT_SUBSCRIBED = "NOT_SUBSCRIBED"
    AUTH_FAILED = "AUTH_FAILED"
    BLOCKED = "BLOCKED"
    NOT_FOUND = "NOT_FOUND"
    ERROR = "ERROR"


SUCCESS_CODES = frozenset({Code.OK, Code.OPEN_ACCESS})

# NOT_SUBSCRIBED일 때 기본 대안 안내
DEFAULT_ALTERNATIVES: tuple[str, ...] = (
    "도서관 원문복사서비스로 신청",
    "저자에게 사본 요청",
    "오픈 액세스 버전(저자 원고, 프리프린트) 찾기",
)


@dataclass(frozen=True)
class Attempt:
    """캠퍼스 하나를 시도한 기록."""

    campus: str
    code: Code
    reason: str | None = None
    url: str | None = None  # 연 주소


@dataclass(frozen=True)
class Result:
    code: Code
    doi: str
    campus: str | None = None  # 통한 캠퍼스(OK일 때)
    pdf_url: str | None = None
    file: str | None = None  # 저장한 PDF 파일 경로
    manual_url: str | None = None  # BLOCKED일 때 브라우저로 직접 열 학외접속 주소
    publisher: str | None = None
    journal: str | None = None
    title: str | None = None
    reason: str | None = None
    attempts: tuple[Attempt, ...] = ()
    alternatives: tuple[str, ...] = ()
    save_error: str | None = None  # 판정은 OK·OPEN_ACCESS인데 저장하지 못한 까닭(reason에도 싣는다)

    @property
    def ok(self) -> bool:
        return self.code in SUCCESS_CODES


EXIT_SAVE_FAILED = 3


def exit_code(result: Result) -> int:
    """OK·OPEN_ACCESS는 0(저장만 실패했으면 3), 그 밖은 1."""
    if not result.ok:
        return 1
    return EXIT_SAVE_FAILED if result.save_error else 0


def to_dict(result: Result) -> dict[str, Any]:
    return {
        "code": result.code.value,
        "doi": result.doi,
        "campus": result.campus,
        "pdf_url": result.pdf_url,
        "file": result.file,
        "manual_url": result.manual_url,
        "publisher": result.publisher,
        "journal": result.journal,
        "title": result.title,
        "reason": result.reason,
        "attempts": [
            {"campus": a.campus, "code": a.code.value, "reason": a.reason, "url": a.url}
            for a in result.attempts
        ],
        "alternatives": list(result.alternatives),
    }


def to_json(result: Result, *, indent: int | None = 2) -> str:
    return json.dumps(to_dict(result), ensure_ascii=False, indent=indent)


def render_text(
    result: Result,
    *,
    verbose: bool = False,
    labels: Mapping[str, str] | None = None,
) -> str:
    """사람이 읽는 한국어 출력(BRIEF 판정 표의 "사용자에게 보일 것")."""
    labels = labels or {}

    def label(campus: str | None) -> str:
        return labels.get(campus, campus) if campus else "알 수 없음"

    code = result.code
    reason = result.reason
    lines: list[str] = []

    if code is Code.OK:
        lines.append(f"[OK] {label(result.campus)} 경로로 PDF에 접근했습니다.")
    elif code is Code.OPEN_ACCESS:
        lines.append("[OPEN_ACCESS] 인증 없이 받을 수 있는 공개 PDF가 있습니다.")
    elif code is Code.NOT_SUBSCRIBED:
        lines.append("[NOT_SUBSCRIBED] 시도한 캠퍼스에서 이 논문을 구독하지 않습니다.")
    elif code is Code.AUTH_FAILED:
        lines.append(f"[AUTH_FAILED] 로그인에 실패했습니다: {reason or '원인을 알 수 없음'}")
    elif code is Code.BLOCKED:
        lines.append(f"[BLOCKED] 접근이 차단됐습니다: {reason or '원인을 알 수 없음'}")
    elif code is Code.NOT_FOUND:
        lines.append(f"[NOT_FOUND] 찾지 못했습니다: {reason or '원인을 알 수 없음'}")
    else:
        lines.append(f"[ERROR] 오류가 났습니다: {reason or '원인을 알 수 없음'}")

    lines.append(f"DOI: {result.doi}")
    if result.title:
        lines.append(f"제목: {result.title}")
    if result.publisher or code is Code.NOT_SUBSCRIBED:
        lines.append(f"출판사: {result.publisher or '알 수 없음'}")
    if result.journal or code is Code.NOT_SUBSCRIBED:
        lines.append(f"저널: {result.journal or '알 수 없음'}")
    if result.pdf_url:
        lines.append(f"PDF: {result.pdf_url}")
    if result.file:
        lines.append(f"저장: {result.file}")
    if result.save_error:
        lines.append(f"저장하지 못했습니다: {result.save_error}")
    if result.manual_url:
        lines.append(f"직접 열 주소: {result.manual_url}")
    if code is Code.NOT_SUBSCRIBED and reason:
        lines.append(f"이유: {reason}")

    if result.attempts and (verbose or code is Code.NOT_SUBSCRIBED):
        lines.append("시도한 경로:")
        for a in result.attempts:
            detail = f" ({a.reason})" if a.reason else ""
            where = f" {a.url}" if a.url else ""
            lines.append(f"  - {label(a.campus)}: {a.code.value}{detail}{where}")

    if result.alternatives:
        lines.append("대안:")
        lines.extend(f"  - {alt}" for alt in result.alternatives)

    if code is Code.AUTH_FAILED:
        lines.append("자격증명을 다시 넣으려면 'doi-get vault set'을 실행하세요.")
    elif code is Code.BLOCKED:
        if result.manual_url:
            lines.append(
                "위 주소를 브라우저에서 열고 OpenAthens 화면에서 도서관 계정으로 로그인하면 "
                "논문 페이지로 갑니다. 사람 확인은 직접 누르세요."
            )
        else:
            lines.append("잠시 뒤 다시 시도하세요. 되풀이되면 브라우저에서 직접 받으세요.")
    elif code is Code.NOT_FOUND:
        lines.append("DOI가 맞는지 확인하세요. 지원하지 않는 출판사일 수도 있습니다.")
    elif code is Code.ERROR and not verbose:
        lines.append("자세한 내용은 --verbose로 실행해 로그를 보세요.")

    return "\n".join(lines)
