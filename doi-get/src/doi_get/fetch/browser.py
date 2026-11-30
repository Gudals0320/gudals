"""출판사 구간을 여는 브라우저 부품(Playwright).

주소를 열어 페이지 스냅샷을, PDF 주소를 열어 앞부분 확인 결과를 돌려준다. keep이면 같은 응답의
PDF 전체를 함께 돌려준다(저장은 save.py가 한다).
캠퍼스마다 session()으로 새 브라우저 컨텍스트를 연다(쿠키가 섞이지 않게).
"""

from __future__ import annotations

import logging
import shlex
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..pipeline import StageVerdict
from ..redact import redact, redact_url
from ..verdict import Code
from .ratelimit import RateLimiter

log = logging.getLogger(__name__)

INSTALL_HINT = "브라우저(Chromium)가 설치돼 있지 않습니다. 이 명령을 한 번 실행하세요: {command}"
NAV_TIMEOUT_MS = 30_000  # 주소 하나를 여는 시간 제한
SETTLE_S = 25.0  # 자동 제출 폼·자바스크립트 리디렉션이 끝나기를 기다리는 최대 시간
QUIET_MS = 1_500  # 주소가 이만큼 그대로면 끝난 것으로 본다
HEAD_BYTES = 64 * 1024  # PDF 확인에 남기는 앞부분(아니면 거절 화면 문구를 본다)
PDF_TIMEOUT_MS = 180_000  # PDF 응답 하나를 다 받는 시간 제한
MAX_PDF_BYTES = 200 * 1024 * 1024  # 받아 두는 PDF 크기 상한
TEXT_LIMIT = 200_000  # 스냅샷에 남기는 보이는 글 길이


class BrowserError(Exception):
    """주소를 열지 못했을 때(시간 초과, 연결 오류). 흐름에서 ERROR가 된다."""


class BrowserUnavailable(BrowserError):
    """브라우저를 띄우지 못했을 때(아무 주소도 열기 전). 실제 브라우저면 없는 것처럼 다룬다."""


# PdfProbe.content_type: 탭이 파일 내려받기로 바뀌어 닫혀 내용을 볼 수 없었을 때
DOWNLOAD = "download"


@dataclass(frozen=True)
class PageSnapshot:
    """주소 하나를 연 결과."""

    url: str  # 끝 주소
    status: int | None = None  # 끝 문서의 HTTP 상태
    title: str = ""
    html: str = field(default="", repr=False)
    text: str = field(default="", repr=False)  # 보이는 글
    chain: tuple[str, ...] = ()  # 거친 주소들(처음부터 끝까지)


@dataclass(frozen=True)
class PdfProbe:
    """PDF 주소를 연 결과. 내용은 앞부분만 남긴다."""

    url: str  # 끝 주소
    status: int | None = None
    content_type: str | None = None
    head: bytes = field(default=b"", repr=False)
    # 내용 앞부분을 읽었는지. 실제 브라우저가 PDF 문서로 띄웠지만 앞부분을 못 받았으면 False
    head_read: bool = True
    # keep으로 불렀고 PDF였을 때 내용 전체. 못 받았으면 None이고 까닭은 body_error
    body: bytes | None = field(default=None, repr=False)
    body_error: str | None = None


class Browser(Protocol):
    """한 캠퍼스 시도 동안 쓰는 브라우저 컨텍스트."""

    def open(self, url: str) -> PageSnapshot: ...

    def probe_pdf(self, url: str, *, keep: bool = False) -> PdfProbe:
        """PDF 주소를 연다. keep이면 PDF일 때 같은 응답의 전체를 body에 담는다."""
        ...


def too_big(size: int) -> str:
    return f"PDF가 상한({MAX_PDF_BYTES // (1024 * 1024)}MB)보다 큽니다({size}바이트)"


class ChallengePresenter(Protocol):
    """Browser 구현이 선택으로 갖는 고리: 사람 확인 화면을 사용자 앞에 내놓는다.

    확인 화면을 알아본 순간 한 번 불린다. 화면을 앞으로 가져오고 알릴 뿐 누르거나 풀지 않는다.
    """

    def present_challenge(self, phrase: str) -> None: ...


class BrowserFactory(Protocol):
    """session()마다 쿠키가 비어 있는 새 컨텍스트를 준다."""

    def session(self) -> Any:  # ContextManager[Browser]
        ...


def install_command(python: str | None = None, platform: str | None = None) -> str:
    """doi-get이 깔린 파이썬으로 Chromium을 받는 명령.

    pipx·uv tool로 깔면 playwright 명령이 PATH에 없어서 그 환경의 파이썬을 직접 부른다.
    """
    python = sys.executable if python is None else python
    platform = sys.platform if platform is None else platform
    if " " in python:
        python = subprocess.list2cmdline([python]) if platform == "win32" else shlex.quote(python)
    return f"{python} -m playwright install chromium"


def install_hint() -> str:
    return INSTALL_HINT.format(command=install_command())


def _is_missing_browser(exc: BaseException) -> bool:
    text = str(exc)
    return "Executable doesn't exist" in text or "playwright install" in text


class PlaywrightBrowser:
    """BrowserFactory: Chromium을 띄워 캠퍼스마다 컨텍스트를 새로 연다."""

    def __init__(self, limiter: RateLimiter, *, headless: bool = True) -> None:
        self.limiter = limiter
        self.headless = headless

    @contextmanager
    def session(self) -> Iterator[_PlaywrightSession]:
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import sync_playwright
        except ImportError as e:  # 패키지 의존성이라 보통은 없다
            raise StageVerdict(Code.ERROR, f"Playwright를 불러오지 못했습니다: {e}") from None

        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=self.headless)
            except PlaywrightError as e:
                if _is_missing_browser(e):
                    raise StageVerdict(Code.ERROR, install_hint()) from None
                raise BrowserError(f"브라우저를 띄우지 못했습니다: {_one_line(e)}") from None
            try:
                context = browser.new_context(accept_downloads=False)
                context.set_default_navigation_timeout(NAV_TIMEOUT_MS)
                context.set_default_timeout(NAV_TIMEOUT_MS)
                try:
                    yield _PlaywrightSession(context, self.limiter, PlaywrightError)
                finally:
                    context.close()
            finally:
                browser.close()


def _one_line(exc: BaseException) -> str:
    # Playwright 오류 글에는 주소와 호출 기록이 들어 있다. 첫 줄만 가려서 쓴다
    first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
    return redact(first)


class _PlaywrightSession:
    """Browser: 컨텍스트 하나와 페이지 하나."""

    def __init__(self, context: Any, limiter: RateLimiter, error_type: type[Exception]) -> None:
        self._context = context
        self._limiter = limiter
        self._error = error_type
        self._page = context.new_page()
        self._chain: list[str] = []
        self._status: int | None = None
        self._page.on("framenavigated", self._on_navigated)
        self._page.on("response", self._on_response)

    def _on_navigated(self, frame: Any) -> None:
        if frame == self._page.main_frame:
            self._chain.append(frame.url)

    def _on_response(self, response: Any) -> None:
        try:
            req = response.request
            if req.is_navigation_request() and req.frame == self._page.main_frame:
                self._status = response.status
        except self._error:
            pass

    def _settle(self) -> None:
        """리디렉션이 멈출 때까지 기다린다(자동 제출 폼, 자바스크립트 이동)."""
        page = self._page
        deadline = time.monotonic() + SETTLE_S
        last = page.url
        while time.monotonic() < deadline:
            try:
                page.wait_for_load_state("load", timeout=NAV_TIMEOUT_MS)
                page.wait_for_load_state("networkidle", timeout=5_000)
            except self._error:
                pass  # 광고·분석 요청이 끝나지 않는 페이지가 많다
            page.wait_for_timeout(QUIET_MS)
            if page.url == last:
                return
            last = page.url

    def open(self, url: str) -> PageSnapshot:
        page = self._page
        self._chain = []
        self._status = None
        log.debug("브라우저 열기 %s", redact_url(url))
        with self._limiter.slot(url):
            try:
                page.goto(url, wait_until="domcontentloaded")
            except self._error as e:
                # 이동 중에 다음 이동이 시작되면 goto가 실패할 수 있다. 끝난 자리를 본다
                if not self._chain:
                    raise BrowserError(f"주소를 열지 못했습니다: {_one_line(e)}") from None
                log.debug("이동 중 오류(계속 봄): %s", _one_line(e))
            self._settle()
            try:
                title = page.title()
                html = page.content()
                text = page.inner_text("body") if page.query_selector("body") else ""
            except self._error as e:
                raise BrowserError(f"페이지를 읽지 못했습니다: {_one_line(e)}") from None
        snap = PageSnapshot(
            url=page.url,
            status=self._status,
            title=title,
            html=html,
            text=text[:TEXT_LIMIT],
            chain=tuple(self._chain),
        )
        log.debug(
            "브라우저 끝 %s (HTTP %s, 이동 %d번, 제목 %r)",
            redact_url(snap.url),
            snap.status,
            len(snap.chain),
            redact(snap.title),
        )
        return snap

    def probe_pdf(self, url: str, *, keep: bool = False) -> PdfProbe:
        """PDF 주소를 문서로 연다. 문서 응답은 가로채 앞부분만 보고 버린다.

        가로챈 요청 하나(컨텍스트의 쿠키로 나간다)가 내용 전체를 받으므로 keep이면 그것을 그대로
        남긴다. 판정과 저장에 같은 응답을 쓴다.
        """
        page = self._page
        found: dict[str, Any] = {}
        error = self._error

        def handle(route: Any) -> None:
            req = route.request
            if found or not (req.is_navigation_request() and req.frame == page.main_frame):
                route.continue_()
                return
            try:
                resp = route.fetch(timeout=PDF_TIMEOUT_MS)
            except error:
                route.abort()
                return
            ctype = resp.headers.get("content-type")
            body = resp.body()
            if (ctype or "").lower().startswith("application/pdf") or body[:5] == b"%PDF-":
                found.update(url=resp.url, status=resp.status, ctype=ctype, head=body[:HEAD_BYTES])
                if keep:
                    if len(body) > MAX_PDF_BYTES:
                        found["body_error"] = too_big(len(body))
                    else:
                        found["body"] = body
                # 내려받기로 넘어가지 않게 빈 화면으로 바꾼다
                route.fulfill(status=200, content_type="text/html", body="<html></html>")
            else:
                route.fulfill(response=resp)

        log.debug("PDF 확인 %s", redact_url(url))
        self._chain = []
        self._status = None
        with self._limiter.slot(url):
            page.route("**/*", handle)
            try:
                try:
                    page.goto(url, wait_until="domcontentloaded")
                except error as e:
                    if not found and not self._chain:
                        raise BrowserError(f"PDF 주소를 열지 못했습니다: {_one_line(e)}") from None
                if not found:
                    self._settle()
            finally:
                try:
                    page.unroute("**/*", handle)
                except error:
                    pass
            if found:
                probe = PdfProbe(
                    url=found["url"],
                    status=found["status"],
                    content_type=found["ctype"],
                    head=found["head"],
                    body=found.get("body"),
                    body_error=found.get("body_error"),
                )
            else:
                try:
                    html = page.content()
                except error as e:
                    raise BrowserError(f"페이지를 읽지 못했습니다: {_one_line(e)}") from None
                probe = PdfProbe(
                    url=page.url,
                    status=self._status,
                    content_type="text/html",
                    head=html.encode("utf-8")[:HEAD_BYTES],
                )
        log.debug(
            "PDF 확인 끝 %s (HTTP %s, %s, 머리 %r%s)",
            redact_url(probe.url),
            probe.status,
            probe.content_type,
            probe.head[:5],
            f", 전체 {len(probe.body)}바이트" if probe.body is not None else "",
        )
        return probe
