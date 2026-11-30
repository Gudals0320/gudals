"""가짜 창 층: WindowApi 호출을 차례로 남긴다. launch가 새 창을 하나 띄운다."""

from doi_get.fetch.window import ChallengeWindow, Window

AREA = (0, 0, 1920, 1040)  # 작업 영역(작업 표시줄 아래는 뺀다)
EXE = "X:/Aside/Application/Aside.exe"  # 예시 경로(실제 경로가 아니다)
USER = Window(1, "다른 글 - Aside", "aside.exe", 1280, 1000, path=EXE)  # 사용자의 창
NEW = Window(7, "잠시만 기다리십시오… - Aside", "aside.exe", 1000, 800, path=EXE)  # 띄운 창


class FakeApi:
    def __init__(
        self,
        windows=None,
        *,
        cursor=(960, 500),
        area=AREA,
        scale=1.0,
        min_width=0,
        appear=(NEW,),
        trail=None,
    ):
        self.wins = list(windows) if windows is not None else [USER]
        self.calls = []
        self.cursor_at = cursor
        self.area = area
        self.factor = scale
        self.min_width = min_width  # 창이 이보다 좁아지지 않는다
        self.appear = list(appear)  # launch 때 새로 생기는 창들
        self.placed = {}
        self.gone = set()
        self.fail = set()  # 이 이름의 호출은 예외를 던진다
        self.trail = trail  # repl과 함께 쓰는 호출 기록

    def _rec(self, name, *args):
        self.calls.append((name, *args))
        if self.trail is not None and name not in ("windows", "exists", "cursor", "work_area"):
            self.trail.append(f"win.{name}")
        if name in self.fail:
            raise OSError(name)

    def names(self):
        return [c[0] for c in self.calls]

    def launch(self, args):
        self._rec("launch", *args)
        self.wins.extend(self.appear)

    def retitle(self, handle, title):
        self.wins = [
            Window(w.handle, title, w.exe, w.width, w.height, w.path) if w.handle == handle else w
            for w in self.wins
        ]

    def windows(self):
        self._rec("windows")
        return [w for w in self.wins if w.handle not in self.gone]

    def show_normal(self, handle):
        self._rec("show_normal", handle)

    def place_topmost(self, handle, left, top, width, height):
        self._rec("place_topmost", handle, left, top, width, height)
        self.placed[handle] = (left, top, left + max(width, self.min_width), top + height)

    def move(self, handle, left, top):
        self._rec("move", handle, left, top)
        r = self.placed[handle]
        self.placed[handle] = (left, top, left + r[2] - r[0], top + r[3] - r[1])

    def foreground(self, handle):
        self._rec("foreground", handle)

    def cursor(self):
        self._rec("cursor")
        return self.cursor_at

    def work_area(self, x, y):
        self._rec("work_area", x, y)
        return self.area

    def rect(self, handle):
        self._rec("rect", handle)
        return self.placed[handle]

    def scale(self, handle):
        return self.factor

    def exists(self, handle):
        self._rec("exists", handle)
        return handle not in self.gone

    def close(self, handle):
        self._rec("close", handle)
        self.gone.add(handle)


class ExitHooks:
    """atexit 대신: 건 것과 푼 것을 남긴다."""

    def __init__(self):
        self.hooks = []

    def on(self, fn):
        self.hooks.append(fn)

    def off(self, fn):
        self.hooks = [h for h in self.hooks if h != fn]


class Ticks:
    """부를 때마다 1초씩 가는 시계."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 1.0
        return self.now


def fake_window(api=None, hooks=None):
    api = api if api is not None else FakeApi()
    hooks = hooks if hooks is not None else ExitHooks()
    w = ChallengeWindow(
        api,
        launch=api.launch,
        sleep=lambda s: None,
        clock=Ticks(),
        on_exit=hooks.on,
        off_exit=hooks.off,
    )
    return w, api, hooks
