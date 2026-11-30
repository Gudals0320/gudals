"""흐름 뼈대: DOI 해석 → 오픈 액세스 확인 → 캠퍼스 순서대로 시도 → PDF 저장 → 결과.

각 단계는 Stages에 끼운다. 저장(Saver)은 run에 따로 넘긴다(없으면 판정만 한다).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

from .config import CAMPUSES, Config
from .redact import redact
from .verdict import DEFAULT_ALTERNATIVES, Attempt, Code, Result

log = logging.getLogger(__name__)

NOT_IMPLEMENTED = "아직 구현되지 않음"


@dataclass(frozen=True)
class Paper:
    """DOI 해석 결과."""

    doi: str  # 정규화한 DOI
    publisher: str | None = None
    journal: str | None = None
    title: str | None = None
    url: str | None = None  # 출판사 논문 페이지


@dataclass(frozen=True)
class Access:
    """캠퍼스 하나를 시도한 결과."""

    code: Code
    reason: str | None = None
    url: str | None = None  # 연 주소
    pdf_url: str | None = None  # OK일 때 PDF 주소(없으면 url을 쓴다)
    manual_url: str | None = None  # BLOCKED일 때 사용자가 브라우저로 직접 열 학외접속 주소
    pdf: bytes | None = field(default=None, repr=False)  # OK이고 PDF를 받아 두라 했을 때 그 내용
    pdf_error: str | None = None  # 받아 두라 했는데 내용을 받지 못한 까닭


class StageVerdict(Exception):
    """단계가 판정을 정해 흐름을 끝낼 때 던진다(예: DOI가 없으면 NOT_FOUND)."""

    def __init__(self, code: Code, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


class SaveFailed(Exception):
    """PDF를 저장하지 못했다(판정은 그대로 둔다). 메시지가 사용자에게 보일 까닭이다."""


class NotPdf(Exception):
    """공개 PDF 주소가 PDF를 주지 않았다. 메시지가 까닭이다."""


class Resolver(Protocol):
    """DOI(또는 doi.org 주소)를 정규화하고 출판사·저널·제목을 채운다."""

    def __call__(self, doi: str) -> Paper: ...


class OpenAccessFinder(Protocol):
    """공개 PDF 주소를 찾으면 돌려주고, 없으면 None."""

    def __call__(self, paper: Paper) -> str | None: ...


class CampusAccessor(Protocol):
    """한 캠퍼스로 인증·주소 변환·페이지 열기·PDF 찾기·판정까지 하고 결과를 낸다.

    keep_pdf면 판정에 쓴 한 번의 요청으로 PDF 전체를 받아 Access.pdf에 담는다(저장할 때만
    그 이름으로 넘긴다).
    """

    def __call__(self, paper: Paper, campus: str, *, keep_pdf: bool = False) -> Access: ...


class PdfDownloader(Protocol):
    """공개 PDF 주소에서 PDF 전체를 받는다. PDF가 아니면 NotPdf."""

    def __call__(self, url: str) -> bytes: ...


class Saver(Protocol):
    """받은 PDF를 파일로 저장한다."""

    def check(self) -> str | None:
        """받기 전에 알 수 있는 저장 실패의 까닭(예: -o로 준 파일이 이미 있음)."""
        ...

    def save(self, data: bytes, paper: Paper) -> str:
        """저장한 경로. 실패하면 SaveFailed."""
        ...


@dataclass(frozen=True)
class Stages:
    resolve: Resolver | None = None
    open_access: OpenAccessFinder | None = None
    access: CampusAccessor | None = None
    download: PdfDownloader | None = None  # 공개 PDF 받기(저장할 때만 쓴다)


def campus_order(campus: str, config: Config) -> tuple[str, ...]:
    """auto면 설정의 순서, 아니면 그 캠퍼스만."""
    if campus == "auto":
        return config.campus_order
    if campus not in CAMPUSES:
        raise ValueError(f"모르는 캠퍼스: {campus}")
    return (campus,)


def _describe(exc: BaseException) -> str:
    text = str(exc)
    return redact(f"{type(exc).__name__}: {text}" if text else type(exc).__name__)


def _try_campus(access: CampusAccessor, paper: Paper, campus: str, keep: bool) -> Access:
    try:
        # 저장하지 않으면 keep_pdf를 넘기지 않는다(앞부분만 보고 버린다)
        return access(paper, campus, keep_pdf=True) if keep else access(paper, campus)
    except StageVerdict as e:
        return Access(code=e.code, reason=e.reason)
    except Exception as e:
        log.debug("캠퍼스 %s 시도 중 예외", campus, exc_info=True)
        return Access(code=Code.ERROR, reason=_describe(e))


def run(
    doi: str,
    stages: Stages,
    *,
    config: Config,
    campus: str = "auto",
    saver: Saver | None = None,
) -> Result:
    """흐름을 돌려 판정 하나를 낸다. 예외를 밖으로 내지 않는다.

    saver가 있으면 OK·OPEN_ACCESS일 때 PDF를 저장한다. 저장만 실패하면 판정은 그대로 두고
    까닭을 save_error(와 reason)에 싣는다.
    """
    paper = Paper(doi=doi.strip())
    attempts: list[Attempt] = []
    blocked: str | None = None  # 받기 전에 아는 저장 실패

    def finish(code: Code, reason: str | None = None, **kw: object) -> Result:
        return Result(
            code=code,
            doi=paper.doi,
            publisher=paper.publisher,
            journal=paper.journal,
            title=paper.title,
            reason=reason,
            attempts=tuple(attempts),
            **kw,  # type: ignore[arg-type]
        )

    def store(code: Code, data: bytes | None, missing: str | None = None, **kw: object) -> Result:
        """판정은 그대로 두고 저장해 본다."""
        if saver is None:
            return finish(code, **kw)  # type: ignore[arg-type]
        error = blocked
        path: str | None = None
        if error is None:
            if data is None:
                error = missing or "PDF 내용을 받지 못했습니다"
            else:
                try:
                    path = saver.save(data, paper)
                except SaveFailed as e:
                    error = str(e)
                except OSError as e:
                    error = _describe(e)
        if error is not None:
            log.warning("PDF를 저장하지 못했습니다: %s", error)
            return finish(code, f"PDF를 저장하지 못했습니다: {error}", save_error=error, **kw)
        return finish(code, file=path, **kw)

    try:
        campuses = campus_order(campus, config)
        if saver is not None:
            try:
                blocked = saver.check()
            except OSError as e:
                blocked = _describe(e)
        keep = saver is not None and blocked is None

        if stages.resolve is None:
            return finish(Code.ERROR, f"DOI 해석: {NOT_IMPLEMENTED}")
        paper = stages.resolve(paper.doi)

        if config.open_access:
            if stages.open_access is None:
                return finish(Code.ERROR, f"오픈 액세스 확인: {NOT_IMPLEMENTED}")
            if oa_url := stages.open_access(paper):
                if not keep:
                    return store(Code.OPEN_ACCESS, None, pdf_url=oa_url)
                if stages.download is None:
                    return store(
                        Code.OPEN_ACCESS,
                        None,
                        f"공개 PDF 받기: {NOT_IMPLEMENTED}",
                        pdf_url=oa_url,
                    )
                try:
                    data = stages.download(oa_url)
                except NotPdf as e:
                    # 공개 주소가 안내 페이지 등을 준다: 캠퍼스 경로로 넘어간다
                    log.warning("공개 PDF 주소가 PDF를 주지 않아 캠퍼스 경로로 넘어갑니다: %s", e)
                else:
                    return store(Code.OPEN_ACCESS, data, pdf_url=oa_url)

        if stages.access is None:
            return finish(Code.ERROR, f"캠퍼스 접근: {NOT_IMPLEMENTED}")

        for name in campuses:
            out = _try_campus(stages.access, paper, name, keep)
            attempts.append(Attempt(campus=name, code=out.code, reason=out.reason, url=out.url))
            if out.code is Code.NOT_SUBSCRIBED:
                continue  # 이때만 다음 캠퍼스로 넘어간다
            if out.code is Code.OK:
                return store(
                    Code.OK, out.pdf, out.pdf_error, campus=name, pdf_url=out.pdf_url or out.url
                )
            return finish(out.code, out.reason, manual_url=out.manual_url)

        return finish(
            Code.NOT_SUBSCRIBED,
            "시도한 모든 캠퍼스에서 구독하지 않음",
            alternatives=DEFAULT_ALTERNATIVES,
        )
    except StageVerdict as e:
        return finish(e.code, e.reason)
    except Exception as e:
        log.debug("흐름 중 예외", exc_info=True)
        return finish(Code.ERROR, _describe(e))
