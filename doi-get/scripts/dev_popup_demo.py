"""보여 주기용: 사람 확인 때와 같은 길로 example.com을 마우스 옆 새 작은 Aside 창으로 띄웠다가
닫는다.

사람 확인 화면 없이 새 창 띄우기·옮기기·닫기를 눈으로 본다. 패키지에 싣지 않는다. 로그인하지 않는다.

    uv run python scripts/dev_popup_demo.py [초]

창 제목·주소는 출력하지 않고 자리·크기와 탭 상태만 낸다.
"""

from __future__ import annotations

import sys
import time

from doi_get.fetch import aside
from doi_get.fetch.aside import AsideRepl, AsideSession
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.fetch.window import ChallengeWindow, browser_windows

URL = "https://example.com/"
# 띄운 탭이 아직 브라우저에 남아 있는지(내 탭만 본다)
LEFT = (
    "__dgOut({left: !!__dg.frontId && (await listBrowserTabs()).some("
    "(t) => t.targetId === __dg.frontId)});"
)


def _size(r: tuple[int, int, int, int]) -> str:
    return f"자리 ({r[0]}, {r[1]}) 크기 {r[2] - r[0]}×{r[3] - r[1]}"


def main(argv: list[str]) -> int:
    hold = float(argv[0]) if argv else 3.0
    exe = aside.find_executable()
    if exe is None:
        print("aside 명령이 없습니다", file=sys.stderr)
        return 1
    win = ChallengeWindow()
    api = win.api
    if api is None or win.executable() is None:
        print("이 컴퓨터에서는 새 창을 띄울 수 없습니다(Windows 전용)", file=sys.stderr)
        return 1
    before = {w.handle: api.rect(w.handle) for w in browser_windows(api.windows())}
    print(f"사용자의 Aside 창 {len(before)}개")
    repl = AsideRepl(exe)
    session = AsideSession(
        repl,
        RateLimiter((0, 0)),
        lambda m: print(m.rstrip("\a"), file=sys.stderr),
        hold,
        time.monotonic,
        window=win,
    )
    handle = None
    try:
        front = session.present_challenge("demo", URL)  # 새 창 → 탭 찾기 → 창 옮기기
        info = session.front_info
        print(
            f"앞쪽 탭 찾음 {front}: 활성(active) {info.get('active')}, "
            f"보임 {info.get('visible')}, 화면 {info.get('view')}, iframe {info.get('frames')}개"
            f"(하위 프레임 {info.get('child_frames')}개)"
        )
        handle = win.handle
        if handle is None:
            print("새 창을 내 것으로 확인하지 못해 옮기지 않았습니다")
            return 1
        cursor = api.cursor()
        moved = api.rect(handle)
        print(f"새 창: {_size(moved)}, 커서 {cursor}")
        inside = moved[0] <= cursor[0] <= moved[2] and moved[1] <= cursor[1] <= moved[3]
        print(f"커서가 창 위에 있음: {inside}")
        time.sleep(hold)
    finally:
        session.close_challenge()
        time.sleep(1.0)
        try:
            left = repl._send(LEFT, 30).get("left")
            print(f"띄운 탭이 남아 있음: {left}")
            repl.call("close")
        finally:
            repl.close()
    print(f"새 창이 닫힘: {not api.exists(handle)}")
    after = {w.handle: api.rect(w.handle) for w in browser_windows(api.windows())}
    print(f"사용자의 창 자리·크기가 그대로: {after == before}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
