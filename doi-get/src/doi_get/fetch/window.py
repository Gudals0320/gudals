"""사람 확인 화면을 마우스 옆 새 작은 브라우저 창으로 띄웠다가 닫는 부품.

Windows에서만 움직인다(user32를 ctypes로 부른다). 다른 OS에서는 아무것도 하지 않는다.
사용자 브라우저의 실행 파일(떠 있는 창의 프로세스에서 찾는다)에 `--new-window <주소>`를 넘겨 새 창을
띄우고, 새로 생긴 그 창만 커서 옆으로 옮겨 맨 앞에 두었다가 닫는다(WM_CLOSE 창 메시지).
사용자의 다른 창·탭은 옮기거나 닫지 않는다. 페이지나 브라우저에 클릭·키 입력을 보내지 않는다.
창 제목·실행 파일 경로는 로그에 남기지 않는다.
"""

from __future__ import annotations

import atexit
import logging
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

log = logging.getLogger(__name__)

# 작은 창 크기(96 DPI 기준 논리 크기). Aside는 너비 700쯤보다 작게 줄지 않는다
SIZE = (720, 460)
MIN_SIZE = (300, 200)  # 이보다 작은 창(알림·메뉴)은 브라우저 창으로 보지 않는다
ABOVE_CURSOR = 40  # 커서가 창 제목 줄 근처에 오게 창 위쪽을 이만큼 위에 둔다
APPEAR_S = 15.0  # 새 창이 뜨기를 기다리는 최대 시간
CLAIM_S = 5.0  # 새 창의 제목이 탭 제목으로 바뀌기를 기다리는 최대 시간
STEP_S = 0.25

Rect = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    exe: str  # 실행 파일 이름(경로 없이, 소문자)
    width: int
    height: int
    path: str = ""  # 실행 파일 전체 경로(새 창을 띄울 때만 쓴다)


class WindowApi(Protocol):
    """user32를 감싼 얇은 층. 시험은 가짜를 넣어 부른 순서를 본다."""

    def windows(self) -> list[Window]: ...  # 보이고 제목이 있는 최상위 창

    def show_normal(self, handle: int) -> None: ...  # 최소화·최대화를 푼다

    def place_topmost(self, handle: int, left: int, top: int, width: int, height: int) -> None: ...

    def move(self, handle: int, left: int, top: int) -> None: ...

    def foreground(self, handle: int) -> None: ...

    def cursor(self) -> tuple[int, int]: ...

    def work_area(self, x: int, y: int) -> Rect: ...  # 그 점이 있는 모니터의 작업 영역

    def rect(self, handle: int) -> Rect: ...

    def scale(self, handle: int) -> float: ...  # 창이 있는 모니터의 배율(1.0 = 96 DPI)

    def exists(self, handle: int) -> bool: ...

    def close(self, handle: int) -> None: ...  # 창에 닫으라는 메시지(WM_CLOSE)를 보낸다


def system_api() -> WindowApi | None:
    """이 컴퓨터의 창 층. Windows가 아니거나 user32를 못 쓰면 None."""
    if sys.platform != "win32":
        return None
    try:
        from ._win32 import Win32Api

        return Win32Api()
    except (ImportError, OSError, AttributeError) as e:
        log.debug("창 다루기를 쓸 수 없습니다: %s", e)
        return None


def is_aside(exe: str) -> bool:
    return "aside" in exe


def browser_windows(windows: list[Window], match: Callable[[str], bool] = is_aside) -> list[Window]:
    """브라우저의 보통 창(알림·메뉴 같은 작은 창은 뺀다)."""
    return [
        w for w in windows if match(w.exe) and w.width >= MIN_SIZE[0] and w.height >= MIN_SIZE[1]
    ]


def placed(cursor: tuple[int, int], size: tuple[int, int], area: Rect) -> tuple[int, int]:
    """커서 옆(가로 가운데, 커서가 위쪽에 오게) 자리. 작업 영역 안에 다 들어오게 민다."""
    x, y = cursor
    w, h = size
    left_, top_, right_, bottom_ = area
    left = max(left_, min(x - w // 2, right_ - w))
    top = max(top_, min(y - ABOVE_CURSOR, bottom_ - h))
    return left, top


def _launch(args: list[str]) -> None:
    # 이미 떠 있는 브라우저에 주소를 넘기고 곧 끝난다
    subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


class ChallengeWindow:
    """사람 확인 동안 확인 화면을 커서 옆 새 작은 브라우저 창으로 띄우고, 끝나면 그 창만 닫는다.

    launch(url)로 띄우고, 그 창의 탭을 찾아 claim(탭 제목)으로 내 창임을 확인한 뒤에만 옮긴다.
    claim()이 True를 돌려주면 close()를 꼭 부른다(두 번 불러도 된다). 프로그램이 끝날 때도
    닫게 atexit에 걸어 둔다.
    """

    def __init__(
        self,
        api: WindowApi | None = None,
        *,
        size: tuple[int, int] = SIZE,
        match: Callable[[str], bool] = is_aside,
        launch: Callable[[list[str]], Any] = _launch,
        appear_s: float = APPEAR_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_exit: Callable[[Callable[[], None]], Any] = atexit.register,
        off_exit: Callable[[Callable[[], None]], Any] = atexit.unregister,
    ) -> None:
        self._api = api if api is not None else system_api()
        self._size = size
        self._match = match
        self._launch = launch
        self._appear_s = appear_s
        self._sleep = sleep
        self._clock = clock
        self._on_exit = on_exit
        self._off_exit = off_exit
        self._candidate: int | None = None  # 띄운 뒤 새로 생긴 창(아직 내 것인지 모름)
        self._opened: int | None = None  # 내 것으로 확인해 옮긴 창

    @property
    def handle(self) -> int | None:
        """띄워 둔 창(없으면 None)."""
        return self._opened

    @property
    def api(self) -> WindowApi | None:
        return self._api

    def executable(self) -> str | None:
        """떠 있는 브라우저 창의 실행 파일 경로. 창 층이 없거나 못 찾으면 None."""
        if self._api is None:
            return None
        try:
            found = browser_windows(self._api.windows(), self._match)
        except Exception as e:  # noqa: BLE001 - 못 찾으면 창 없이 간다
            log.debug("브라우저 창을 찾지 못했습니다: %s", e)
            return None
        return next((w.path for w in found if w.path), None)

    def launch(self, url: str) -> bool:
        """url을 새 브라우저 창으로 띄우고, 실행 전후에 새로 생긴 브라우저 창이 정확히 하나면 후보로
        잡아 둔다. 후보는 claim()으로 내 창임을 확인하기 전에는 옮기거나 닫지 않는다."""
        api = self._api
        if api is None:
            return False
        self.close()  # 앞서 띄운 창이 남아 있으면 먼저 닫는다
        exe = self.executable()
        if exe is None:
            log.debug("브라우저 실행 파일을 찾지 못했습니다")
            return False
        try:
            before = {w.handle for w in api.windows()}
            self._launch([exe, "--new-window", url])
        except Exception as e:  # noqa: BLE001
            log.debug("새 브라우저 창을 띄우지 못했습니다: %s", e)
            return False
        self._candidate = self._wait_new(api, before)
        if self._candidate is None:
            log.debug("새 브라우저 창 하나를 찾지 못했습니다")
            return False
        return True

    def claim(self, title: str) -> bool:
        """후보 창의 제목에 띄운 탭의 제목이 들어 있으면 내 창으로 삼아 커서 옆으로 옮긴다.

        아니면 후보를 버린다(그 사이 사용자가 연 창일 수 있어 옮기거나 닫지 않는다).
        """
        api, handle, self._candidate = self._api, self._candidate, None
        title = title.strip()
        if api is None or handle is None or not title:
            return False
        deadline = self._clock() + CLAIM_S
        while True:
            try:
                mine = any(w.handle == handle and title in w.title for w in api.windows())
            except Exception as e:  # noqa: BLE001
                log.debug("창 목록을 읽지 못했습니다: %s", e)
                return False
            if mine:
                break
            if self._clock() >= deadline:
                log.debug("새 창의 제목이 띄운 탭과 맞지 않아 그 창을 건드리지 않습니다")
                return False
            self._sleep(STEP_S)
        self._opened = handle
        self._on_exit(self.close)
        try:
            self._move(api, handle)
            log.debug("새 브라우저 창을 마우스 옆에 띄웠습니다")
        except Exception as e:  # noqa: BLE001 - 옮기지 못해도 창은 떠 있다
            log.debug("새 브라우저 창을 옮기지 못했습니다: %s", e)
        return True

    def is_open(self) -> bool:
        """내 창이 아직 떠 있는지(사용자가 닫았으면 False)."""
        if self._opened is None or self._api is None:
            return False
        try:
            return self._api.exists(self._opened)
        except Exception:  # noqa: BLE001
            return False

    def _wait_new(self, api: WindowApi, before: set[int]) -> int | None:
        """띄운 뒤 새로 생긴 브라우저 창 하나. 없거나 여럿이면 None(남의 창을 건드리지 않게)."""
        deadline = self._clock() + self._appear_s
        while True:
            try:
                found = browser_windows(api.windows(), self._match)
            except Exception as e:  # noqa: BLE001
                log.debug("창 목록을 읽지 못했습니다: %s", e)
                return None
            new = [w for w in found if w.handle not in before]
            if len(new) == 1:
                return new[0].handle
            if len(new) > 1:
                log.debug("새 브라우저 창이 여럿이라 고르지 않습니다")
                return None
            if self._clock() >= deadline:
                return None
            self._sleep(STEP_S)

    def _move(self, api: WindowApi, handle: int) -> None:
        api.show_normal(handle)
        cursor = api.cursor()
        area = api.work_area(*cursor)
        scale = api.scale(handle) or 1.0
        width = min(round(self._size[0] * scale), area[2] - area[0])
        height = min(round(self._size[1] * scale), area[3] - area[1])
        left, top = placed(cursor, (width, height), area)
        api.place_topmost(handle, left, top, width, height)
        # 창이 최소 크기를 지켜 더 커졌으면 다시 작업 영역 안으로 민다
        r = api.rect(handle)
        got = (r[2] - r[0], r[3] - r[1])
        if got != (width, height):
            again = placed(cursor, got, area)
            if again != (r[0], r[1]):
                api.move(handle, *again)
        api.foreground(handle)

    def close(self) -> None:
        """내 창을 닫는다. 내 창이 없거나 이미 닫혔으면 아무것도 하지 않는다."""
        self._candidate = None
        opened, self._opened = self._opened, None
        if opened is None or self._api is None:
            return
        try:
            self._off_exit(self.close)
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._api.exists(opened):
                self._api.close(opened)
                log.debug("띄운 브라우저 창을 닫았습니다")
        except Exception as e:  # noqa: BLE001
            log.debug("띄운 브라우저 창을 닫지 못했습니다: %s", e)
