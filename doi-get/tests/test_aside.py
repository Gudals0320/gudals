"""실제 브라우저(Aside) 부품: aside repl 줄 읽기, 고르기, 설정, 출판사 규칙."""

import logging
import queue

import pytest
from aside_fakes import FakeRepl, data
from browser_fakes import page

from doi_get import publishers
from doi_get.config import ConfigError, fallback_browsers, parse_config
from doi_get.fetch import aside, real
from doi_get.fetch.aside import INIT_CODE, MARK, AsideRepl, AsideSession, op_code
from doi_get.fetch.browser import BrowserError, BrowserUnavailable, PageSnapshot
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.judge import is_challenge, is_pdf
from doi_get.locate import find_pdf_url
from doi_get.publishers import COMMON, elsevier, tandf, wiley

# --- 보내는 자바스크립트 ---


def test_code_is_one_line():
    assert "\n" not in INIT_CODE and "\n" not in op_code("open", url="https://a/?t=1")
    code = op_code("open", url='https://a/"x')
    assert 'openTab("https://a/\\"x")' in code  # 주소는 JSON 문자열로 넣는다
    assert "catch (e)" in code and "__dgOut({error:" in code


def test_no_clicking_code():
    # 사람 확인을 코드로 누르지 않는다
    all_code = INIT_CODE + "".join(op_code(op, url="https://a/") for op in aside._OPS)
    for word in ("click", "mouse", "keyboard", "tap(", "check("):
        assert word not in all_code
    assert "bringToFront" not in all_code


# --- aside repl 줄 읽기 ---


class FakeProc:
    """aside repl 프로세스 흉내: 한 줄 받을 때마다 각본의 줄들을 내놓는다."""

    def __init__(self, replies, banner=("account: u0 (someone@example.com)",)):
        self.q = queue.Queue()
        self.replies = list(replies)
        self.written = []
        self.stdin = self
        self.stdout = iter(self.q.get, None)
        for line in banner:
            self.q.put(f"\x1b[2m{line}\x1b[0m\n".encode())

    def write(self, b):
        self.written.append(b)
        if b == b"exit\n":
            return
        lines = self.replies.pop(0) if self.replies else None
        if lines is None:
            self.q.put(None)
            return
        for line in lines:
            self.q.put(line.encode("utf-8") + b"\n")

    def flush(self):
        pass

    def close(self):
        self.q.put(None)

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


READY = [
    f"\x1b[32mrepl\x1b[0m \x1b[33m>\x1b[0m {MARK}" + '{"ready":true}',
    "\x1b[2m[ok | 3ms]\x1b[0m",
]


def repl_with(*replies):
    proc = FakeProc([READY, *replies])
    return AsideRepl("aside", popen=lambda *a, **k: proc, timeout=5), proc


def test_repl_reads_marked_line():
    r, proc = repl_with([f"{MARK}" + '{"url":"https://x/","title":"\\uc81c\\ubaa9"}', "[ok | 1ms]"])
    assert r.call("poll") == {"url": "https://x/", "title": "제목"}
    assert proc.written[0].decode().startswith("globalThis.__dg")
    r.close()
    assert proc.written[-1] == b"exit\n"


def test_repl_error_reply():
    r, _ = repl_with([f"{MARK}" + '{"error":"page is null"}'])
    with pytest.raises(BrowserError, match="page is null"):
        r.call("read")


def test_repl_syntax_error_hides_banner():
    r, _ = repl_with(
        ["\x1b[31mSyntaxError: Unexpected token\x1b[0m", "\x1b[31m[error | 1ms]\x1b[0m"]
    )
    with pytest.raises(BrowserError) as e:
        r.call("read")
    assert "SyntaxError" in str(e.value) and "someone@example.com" not in str(e.value)


def test_repl_ended():
    r, _ = repl_with(None)
    with pytest.raises(BrowserError, match="끝났습니다"):
        r.call("read")


def test_repl_start_failures_are_unavailable():
    def boom(*a, **k):
        raise FileNotFoundError("aside")

    with pytest.raises(BrowserUnavailable):
        AsideRepl("aside", popen=boom)
    proc = FakeProc([["Error: not signed in", "[error | 1ms]"]])
    with pytest.raises(BrowserUnavailable):
        AsideRepl("aside", popen=lambda *a, **k: proc)


# --- 세션 ---


def session(repl, notes=None, wait_s=10.0):
    clock = iter(range(0, 1000, 2))
    return AsideSession(
        repl,
        RateLimiter((0, 0)),
        (notes.append if notes is not None else lambda m: None),
        wait_s,
        lambda: next(clock),
    )


def test_open_without_challenge_does_not_notify():
    notes = []
    repl = FakeRepl(open=[data(page("sciencedirect_article"))])
    snap = session(repl, notes).open("https://a.example/x")
    assert snap.title.startswith("Identifying Medical Diagnoses")
    assert notes == [] and repl.ops() == ["open", "close"]


def test_challenge_presented_once():
    notes = []
    ch = data(page("sciencedirect_challenge"))
    repl = FakeRepl(open=[ch], poll=[ch] * 10, read=[ch])
    snap = session(repl, notes, wait_s=6).open("https://a.example/x")
    assert is_challenge(snap)
    assert len(notes) == 1 and notes[0].endswith("\a")
    assert "front" not in repl.ops()  # 창 없이(window=None) 쓰면 새 창을 띄우지 않는다
    assert repl.ops()[-2:] == ["read", "close"]


def test_error_closes_tab_and_hides_one_time_value():
    url = "https://login.openathens.net/account/sso?t=SECRET-ONE-TIME"
    repl = FakeRepl(open=[BrowserError(f"failed {url}")])
    with pytest.raises(BrowserError) as e:
        session(repl).open(url)
    assert "SECRET-ONE-TIME" not in str(e.value)
    assert repl.ops() == ["open", "close"]


def test_probe_reads_head_in_tab():
    tab = {"url": "https://p.example/a.pdf", "status": 200, "content_type": "application/pdf"}
    repl = FakeRepl(
        open=[tab],
        head=[{"status": 206, "content_type": "application/pdf", "head": "%PDF-1.7\n%\x81"}],
    )
    probe = session(repl).probe_pdf("https://p.example/a.pdf")
    assert is_pdf(probe) and probe.head.startswith(b"%PDF-1.7") and probe.head_read


def test_probe_html_page_keeps_html():
    repl = FakeRepl(open=[data(page("nature_paywall"))])
    probe = session(repl).probe_pdf("https://www.nature.com/x.pdf")
    assert not is_pdf(probe) and probe.content_type == "text/html"
    assert b"<" in probe.head
    assert repl.ops() == ["open", "close"]


# --- 고르기와 설정 ---


def test_pick(monkeypatch, caplog):
    limiter = RateLimiter((0, 0))
    assert real.pick("none", limiter) is None
    assert real.pick("auto", limiter) is None  # conftest: aside 명령 없음
    with caplog.at_level(logging.WARNING):
        assert real.pick("aside", limiter) is None
    assert "찾지 못했습니다" in caplog.text
    monkeypatch.setattr(aside, "find_executable", lambda: "C:/aside.exe")
    assert isinstance(real.pick("auto", limiter), aside.AsideBrowser)
    assert real.pick("none", limiter) is None


def test_fallback_browser_setting():
    assert fallback_browsers() == ("auto", "aside", "none")
    assert parse_config({}).fallback_browser == "auto"
    assert parse_config({"fallback_browser": "none"}).fallback_browser == "none"
    with pytest.raises(ConfigError, match="fallback_browser: .*받은 값"):
        parse_config({"fallback_browser": "chrome"})


# --- 문구와 출판사 규칙 ---


def test_challenge_phrases_collected_in_common():
    assert "잠시만 기다리십시오" in COMMON.challenge
    assert "performing security verification" in COMMON.challenge
    for name in ("Wiley", "ACS", "Taylor & Francis"):
        pub = next(p for p in publishers.all_publishers() if p.name == name)
        assert pub.phrases.challenge == () and pub.blocks_automation
    blockers = {p.name for p in publishers.all_publishers() if p.blocks_automation}
    assert blockers == {"Elsevier", "IEEE", "Wiley", "ACS", "Taylor & Francis"}


def test_hard_block_is_not_a_challenge():
    # 기다려도 안 넘어가는 차단 화면(IEEE 418)은 기다리지 않는다
    assert is_challenge(page("ieee_blocked")) is None
    assert is_challenge(page("sciencedirect_blocked")) is None
    assert is_challenge(page("sciencedirect_challenge"))


def test_elsevier_picks_this_papers_pdfft():
    snap = page("sciencedirect_article")
    # 추천 논문의 pdfft가 앞에 있어도 이 논문 PII가 든 href를 고른다
    links = snap.html.split("<a ")
    shuffled = PageSnapshot(url=snap.url, html="<a ".join([links[0], *reversed(links[1:])]))
    for s in (snap, shuffled):
        got = elsevier.pdf_url(s)
        assert got.startswith(f"{snap.url}/pdfft?md5=EXAMPLEMD5&pid=")


def test_wiley_citation_pdf_url_is_fixed():
    snap = page("wiley_article")
    assert (
        find_pdf_url(snap) == "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/anie.201915233"
    )
    assert wiley.fix_pdf_url("https://onlinelibrary.wiley.com/doi/pdfdirect/10.1/x", snap) is None


def test_tandf_rule_does_not_force_download():
    snap = PageSnapshot(url="https://www.tandfonline.com/doi/full/10.1080/01621459.2020.1759990")
    assert "download" not in tandf.pdf_url(snap)
