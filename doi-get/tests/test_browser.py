"""브라우저 부품: 실제 브라우저를 띄우지 않고 설치 안내만 본다."""

import sys

import pytest

from doi_get.fetch import browser as br
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.pipeline import StageVerdict
from doi_get.verdict import Code


class _Error(Exception):
    pass


def fake_playwright(monkeypatch, message):
    import playwright.sync_api as api

    class Chromium:
        def launch(self, **kw):
            raise api.Error(message)

    class PW:
        chromium = Chromium()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(api, "sync_playwright", lambda: PW())


def test_missing_browser_hint(monkeypatch):
    fake_playwright(
        monkeypatch,
        "BrowserType.launch: Executable doesn't exist at C:\\x\\chrome.exe\n"
        "Looks like Playwright was just installed. Please run: playwright install",
    )
    with pytest.raises(StageVerdict) as e:
        with br.PlaywrightBrowser(RateLimiter((0, 0))).session():
            pass
    assert e.value.code is Code.ERROR
    assert "Chromium" in e.value.reason
    # pipx·uv tool로 깔면 playwright 명령이 PATH에 없다: doi-get이 도는 파이썬을 직접 부르게 한다
    assert f"{sys.executable} -m playwright install chromium" in e.value.reason


@pytest.mark.parametrize(
    ("python", "platform", "expected"),
    [
        (
            r"C:\Users\kim\AppData\Roaming\uv\tools\doi-get\Scripts\python.exe",
            "win32",
            r"C:\Users\kim\AppData\Roaming\uv\tools\doi-get\Scripts\python.exe"
            " -m playwright install chromium",
        ),
        (
            r"C:\Users\Kim Lee\pipx\venvs\doi-get\Scripts\python.exe",
            "win32",
            r'"C:\Users\Kim Lee\pipx\venvs\doi-get\Scripts\python.exe"'
            " -m playwright install chromium",
        ),
        (
            "/home/kim/.local/share/uv/tools/doi-get/bin/python",
            "linux",
            "/home/kim/.local/share/uv/tools/doi-get/bin/python -m playwright install chromium",
        ),
        (
            "/Users/Kim Lee/.local/pipx/venvs/doi-get/bin/python",
            "darwin",
            "'/Users/Kim Lee/.local/pipx/venvs/doi-get/bin/python' -m playwright install chromium",
        ),
    ],
)
def test_install_command(python, platform, expected):
    assert br.install_command(python, platform) == expected


def test_other_launch_error(monkeypatch):
    fake_playwright(monkeypatch, "launch failed: something\ncall log: ...")
    with pytest.raises(br.BrowserError, match="something"):
        with br.PlaywrightBrowser(RateLimiter((0, 0))).session():
            pass


def test_one_line_redacts(monkeypatch):
    from doi_get.redact import register_secret

    register_secret("https://login.openathens.net/account/sso?t=abc")
    text = br._one_line(_Error("goto: https://login.openathens.net/account/sso?t=abc\nmore"))
    assert "t=abc" not in text and "more" not in text
