"""명령 진입: doi-get <DOI>, login --check, vault set|clear."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
from collections.abc import Callable, Sequence
from typing import NoReturn

import httpx

from . import __version__
from .auth.credentials import (
    ENV_ID,
    ENV_PASSWORD,
    SOURCE_LABELS,
    CredentialError,
    Source,
    clear_credentials,
    env_has_credentials,
    find_credentials,
    store_credentials,
)
from .auth.library import DEFAULT_TIMEOUT, LibraryClient, LibraryError
from .auth.session import NO_CREDENTIALS, SAVED_LABELS, TokenStore, check_saved, login_and_save
from .campus import CampusAccess
from .config import CAMPUS_LABELS, CAMPUSES, Config, ConfigError, load_config
from .fetch.browser import BrowserFactory, PlaywrightBrowser
from .fetch.http import make_client
from .fetch.ratelimit import RateLimiter
from .fetch.real import pick as pick_real_browser
from .institution import InstitutionError, load_institution
from .openaccess import OpenPdfDownloader, UnpaywallFinder
from .pipeline import Stages, StageVerdict, run
from .redact import RedactFilter, redact
from .resolve import CrossrefResolver
from .save import PdfSaver
from .verdict import Code, Result, exit_code, render_text, to_json

USAGE_ERROR = 2

USAGE = """doi-get <DOI|doi.org URL> [-o 경로] [--no-save] [--campus seoul|erica|auto] [--json]
               [--verbose]
       doi-get login --check
       doi-get vault set|clear"""

EPILOG = """다른 명령:
  doi-get login --check     자격증명·세션 상태 확인
  doi-get vault set|clear   자격증명 저장/삭제

저장 자리: -o > 설정 download_dir > OS의 다운로드 폴더. 이름은 논문 제목(없으면 DOI)이고,
같은 이름이 있으면 번호를 붙인다. 이미 있는 파일은 덮어쓰지 않는다.

종료 코드: 0 OK·OPEN_ACCESS, 1 그 밖의 판정, 2 잘못된 사용법,
          3 OK·OPEN_ACCESS지만 PDF를 저장하지 못함"""


class _Formatter(argparse.RawDescriptionHelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):  # type: ignore[no-untyped-def]
        super().add_usage(usage, actions, groups, prefix="사용법: ")


class _Parser(argparse.ArgumentParser):
    def __init__(self, **kw) -> None:  # type: ignore[no-untyped-def]
        super().__init__(formatter_class=_Formatter, add_help=False, **kw)
        self._positionals.title = "인자"
        self._optionals.title = "선택"
        self.add_argument("-h", "--help", action="help", help="이 도움말을 보이고 끝낸다")

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(USAGE_ERROR, f"{self.prog}: 오류: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="doi-get",
        usage=USAGE,
        description="DOI 하나로 한양대 기관 인증을 거쳐 논문 PDF에 닿는다.",
        epilog=EPILOG,
    )
    p.add_argument("doi", metavar="DOI", help="DOI 또는 doi.org 주소")
    p.add_argument(
        "-o",
        "--output",
        metavar="경로",
        help="저장할 폴더 또는 파일 이름(있는 폴더이거나 끝이 / \\ 이면 그 안에 자동 이름)",
    )
    p.add_argument("--no-save", action="store_true", help="PDF를 저장하지 않고 판정만 한다")
    p.add_argument(
        "--campus",
        choices=("auto", *CAMPUSES),
        default="auto",
        help="시도할 캠퍼스(기본 auto: 서울 먼저, 안 되면 ERICA)",
    )
    p.add_argument("--json", action="store_true", help="판정 결과를 JSON으로 낸다")
    p.add_argument("-v", "--verbose", action="store_true", help="자세한 로그를 낸다")
    p.add_argument(
        "--version", action="version", version=f"doi-get {__version__}", help="판 번호를 보인다"
    )
    return p


def build_login_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="doi-get login", description="자격증명·세션 상태를 확인한다.")
    p.add_argument("--check", action="store_true", help="로그인 상태만 확인한다")
    return p


def build_vault_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="doi-get vault", description="자격증명을 OS 보안 저장소에 넣거나 지운다.")
    p.add_argument("action", choices=("set", "clear"), help="set: 저장, clear: 삭제")
    return p


def build_stages(
    config: Config,
    *,
    transport: httpx.BaseTransport | None = None,
    browser: BrowserFactory | None = None,
    real_browser: Callable[[RateLimiter], BrowserFactory | None] | None = None,
) -> Stages:
    """실제 단계를 조립한다.

    시험은 transport(HTTP), browser(가짜 창 없는 브라우저), real_browser(요청 간격 부품을
    받아 가짜 실제 브라우저를 주는 함수)를 넣는다. 없으면 설정(fallback_browser)대로 고른다.
    """
    limiter = RateLimiter(config.request_interval)
    client = make_client(config, transport=transport, limiter=limiter)
    library_http = httpx.Client(transport=transport, timeout=DEFAULT_TIMEOUT)
    if real_browser is None:
        real = pick_real_browser(config.fallback_browser, limiter, popup=config.challenge_popup)
    else:
        real = real_browser(limiter) if config.fallback_browser != "none" else None
    access = CampusAccess(
        browser if browser is not None else PlaywrightBrowser(limiter),
        lambda inst: LibraryClient(inst, client=library_http, limiter=limiter),
        real_browser=real,
    )
    return Stages(
        resolve=CrossrefResolver(client),
        open_access=UnpaywallFinder(client, config.unpaywall_email),
        access=access,
        download=OpenPdfDownloader(client),
    )


def setup_logging(verbose: bool) -> None:
    logger = logging.getLogger("doi_get")
    for h in list(logger.handlers):
        if getattr(h, "_doi_get", False):
            logger.removeHandler(h)
    handler = logging.StreamHandler(sys.stderr)
    handler._doi_get = True  # type: ignore[attr-defined]
    handler.addFilter(RedactFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if verbose else logging.WARNING)


def _utf8_stdout() -> None:
    enc = (getattr(sys.stdout, "encoding", None) or "").lower().replace("-", "")
    if enc != "utf8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def _http_client() -> httpx.Client:
    """인증 명령이 쓰는 HTTP 클라이언트. 시험에서 바꿔 끼운다."""
    return httpx.Client(timeout=DEFAULT_TIMEOUT)


def _cmd_login(argv: Sequence[str]) -> int:
    build_login_parser().parse_args(argv)
    setup_logging(False)
    try:
        config = load_config()
        inst = load_institution(config.campus_order[0])
    except (ConfigError, InstitutionError) as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        return 1

    creds = find_credentials()
    if creds is None:
        print(f"자격증명: {SOURCE_LABELS[Source.NONE]}")
    else:
        print(f"자격증명: {SOURCE_LABELS[creds.source]}")

    store = TokenStore()
    with _http_client() as client:
        library = LibraryClient(inst, client=client, limiter=RateLimiter(config.request_interval))
        try:
            saved, token = check_saved(library, store)
            print(f"저장한 세션: {SAVED_LABELS[saved]}")
            if token is not None:
                print("로그인: 됨 (저장한 세션을 씁니다)")
                return 0
            if creds is None:
                print(f"로그인: 안 됨 — {NO_CREDENTIALS}")
                return 1
            login_and_save(library, store, creds)
        except StageVerdict as e:
            print(f"로그인: 안 됨 — {redact(e.reason)}")
            return 1
        except LibraryError as e:
            print(f"로그인: 확인하지 못했습니다 — {redact(str(e))}")
            return 1
    print("로그인: 됨 (방금 로그인해 세션을 저장했습니다)")
    return 0


def _cmd_vault(argv: Sequence[str]) -> int:
    ns = build_vault_parser().parse_args(argv)
    try:
        if ns.action == "set":
            user_id = input("아이디: ").strip()
            password = getpass.getpass("비밀번호(화면에 보이지 않음): ")
            if not user_id or not password:
                print(
                    "아이디와 비밀번호를 모두 넣어야 합니다. 저장하지 않았습니다.", file=sys.stderr
                )
                return 1
            store_credentials(user_id, password)
            TokenStore().clear()  # 다른 계정의 세션이 남지 않게 한다
            note = (
                f" 단, 환경변수 {ENV_ID}·{ENV_PASSWORD}가 있으면 그것을 먼저 씁니다."
                if env_has_credentials()
                else ""
            )
            print(f"자격증명을 OS 보안 저장소에 저장했습니다.{note}")
            return 0
        removed = clear_credentials()
        session_removed = TokenStore().clear()
        if removed or session_removed:
            print("OS 보안 저장소의 자격증명과 저장한 세션을 지웠습니다.")
        else:
            print("지울 자격증명이 없습니다.")
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\n입력을 멈췄습니다. 저장하지 않았습니다.", file=sys.stderr)
        return 1
    except CredentialError as e:
        print(str(e), file=sys.stderr)
        return 1


def _cmd_fetch(argv: Sequence[str]) -> int:
    ns = build_parser().parse_args(argv)
    setup_logging(ns.verbose)
    try:
        config = load_config()
    except ConfigError as e:
        result = Result(code=Code.ERROR, doi=ns.doi.strip(), reason=f"설정 파일 오류: {e}")
    else:
        saver = None if ns.no_save else PdfSaver(ns.output, config.download_dir)
        result = run(ns.doi, build_stages(config), config=config, campus=ns.campus, saver=saver)

    if ns.json:
        _utf8_stdout()
        print(to_json(result))
    else:
        print(render_text(result, verbose=ns.verbose, labels=CAMPUS_LABELS))
    return exit_code(result)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["login"]:
        return _cmd_login(args[1:])
    if args[:1] == ["vault"]:
        return _cmd_vault(args[1:])
    return _cmd_fetch(args)
