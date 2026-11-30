"""사람 확인 창: 가짜 창 층·가짜 실행기로 새 창 띄우기·고르기·닫기 순서를 본다."""

from pathlib import Path

import pytest
from aside_fakes import FakeRepl, data
from browser_fakes import page
from window_fakes import EXE, NEW, USER, ExitHooks, FakeApi, Ticks, fake_window

from doi_get.config import parse_config
from doi_get.fetch import aside, real, window
from doi_get.fetch.aside import NOTICE_POPUP, NOTICE_TAB, AsideSession
from doi_get.fetch.browser import BrowserError
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.fetch.window import ChallengeWindow, Window, placed
from doi_get.judge import is_challenge

URL = "https://www.sciencedirect.com/science/article/pii/S0092867418301545/pdfft?crasolve=1"
TITLE = "잠시만 기다리십시오…"


def touched(api, handle):
    return [c for c in api.calls if len(c) > 1 and c[1] == handle]


# --- 창 층 ---


def test_launch_claim_close_order():
    w, api, hooks = fake_window()
    assert w.launch(URL)
    assert ("launch", EXE, "--new-window", URL) in api.calls
    assert w.handle is None and hooks.hooks == []  # 내 창인지 확인하기 전에는 건드리지 않는다
    api.calls.clear()
    assert w.claim(TITLE)
    assert [n for n in api.names() if n != "windows"] == [
        "show_normal",
        "cursor",
        "work_area",
        "place_topmost",
        "rect",
        "foreground",
    ]
    assert w.handle == NEW.handle and hooks.hooks == [w.close]  # 프로그램이 끝날 때도 닫는다
    _, handle, left, top, width, height = next(c for c in api.calls if c[0] == "place_topmost")
    assert handle == NEW.handle and (width, height) == window.SIZE
    assert left <= 960 <= left + width and top <= 500 <= top + height  # 커서가 창 위에 있다
    api.calls.clear()
    w.close()
    assert api.calls == [("exists", NEW.handle), ("close", NEW.handle)]
    assert hooks.hooks == [] and w.handle is None
    api.calls.clear()
    w.close()  # 두 번 닫아도 아무것도 하지 않는다
    assert api.calls == []
    assert touched(api, USER.handle) == []  # 사용자의 창은 건드리지 않는다


def test_window_fits_in_cursor_monitor():
    # 둘째 모니터 오른쪽 아래 구석에 커서가 있다
    area = (1920, 0, 3840, 1040)
    w, api, _ = fake_window(FakeApi(cursor=(3830, 1030), area=area))
    assert w.launch(URL) and w.claim(TITLE)
    left, top, right, bottom = api.placed[NEW.handle]
    assert area[0] <= left and right <= area[2] and area[1] <= top and bottom <= area[3]
    assert placed((0, 0), (700, 400), (0, 0, 1920, 1040)) == (0, 0)


def test_min_size_window_is_pushed_back_inside():
    # 창이 최소 너비를 지켜 더 넓어지면 다시 작업 영역 안으로 민다
    w, api, _ = fake_window(FakeApi(cursor=(1915, 300), min_width=900))
    assert w.launch(URL) and w.claim(TITLE)
    assert "move" in api.names()
    left, _, right, _ = api.placed[NEW.handle]
    assert right <= 1920 and right - left == 900


def test_scale_follows_monitor_dpi():
    w, api, _ = fake_window(FakeApi(scale=1.5))
    assert w.launch(URL) and w.claim(TITLE)
    assert next(c for c in api.calls if c[0] == "place_topmost")[4:] == (1080, 690)


def test_no_executable_does_not_launch():
    api = FakeApi(windows=[Window(1, "글 - Aside", "aside.exe", 1280, 1000)])  # 경로를 못 읽음
    w, _, hooks = fake_window(api)
    assert w.executable() is None
    assert not w.launch(URL)
    assert "launch" not in api.names() and hooks.hooks == []


def test_no_new_window_is_not_taken():
    w, api, hooks = fake_window(FakeApi(appear=()))
    assert not w.launch(URL)
    assert not w.claim(TITLE)
    w.close()
    assert "close" not in api.names() and hooks.hooks == []


def test_two_new_windows_are_not_taken():
    # 그 사이 사용자가 창을 하나 더 열었다: 어느 것이 내 것인지 모르니 건드리지 않는다
    other = Window(8, "새 탭 - Aside", "aside.exe", 1000, 800, path=EXE)
    w, api, _ = fake_window(FakeApi(appear=(NEW, other)))
    assert not w.launch(URL)
    w.close()
    assert "close" not in api.names() and "place_topmost" not in api.names()


def test_title_mismatch_is_not_claimed():
    # 새 창 하나가 생겼지만 그 창의 탭이 내가 띄운 탭이 아니다
    w, api, hooks = fake_window()
    assert w.launch(URL)
    assert not w.claim("다른 페이지")
    assert not w.claim("")
    w.close()
    assert touched(api, NEW.handle) == [] and hooks.hooks == []


def test_title_changes_late_is_claimed():
    api = FakeApi(appear=(Window(7, "새 탭 - Aside", "aside.exe", 1000, 800, path=EXE),))
    w, _, _ = fake_window(api)
    assert w.launch(URL)
    ticks = {"n": 0}

    def later(seconds):
        ticks["n"] += 1
        if ticks["n"] == 2:
            api.retitle(7, f"{TITLE} - Aside")

    w._sleep = later
    assert w.claim(TITLE)


def test_failure_while_moving_still_closes():
    api = FakeApi()
    api.fail.add("place_topmost")
    w, _, hooks = fake_window(api)
    assert w.launch(URL) and w.claim(TITLE)
    w.close()
    assert api.names()[-1] == "close" and hooks.hooks == []


def test_user_closed_window_is_quiet():
    w, api, hooks = fake_window()
    assert w.launch(URL) and w.claim(TITLE)
    api.gone.add(NEW.handle)
    assert not w.is_open()
    api.calls.clear()
    w.close()
    assert api.names() == ["exists"] and hooks.hooks == []


def test_not_windows_does_nothing(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "linux")
    assert window.system_api() is None
    w = ChallengeWindow()
    assert w.executable() is None and not w.launch(URL) and not w.claim(TITLE)
    w.close()


def test_win32_layer_sends_no_input():
    # 창 층은 키·마우스 입력을 보내지 않는다(닫기는 WM_CLOSE 창 메시지)
    src = Path(window.__file__).with_name("_win32.py").read_text(encoding="utf-8")
    for word in ("SendInput", "keybd_event", "mouse_event", "WM_KEY", "WM_CHAR", "VK_"):
        assert word not in src
    assert "WM_CLOSE" in src


# --- Aside 세션에 이은 것 ---


def session(repl, win, notes, wait_s=6.0):
    clock = iter(range(0, 1000, 2))
    return AsideSession(
        repl, RateLimiter((0, 0)), notes.append, wait_s, lambda: next(clock), window=win
    )


def challenge(url=URL):
    return {**data(page("sciencedirect_challenge")), "url": url}


def article():
    return data(page("sciencedirect_article"))


def front(title=TITLE):
    return {"found": True, "title": title, "active": True, "visible": True, "frames": 1}


def setup(**kw):
    trail = []
    api = FakeApi(trail=trail)
    w, _, hooks = fake_window(api)
    repl = FakeRepl(trail=trail, **kw)
    return repl, w, api, hooks, trail


def test_challenge_passes_in_new_window():
    notes = []
    light = {**article(), "html": ""}
    repl, w, api, hooks, trail = setup(
        open=[challenge(), article()], front=[front()], fpoll=[challenge(), light]
    )
    asked = "https://www.sciencedirect.com/science/article/pii/S0092867418301545/pdfft?md5=EXAMPLE"
    snap = session(repl, w, notes).open(asked)
    assert is_challenge(snap) is None
    assert notes == [NOTICE_POPUP.format(seconds=6)]
    assert notes[0].startswith("마우스 옆에 뜬 작은 Aside 창에서 사람 확인을 눌러 주세요(6초")
    # 앞쪽 탭 열기 → 창 옮기기 → 통과 감지 → 앞쪽 창 닫기 → 뒤쪽 탭으로 다시 열기 → 탭 닫기
    assert trail == [
        "open",
        "mark",
        "win.launch",
        "front",
        "win.show_normal",
        "win.place_topmost",
        "win.rect",
        "win.foreground",
        "show",
        "fpoll",
        "fpoll",
        "win.close",
        "open",
        "close",
    ]
    assert ("launch", EXE, "--new-window", URL) in api.calls  # 확인 화면 주소를 띄운다
    assert repl.calls[2] == ("front", {"url": URL})
    assert repl.calls[-2] == ("open", {"url": asked})  # 같은 호스트면 처음 주소로 다시 연다
    assert hooks.hooks == [] and touched(api, USER.handle) == []


def test_reopen_url_rules():
    start = "https://login.example/account/sso?t=EXAMPLE-ONE-TIME"
    article_url = "https://pub.example/article/1"
    # 같은 호스트에서 확인 화면이 떴으면 연 주소를 다시 연다
    assert aside.reopen_url(article_url, article_url + "?chk=1", article_url) == article_url
    # 일회용 세션 시작 주소를 열다가 출판사에서 떴으면 앞쪽 탭이 닿은 주소로 연다
    assert aside.reopen_url(start, "https://pub.example/sso?x=1", article_url) == article_url
    # 닿은 주소를 모르면 확인 화면이 뜬 주소로 연다
    assert aside.reopen_url(start, article_url, "") == article_url


def test_challenge_after_session_start_reopens_where_it_passed():
    # 세션 시작 주소(일회용)를 열었는데 출판사 논문 주소에서 확인 화면이 떴다
    start = "https://login.example/account/sso?t=EXAMPLE-ONE-TIME"
    landed = "https://www.sciencedirect.com/science/article/pii/S0092867418301545"
    light = {**article(), "html": ""}
    repl, w, api, _, _ = setup(
        open=[challenge(landed), article()], front=[front()], fpoll=[challenge(landed), light]
    )
    snap = session(repl, w, []).open(start)
    assert is_challenge(snap) is None
    assert ("launch", EXE, "--new-window", landed) in api.calls
    again = repl.calls[-2]
    assert again[0] == "open" and again[1]["url"] == light["url"]
    assert "sso?t=" not in again[1]["url"]  # 일회용 주소를 다시 열지 않는다


def test_challenge_timeout_closes_window_and_blocks():
    notes = []
    repl, w, api, hooks, trail = setup(
        open=[challenge()], front=[front()], fpoll=[challenge()] * 10, read=[challenge()]
    )
    snap = session(repl, w, notes).open("https://a.example/x")
    assert is_challenge(snap)
    assert trail[-3:] == ["win.close", "read", "close"]
    assert trail.count("win.close") == 1 and hooks.hooks == []


def closes_on_fpoll(repl, api):
    """첫 fpoll 때 사용자가 띄운 창을 닫은 것으로 한다."""
    orig = repl.call

    def call(op, **args):
        if op == "fpoll":
            api.gone.add(NEW.handle)
        return orig(op, **args)

    repl.call = call


def test_user_closes_window_stops_early():
    repl, w, api, _, trail = setup(
        open=[challenge()], front=[front()], fpoll=[{"gone": True}], read=[challenge()]
    )
    closes_on_fpoll(repl, api)
    snap = session(repl, w, []).open("https://a.example/x")
    assert is_challenge(snap)
    assert repl.ops().count("fpoll") == 1  # 시간이 다 되기 전에 멈춘다
    assert "win.close" not in trail  # 이미 닫혔으니 조용히 넘어간다
    assert repl.ops()[-2:] == ["read", "close"]


def test_window_closed_by_user_detected_by_window_layer():
    # 탭 목록에는 아직 남아 있어도 창이 닫혔으면 멈춘다
    repl, w, api, _, trail = setup(
        open=[challenge()], front=[front()], fpoll=[challenge()] * 10, read=[challenge()]
    )
    closes_on_fpoll(repl, api)
    assert is_challenge(session(repl, w, []).open("https://a.example/x"))
    assert repl.ops().count("fpoll") == 1 and "win.close" not in trail


def test_challenge_error_closes_window():
    repl, w, api, hooks, trail = setup(
        open=[challenge()], front=[front()], fpoll=[BrowserError("탭이 사라짐")]
    )
    with pytest.raises(BrowserError):
        session(repl, w, []).open("https://a.example/x")
    assert "win.close" in trail and hooks.hooks == []
    assert trail[-1] == "close"


def test_challenge_interrupted_closes_window():
    repl, w, api, hooks, trail = setup(
        open=[challenge()], front=[front()], fpoll=[KeyboardInterrupt()]
    )
    with pytest.raises(KeyboardInterrupt):
        session(repl, w, []).open("https://a.example/x")
    assert "win.close" in trail and hooks.hooks == []


def test_no_executable_gives_title_notice():
    notes = []
    trail = []
    api = FakeApi(windows=[Window(1, "글 - Aside", "aside.exe", 1280, 1000)], trail=trail)
    w, _, _ = fake_window(api)
    repl = FakeRepl(open=[challenge()], poll=[challenge()] * 10, read=[challenge()], trail=trail)
    session(repl, w, notes).open("https://a.example/x")
    assert notes == [NOTICE_TAB.format(title=TITLE, seconds=6)]
    assert notes[0].startswith(f"Aside에서 '{TITLE}' 탭을 열어 사람 확인을 눌러 주세요")
    assert not any(t.startswith("win.") for t in trail)  # 창을 띄우거나 옮기지 않는다
    assert "mark" not in trail and "front" not in trail


def test_front_tab_not_found_does_not_move_or_close():
    notes = []
    repl, w, api, _, trail = setup(
        open=[challenge()], front=[{"found": False}], poll=[challenge()] * 10, read=[challenge()]
    )
    session(repl, w, notes).open("https://a.example/x")
    assert notes == [NOTICE_TAB.format(title=TITLE, seconds=6)]
    assert "win.place_topmost" not in trail and "win.close" not in trail
    assert "fpoll" not in trail and "poll" in trail  # 이 부품의 탭을 본다


def test_title_mismatch_watches_tab_without_moving():
    # 새 창의 제목이 탭과 맞지 않으면 남의 창일 수 있어 옮기거나 닫지 않는다
    notes = []
    light = {**article(), "html": ""}
    repl, w, api, _, trail = setup(
        open=[challenge(), article()], front=[front("다른 제목")], fpoll=[light]
    )
    session(repl, w, notes).open("https://a.example/x")
    assert notes == [NOTICE_TAB.format(title="다른 제목", seconds=6)]
    assert "win.place_topmost" not in trail and "win.close" not in trail
    assert repl.ops() == ["open", "mark", "front", "show", "fpoll", "open", "close"]


def test_not_windows_gives_title_notice(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "linux")
    notes = []
    repl = FakeRepl(open=[challenge()], poll=[challenge()] * 10, read=[challenge()])
    session(repl, ChallengeWindow(), notes).open("https://a.example/x")
    assert notes == [NOTICE_TAB.format(title=TITLE, seconds=6)]
    assert "mark" not in repl.ops()


def test_page_code_does_not_click_or_type():
    code = "".join(aside.op_code(op, url=URL) for op in aside._OPS) + aside.INIT_CODE
    for word in ("click", "mouse", "keyboard", "tap(", "check(", "press", "type(", "captcha."):
        assert word not in code
    assert "bringToFront" not in code  # 효과가 없어 쓰지 않는다
    assert "__dgShow" in aside.op_code("show") and "scrollIntoView" in aside.INIT_CODE


# --- 설정 ---


def test_challenge_popup_setting(monkeypatch):
    assert parse_config({}).challenge_popup is True
    assert parse_config({"challenge_popup": False}).challenge_popup is False
    with pytest.raises(Exception, match="challenge_popup"):
        parse_config({"challenge_popup": "no"})
    monkeypatch.setattr(aside, "find_executable", lambda: "C:/aside.exe")
    limiter = RateLimiter((0, 0))
    on = real.pick("auto", limiter)
    off = real.pick("auto", limiter, popup=False)
    assert isinstance(on.window, ChallengeWindow) and off.window is None


def test_helpers():
    hooks = ExitHooks()
    hooks.on(print)
    hooks.off(print)
    assert hooks.hooks == []
    t = Ticks()
    assert t() < t()
