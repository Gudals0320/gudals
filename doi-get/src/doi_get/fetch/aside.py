"""실제 브라우저(Aside)로 출판사 구간을 여는 부품.

창 없는 브라우저를 막는 출판사를 사용자의 브라우저로 연다. Aside의 `aside repl`(LLM을 쓰지 않는
Playwright 꼴 자바스크립트 실행기)을 캠퍼스마다 하나 띄워 두고 한 줄씩 부른다. 쿠키는 사용자의
브라우저 프로필에 남는다. 이 부품이 연 탭만 닫고, 다른 탭·기록·쿠키는 건드리지 않는다.

사람 확인 화면이 뜨면 그 화면을 새 작은 브라우저 창(앞쪽 탭)으로 사용자 앞에 내놓고 넘어갈 때까지
기다리기만 한다. 누르거나 풀지 않는다. 이 부품의 탭(뒤쪽 탭)은 브라우저가 그리지 않아 확인 위젯이
뜨지 않으므로, 넘어가면 앞쪽 창을 닫고 뒤쪽 탭으로 같은 주소를 다시 열어 판정을 잇는다.
"""

from __future__ import annotations

import base64
import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, Protocol
from urllib.parse import urlsplit

from ..judge import PDF_TYPE, is_challenge
from ..redact import redact, redact_url
from .browser import (
    DOWNLOAD,
    MAX_PDF_BYTES,
    BrowserError,
    BrowserUnavailable,
    PageSnapshot,
    PdfProbe,
    too_big,
)
from .ratelimit import RateLimiter
from .window import ChallengeWindow

log = logging.getLogger(__name__)

EXECUTABLE = "aside"
LABEL = "실제 브라우저(Aside)"
WAIT_S = 100.0  # 사람 확인을 기다리는 최대 시간
POLL_MS = 2_000  # 확인 화면이 바뀌었는지 보는 간격
SETTLE_MS = 25_000  # 리디렉션이 멈추기를 기다리는 최대 시간
QUIET_MS = 1_500  # 주소가 이만큼 그대로면 끝난 것으로 본다
CALL_TIMEOUT_S = 130.0  # 한 번 부름에 기다리는 최대 시간(Aside 쪽 제한은 120초)
START_TIMEOUT_S = 30.0
TEXT_LIMIT = 200_000
HTML_LIMIT = 3_000_000
HEAD_BYTES = 1_024  # PDF 확인에 받는 앞부분
CHUNK_BYTES = 1024 * 1024  # PDF 전체를 탭에서 넘겨받는 한 번의 크기(base64로 넘긴다)
MARK = "DOIGET:"
FIND_MS = 15_000  # 띄운 앞쪽 탭을 찾는 최대 시간
# 끝의 \a는 터미널 벨: 사용자가 다른 창에 있어도 알아채게 한다
NOTICE = "Aside 창에서 사람 확인을 눌러 주세요({seconds}초 기다립니다).\a"
# 확인 화면 탭의 제목을 알 때(창을 띄우지 못했을 때)
NOTICE_TAB = "Aside에서 '{title}' 탭을 열어 사람 확인을 눌러 주세요({seconds}초 기다립니다).\a"
# 확인 화면을 마우스 옆 새 작은 창으로 띄웠을 때
NOTICE_POPUP = "마우스 옆에 뜬 작은 Aside 창에서 사람 확인을 눌러 주세요({seconds}초 기다립니다).\a"
TITLE_MAX = 80

# 사람 확인 위젯(보이게 스크롤만 한다)
WIDGET = ", ".join(
    (
        'iframe[src*="challenges.cloudflare.com"]',
        'iframe[src*="turnstile"]',
        'iframe[src*="hcaptcha"]',
        'iframe[src*="recaptcha"]',
        ".cf-turnstile",
        "#turnstile-wrapper",
        "#challenge-stage",
        ".g-recaptcha",
        ".h-captcha",
        "#px-captcha",
        "#captcha",
    )
)

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def find_executable() -> str | None:
    """aside 명령의 경로. 없으면 None. 시험은 이것을 바꿔 실제 브라우저를 끈다."""
    return shutil.which(EXECUTABLE)


def build(
    limiter: RateLimiter,
    notify: Callable[[str], None] | None = None,
    *,
    popup: bool = True,
) -> AsideBrowser | None:
    """aside 명령이 있으면 부품을 만든다(fetch/real.py의 표에 오른다).

    popup이면 사람 확인 화면을 마우스 옆 새 작은 Aside 창으로 띄운다(Windows에서만).
    """
    exe = find_executable()
    if exe is None:
        return None
    window = ChallengeWindow() if popup else None
    return AsideBrowser(limiter, executable=exe, notify=notify, window=window)


class Repl(Protocol):
    """aside repl 하나. call(op, ...)은 그 동작의 결과(dict)를 돌려준다."""

    def call(self, op: str, **args: Any) -> dict[str, Any]: ...

    def close(self) -> None: ...


# --- aside repl에 보내는 자바스크립트(한 줄씩 보내므로 // 주석을 쓰지 않는다) ---

_INIT = r"""
globalThis.__dg = {tab: null, front: null, frontId: null, known: [], chain: []};
globalThis.__dgEsc = (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0");
globalThis.__dgOut = (v) => {
  console.log("DOIGET:" + JSON.stringify(v).replace(/[\u007f-\uffff]/g, __dgEsc));
};
globalThis.__dgRead = async (p, full, textLimit, htmlLimit) => {
  let last = null;
  for (let i = 0; i < 8; i++) {
    try {
      const r = await p.evaluate((a) => {
        const nav = performance.getEntriesByType("navigation")[0];
        const ct = document.contentType || "";
        const isPdf = ct.toLowerCase().startsWith("application/pdf");
        const body = document.body;
        return {
          url: location.href,
          status: nav && nav.responseStatus ? nav.responseStatus : null,
          title: document.title || "",
          content_type: ct,
          text: isPdf || !body ? "" : body.innerText.slice(0, a[1]),
          html: isPdf || !a[0] ? "" : document.documentElement.outerHTML.slice(0, a[2])
        };
      }, [full, textLimit, htmlLimit]);
      r.chain = __dg.chain.slice();
      return r;
    } catch (e) { last = e; await sleep(500); }
  }
  throw last || new Error("read failed");
};
globalThis.__dgSettle = async (p, maxMs, quietMs) => {
  const end = Date.now() + maxMs;
  const track = p === __dg.tab;
  let last = p.url();
  let since = Date.now();
  while (Date.now() < end) {
    await sleep(250);
    const u = p.url();
    if (u !== last) {
      last = u;
      since = Date.now();
      if (track && __dg.chain[__dg.chain.length - 1] !== u) { __dg.chain.push(u); }
      continue;
    }
    if (Date.now() - since < quietMs) { continue; }
    let rs = null;
    try { rs = await p.evaluate(() => document.readyState); }
    catch (e) { since = Date.now(); continue; }
    if (rs !== "loading") { return; }
  }
};
globalThis.__dgDetach = async () => {
  if (__dg.front) { try { await closeTab(__dg.front); } catch (e) {} }
  __dg.front = null;
  __dg.frontId = null;
};
globalThis.__dgClose = async () => {
  await __dgDetach();
  if (__dg.tab) { try { await closeTab(__dg.tab); } catch (e) {} __dg.tab = null; }
};
globalThis.__dgHead = async (n) => __dg.tab.evaluate(async (n) => {
  try {
    const range = {Range: "bytes=0-" + (n - 1)};
    const res = await fetch(location.href, {headers: range, credentials: "include"});
    const reader = res.body.getReader();
    const parts = [];
    let got = 0;
    while (got < n) {
      const step = await reader.read();
      if (step.done) { break; }
      parts.push(step.value);
      got += step.value.length;
    }
    try { await reader.cancel(); } catch (e) {}
    let s = "";
    for (const p of parts) {
      for (let i = 0; i < p.length && s.length < n; i++) { s += String.fromCharCode(p[i]); }
    }
    return {status: res.status, content_type: res.headers.get("content-type"), head: s};
  } catch (e) { return {fetch_error: String(e)}; }
}, n);
globalThis.__dgGrab = async (max, n) => __dg.tab.evaluate(async ([max, n]) => {
  try {
    const res = await fetch(location.href, {credentials: "include", cache: "force-cache"});
    const reader = res.body.getReader();
    const parts = [];
    let got = 0;
    let big = false;
    let head = "";
    while (true) {
      const step = await reader.read();
      if (step.done) { break; }
      const v = step.value;
      for (let i = 0; i < v.length && head.length < n; i++) { head += String.fromCharCode(v[i]); }
      got += v.length;
      if (got > max) { big = true; try { await reader.cancel(); } catch (e) {} break; }
      parts.push(v);
    }
    let buf = null;
    if (!big) {
      buf = new Uint8Array(got);
      let at = 0;
      for (const p of parts) { buf.set(p, at); at += p.length; }
    }
    window.__dgBuf = buf;
    const ent = performance.getEntriesByName(res.url || location.href, "resource").pop();
    return {
      status: res.status, content_type: res.headers.get("content-type"), head: head,
      size: got, too_big: big, cached: ent ? ent.transferSize === 0 : null
    };
  } catch (e) { return {fetch_error: String(e)}; }
}, [max, n]);
globalThis.__dgChunk = async (at, n) => __dg.tab.evaluate(([at, n]) => {
  const b = window.__dgBuf;
  if (!b) { return {missing: true}; }
  const part = b.subarray(at, Math.min(at + n, b.length));
  let s = "";
  for (let i = 0; i < part.length; i += 32768) {
    s += String.fromCharCode.apply(null, part.subarray(i, i + 32768));
  }
  return {data: btoa(s), n: part.length};
}, [at, n]);
globalThis.__dgFind = async (url, ms) => {
  const want = new URL(url);
  const known = new Set(__dg.known.map((t) => t.targetId));
  const oldWin = new Set(__dg.known.map((t) => t.windowId));
  const same = (t) => {
    try { const u = new URL(t.url); return u.host === want.host && u.pathname === want.pathname; }
    catch (e) { return false; }
  };
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const all = await listBrowserTabs();
    const fresh = all.filter((t) => !known.has(t.targetId) && !oldWin.has(t.windowId));
    if (fresh.length > 1) { return null; }
    if (fresh.length === 1 && same(fresh[0])) { return fresh[0]; }
    await sleep(250);
  }
  return null;
};
globalThis.__dgShow = async (p, sel) => p.evaluate(async (sel) => {
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  let el = null;
  for (let i = 0; i < 20; i++) {
    el = document.querySelector(sel);
    if (el && document.querySelectorAll("iframe").length > 0) { break; }
    await wait(500);
  }
  if (el) { el.scrollIntoView({block: "center", inline: "center"}); }
  const b = el ? el.getBoundingClientRect() : null;
  return {
    frames: document.querySelectorAll("iframe").length,
    shown: !!el,
    box: b ? [b.left, b.top, b.width, b.height].map(Math.round) : null,
    view: [innerWidth, innerHeight],
    visible: document.visibilityState === "visible"
  };
}, sel);
__dgOut({ready: true});
"""

_OPS = {
    "open": (
        "__dg.chain = []; await __dgClose(); __dg.tab = await openTab({url}); "
        "if (!__dg.tab || !page) {{ __dg.tab = null; __dgOut({{gone: true}}); return; }} "
        "__dg.chain.push(__dg.tab.url()); await __dgSettle(__dg.tab, {settle}, {quiet}); "
        "__dgOut(await __dgRead(__dg.tab, true, {text}, {html}));"
    ),
    "poll": "await sleep({ms}); __dgOut(await __dgRead(__dg.tab, false, 20000, 0));",
    "read": (
        "await __dgSettle(__dg.tab, {settle}, {quiet}); "
        "__dgOut(await __dgRead(__dg.tab, true, {text}, {html}));"
    ),
    "head": "__dgOut(await __dgHead({bytes}));",
    # 탭 안의 fetch 한 번으로 PDF 전체를 받아 탭에 두고(판정용 앞부분도 준다), chunk로 넘긴다
    "grab": "__dgOut(await __dgGrab({max}, {bytes}));",
    "chunk": "__dgOut(await __dgChunk({at}, {n}));",
    "close": "await __dgClose(); __dgOut({{closed: true}});",
    # 앞쪽 탭: 띄우기 전 탭 목록을 적고(mark), 띄운 뒤 새 창에 생긴 그 주소의 탭을 붙인다(front)
    "mark": (
        "await __dgDetach(); "
        "__dg.known = (await listBrowserTabs()).map((t) => ({{targetId: t.targetId, "
        "windowId: t.windowId}})); __dgOut({{marked: __dg.known.length}});"
    ),
    "front": (
        "const t = await __dgFind({url}, {find}); "
        "if (!t) {{ __dgOut({{found: false}}); return; }} "
        "__dg.frontId = t.targetId; __dg.front = await attachBrowserTab(t.targetId); "
        "await __dgSettle(__dg.front, {settle}, {quiet}); "
        "__dgOut({{found: true, title: await __dg.front.title()}});"
    ),
    # 창을 줄인 뒤 확인 위젯이 보이게 스크롤하고(누르지 않는다) 앞쪽 탭의 상태를 잰다
    "show": (
        "const info = await __dgShow(__dg.front, {widget}); "
        "let kids = null; try {{ kids = __dg.front.frames().length - 1; }} catch (e) {{}} "
        "const now = (await listBrowserTabs()).find((x) => x.targetId === __dg.frontId); "
        "__dgOut({{active: !!(now && now.active), child_frames: kids, ...info}});"
    ),
    "fpoll": (
        "await sleep({ms}); "
        "const alive = __dg.front && (await listBrowserTabs()).some("
        "(x) => x.targetId === __dg.frontId); "
        "if (!alive) {{ __dgOut({{gone: true}}); return; }} "
        "__dgOut(await __dgRead(__dg.front, false, 20000, 0));"
    ),
}

_DEFAULTS = {
    "settle": SETTLE_MS,
    "quiet": QUIET_MS,
    "text": TEXT_LIMIT,
    "html": HTML_LIMIT,
    "ms": POLL_MS,
    "bytes": HEAD_BYTES,
    "max": MAX_PDF_BYTES,
    "n": CHUNK_BYTES,
    "at": 0,
    "widget": WIDGET,
    "find": FIND_MS,
}


def _one_line_js(code: str) -> str:
    return " ".join(line.strip() for line in code.strip().splitlines() if line.strip())


def op_code(op: str, **args: Any) -> str:
    """동작 하나의 자바스크립트 한 줄. 오류는 {error}로 돌려준다."""
    values = {k: json.dumps(v) for k, v in {**_DEFAULTS, **args}.items()}
    body = _OPS[op].format(**values)
    return (
        "await (async () => { try { " + body + " } catch (e) { "
        "__dgOut({error: String((e && e.message) || e)}); } })();"
    )


INIT_CODE = _one_line_js(_INIT)


def _clean(line: str) -> str:
    return _ANSI.sub("", line).rstrip("\r\n")


class AsideRepl:
    """Repl: `aside repl`을 대화형으로 띄워 한 줄씩 보내고 표시 줄(DOIGET:)의 JSON을 읽는다."""

    def __init__(
        self,
        executable: str,
        *,
        popen: Callable[..., Any] = subprocess.Popen,
        timeout: float = CALL_TIMEOUT_S,
    ) -> None:
        self._timeout = timeout
        try:
            self._proc = popen(
                [executable, "repl"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as e:
            raise BrowserUnavailable(f"{LABEL}를 띄우지 못했습니다: {e}") from None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self._closed = False
        try:
            self._send(INIT_CODE, START_TIMEOUT_S)
        except BrowserError as e:
            self.close(kill=True)
            raise BrowserUnavailable(str(e)) from None

    def _read(self) -> None:
        try:
            for raw in self._proc.stdout:
                self._lines.put(raw.decode("utf-8", errors="replace"))
        finally:
            self._lines.put(None)

    def call(self, op: str, **args: Any) -> dict[str, Any]:
        return self._send(op_code(op, **args), self._timeout)

    def _send(self, code: str, timeout: float) -> dict[str, Any]:
        if self._closed:
            raise BrowserError(f"{LABEL}가 이미 닫혔습니다")
        try:
            self._proc.stdin.write((code + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except OSError as e:
            raise BrowserError(f"{LABEL}에 명령을 보내지 못했습니다: {e}") from None
        deadline = time.monotonic() + timeout
        errors: list[str] = []
        while True:
            try:
                raw = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                self.close(kill=True)
                raise BrowserError(f"{LABEL}가 {timeout:.0f}초 안에 답하지 않았습니다") from None
            if raw is None:
                self._closed = True
                raise BrowserError(f"{LABEL}가 끝났습니다{_detail(errors)}")
            line = _clean(raw)
            at = line.find(MARK)
            if at >= 0:
                try:
                    data = json.loads(line[at + len(MARK) :])
                except ValueError:
                    raise BrowserError(f"{LABEL}의 답을 읽지 못했습니다") from None
                if isinstance(data, dict) and "error" in data:
                    raise BrowserError(f"{LABEL}: {redact(str(data['error']))[:300]}")
                if not isinstance(data, dict):
                    raise BrowserError(f"{LABEL}의 답을 읽지 못했습니다")
                return data
            if "Error" in line:
                errors.append(line.strip())
            if line.strip().startswith("[error |"):
                raise BrowserError(f"{LABEL}가 명령을 실행하지 못했습니다{_detail(errors)}")

    def close(self, *, kill: bool = False) -> None:
        if self._closed and not kill:
            return
        self._closed = True
        proc = self._proc
        try:
            if not kill:
                proc.stdin.write(b"exit\n")
                proc.stdin.flush()
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=0 if kill else 10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _detail(errors: list[str]) -> str:
    # Aside 출력에는 계정 같은 값이 섞일 수 있어 오류 줄만 가려서 쓴다
    first = next((e for e in errors if "Error" in e), None)
    return f": {redact(first)[:300]}" if first else ""


class AsideBrowser:
    """BrowserFactory: 캠퍼스마다 aside repl을 하나 띄운다."""

    def __init__(
        self,
        limiter: RateLimiter,
        *,
        executable: str = EXECUTABLE,
        start: Callable[[], Repl] | None = None,
        notify: Callable[[str], None] | None = None,
        wait_s: float = WAIT_S,
        clock: Callable[[], float] = time.monotonic,
        window: ChallengeWindow | None = None,
    ) -> None:
        self.limiter = limiter
        self._start = start if start is not None else (lambda: AsideRepl(executable))
        self._notify = notify if notify is not None else _to_stderr
        self.wait_s = wait_s
        self._clock = clock
        self.window = window  # None이면 창을 옮기지 않는다

    @contextmanager
    def session(self) -> Iterator[AsideSession]:
        log.info("%s를 씁니다", LABEL)
        repl = self._start()
        try:
            yield AsideSession(
                repl, self.limiter, self._notify, self.wait_s, self._clock, window=self.window
            )
        finally:
            repl.close()


def reopen_url(asked: str, landed: str, passed: str) -> str:
    """사람 확인을 넘긴 뒤 이 부품의 탭으로 다시 열 주소.

    확인 화면이 연 주소와 같은 호스트에서 떴으면 연 주소를 다시 연다(PDF 주소, 논문 주소).
    다른 호스트에서 떴으면 연 주소는 일회용 세션 시작 주소다(출판사로 넘어간 뒤에 확인 화면이
    뜬 경우). 다시 쓸 수 없으니 앞쪽 탭이 확인을 넘겨 닿은 주소로 열고, 그것을 모르면 확인
    화면이 뜬 주소로 연다.
    """
    if urlsplit(asked).hostname == urlsplit(landed).hostname:
        return asked
    return passed or landed


def _to_stderr(message: str) -> None:
    # --json 출력(표준 출력)을 더럽히지 않게 표준 오류로 낸다
    print(message, file=sys.stderr, flush=True)


def _snapshot(data: dict[str, Any]) -> PageSnapshot:
    return PageSnapshot(
        url=str(data.get("url") or ""),
        status=data.get("status") if isinstance(data.get("status"), int) else None,
        title=str(data.get("title") or ""),
        html=str(data.get("html") or ""),
        text=str(data.get("text") or "")[:TEXT_LIMIT],
        chain=tuple(str(u) for u in data.get("chain") or ()),
    )


def _is_pdf_type(content_type: Any) -> bool:
    return str(content_type or "").split(";")[0].strip().lower() == PDF_TYPE


class AsideSession:
    """Browser: 주소마다 탭 하나를 열어 읽고 닫는다."""

    def __init__(
        self,
        repl: Repl,
        limiter: RateLimiter,
        notify: Callable[[str], None],
        wait_s: float,
        clock: Callable[[], float],
        *,
        window: ChallengeWindow | None = None,
    ) -> None:
        self._repl = repl
        self._limiter = limiter
        self._notify = notify
        self._wait_s = wait_s
        self._clock = clock
        self._window = window
        self._front = False
        self.front_info: dict[str, Any] = {}  # 마지막 앞쪽 탭을 잰 값(보여 주기·로그용)

    def _open_through_check(self, url: str) -> dict[str, Any]:
        """탭을 열고, 사람 확인 화면이면 넘어갈 때까지 기다린 뒤 읽는다.

        탭이 열리자마자 닫혔으면(주소가 파일 내려받기로 열렸을 때) {"gone": True}를 돌려준다.
        """
        data = self._repl.call("open", url=url)
        if data.get("gone"):
            return data
        phrase = is_challenge(_snapshot(data))
        if phrase is None:
            return data
        log.info("사람 확인 화면('%s'): 사용자를 기다립니다", phrase)
        landed = str(data.get("url") or url)
        try:
            front = self.present_challenge(phrase, landed, str(data.get("title") or ""))
            deadline = self._clock() + self._wait_s
            while self._clock() < deadline:
                light = self._repl.call("fpoll" if front else "poll")
                if front and (light.get("gone") or not self._window_open()):
                    log.info("사람 확인 창이 닫혀 기다리기를 멈춥니다")
                    break
                if is_challenge(_snapshot(light)) is None:
                    log.info("사람 확인 화면이 넘어갔습니다")
                    if not front:
                        return self._repl.call("read")
                    # 통과 쿠키가 프로필에 생겼다. 앞쪽 창이 PDF를 띄우거나 내려받기 전에 곧바로
                    # 닫고, 이 부품의 탭으로 다시 열어 판정을 잇는다
                    self.close_challenge()
                    again = reopen_url(url, landed, str(light.get("url") or ""))
                    return self._repl.call("open", url=again)
            else:
                log.info("%d초 안에 사람 확인 화면이 넘어가지 않았습니다", round(self._wait_s))
        finally:
            # 넘어갔을 때, 시간이 다 됐을 때, 도중에 예외가 났을 때 모두 띄운 창을 닫는다
            self.close_challenge()
        return self._repl.call("read")

    def present_challenge(self, phrase: str, url: str = "", title: str = "") -> bool:
        """ChallengePresenter: 사람 확인 화면을 사용자 앞에 내놓고 표준 오류로 알린다(벨 한 번).

        Windows에서 Aside 실행 파일을 찾으면 확인 화면 주소(url)를 새 Aside 창(앞쪽 탭)으로 띄우고,
        새 창에 그 주소의 탭이 하나 생겼고 창 제목이 그 탭 제목과 맞으면 그 창을 마우스 옆 작은
        창으로 옮긴다. 앞쪽 탭을 찾았으면 True(기다리는 동안 그 탭을 본다).
        창을 띄우지 못하면 확인 화면 탭의 제목을 넣어 알리기만 한다. 누르거나 키를 보내지 않는다.
        닫기는 close_challenge.
        """
        self.front_info = {}
        front = moved = False
        win = self._window
        if win is not None and url and win.executable() is not None:
            try:
                self._repl.call("mark")
                if win.launch(url):
                    found = self._repl.call("front", url=url)
                    if found.get("found"):
                        front = True
                        title = str(found.get("title") or "") or title
                        moved = win.claim(title)
                    else:
                        log.debug("띄운 창에서 확인 화면 탭을 찾지 못했습니다")
            except BrowserError as e:
                log.debug("확인 화면을 새 창으로 띄우지 못했습니다: %s", e)
                front = False
        self._front = front
        title = redact(" ".join(title.split()))[:TITLE_MAX]
        if moved:
            notice = NOTICE_POPUP
        elif title:
            notice = NOTICE_TAB
        else:
            notice = NOTICE
        self._notify(notice.format(seconds=round(self._wait_s), title=title))
        if front:
            self._show_widget()
        return front

    def _show_widget(self) -> None:
        try:
            info = self._repl.call("show")
        except BrowserError as e:
            log.debug("확인 위젯을 보이게 하지 못했습니다: %s", e)
            return
        self.front_info = info
        log.debug(
            # frames는 문서에 보이는 iframe, child_frames는 닫힌 shadow root 안까지 센 하위 프레임
            "앞쪽 탭: 보임 %s, 활성 %s, 화면 %s, iframe %s개(하위 프레임 %s개), 위젯 %s %s",
            info.get("visible"),
            info.get("active"),
            info.get("view"),
            info.get("frames"),
            info.get("child_frames"),
            info.get("shown"),
            info.get("box"),
        )

    def _window_open(self) -> bool:
        # 내 것으로 확인한 창이 없으면(옮기지 못함) 탭으로만 본다
        win = self._window
        return win is None or win.handle is None or win.is_open()

    def close_challenge(self) -> None:
        """띄운 창을 닫는다(내 것으로 확인한 창만, 두 번 불러도 된다). 앞쪽 탭은 다음 open·close
        때 이 repl에서 떼어 낸다."""
        self._front = False
        if self._window is not None:
            self._window.close()

    def _close_tab(self) -> None:
        try:
            self._repl.call("close")
        except BrowserError as e:
            log.debug("탭을 닫지 못했습니다: %s", e)

    def open(self, url: str) -> PageSnapshot:
        log.debug("%s 열기 %s", LABEL, redact_url(url))
        with self._limiter.slot(url):
            try:
                data = self._open_through_check(url)
            except BrowserError as e:
                raise BrowserError(_hide(str(e), url)) from None
            finally:
                self._close_tab()
        if data.get("gone"):
            raise BrowserError(
                f"{LABEL}의 탭이 열리자마자 닫혔습니다(파일 내려받기로 열렸을 수 있습니다): "
                f"{redact_url(url)}"
            )
        snap = _snapshot(data)
        log.debug(
            "%s 끝 %s (HTTP %s, 제목 %r)",
            LABEL,
            redact_url(snap.url),
            snap.status,
            redact(snap.title),
        )
        return snap

    def probe_pdf(self, url: str, *, keep: bool = False) -> PdfProbe:
        """PDF 주소를 탭으로 연다. PDF 문서로 뜨면 그 탭 안에서 앞부분을 받아 본다.

        keep이면 앞부분 대신 그 탭 안의 fetch 한 번으로 전체를 받아(브라우저 캐시에 있으면 그것을
        쓴다) 판정과 저장에 함께 쓴다. 내용은 그 탭에 두었다가 base64 조각으로 넘겨받는다.
        브라우저 밖 요청(Aside의 fetch)은 출판사가 막으므로 쓰지 않고, 파일 내려받기도 쓰지 않는다.
        """
        log.debug("%s PDF 확인 %s", LABEL, redact_url(url))
        body: bytes | None = None
        body_error: str | None = None
        with self._limiter.slot(url):
            try:
                data = self._open_through_check(url)
                head: dict[str, Any] | None = None
                if _is_pdf_type(data.get("content_type")):
                    if keep:
                        head = self._repl.call("grab")
                        body, body_error = self._take_body(head)
                    else:
                        head = self._repl.call("head")
            except BrowserError as e:
                raise BrowserError(_hide(str(e), url)) from None
            finally:
                self._close_tab()
        probe = _probe(data, head, url)
        if keep:
            probe = replace(probe, body=body, body_error=body_error)
        log.debug(
            "%s PDF 확인 끝 %s (HTTP %s, %s, 머리 %r%s)",
            LABEL,
            redact_url(probe.url),
            probe.status,
            probe.content_type,
            probe.head[:5],
            "" if probe.head_read else ", 앞부분을 읽지 못함",
        )
        return probe

    def _take_body(self, got: dict[str, Any]) -> tuple[bytes | None, str | None]:
        """grab으로 탭에 둔 PDF를 조각으로 넘겨받는다. PDF가 아니면 넘겨받지 않는다."""
        if got.get("fetch_error"):
            return None, f"탭 안에서 PDF를 받지 못했습니다({redact(str(got['fetch_error']))[:200]})"
        size = got.get("size")
        if not isinstance(size, int):
            return None, "탭 안에서 받은 PDF의 크기를 알 수 없습니다"
        if got.get("too_big"):
            return None, too_big(size)
        head = str(got.get("head") or "").encode("latin-1", errors="replace")
        if not (_is_pdf_type(got.get("content_type")) and head.lstrip()[:4] == b"%PDF"):
            return None, None  # 판정에서 PDF가 아니라고 본다
        log.debug(
            "%s 탭 안에서 PDF %d바이트를 받았습니다(브라우저 캐시 %s)",
            LABEL,
            size,
            got.get("cached"),
        )
        out = bytearray()
        while len(out) < size:
            part = self._repl.call("chunk", at=len(out), n=CHUNK_BYTES)
            if part.get("missing") or not isinstance(part.get("data"), str):
                return None, "탭에 둔 PDF를 넘겨받지 못했습니다"
            piece = base64.b64decode(part["data"])
            if not piece:
                break
            out += piece
        if len(out) != size:
            return None, f"PDF를 다 넘겨받지 못했습니다({len(out)}/{size}바이트)"
        return bytes(out), None


def _probe(data: dict[str, Any], head: dict[str, Any] | None, asked: str = "") -> PdfProbe:
    if data.get("gone"):
        # 파일 내려받기로 열려 탭이 닫혔다: 내용을 볼 수 없다(브라우저의 내려받기 폴더에 남는다)
        log.warning("PDF 주소가 파일 내려받기로 열렸습니다. 브라우저의 내려받기 폴더를 확인하세요")
        return PdfProbe(url=asked, content_type=DOWNLOAD, head=b"", head_read=False)
    url = str(data.get("url") or "")
    status = data.get("status") if isinstance(data.get("status"), int) else None
    ctype = str(data.get("content_type") or "") or None
    if head is None:
        # PDF 문서가 아니다: 받은 화면의 HTML을 문구로 보게 넘긴다
        raw = str(data.get("html") or "")
        if not raw:
            raw = f"<title>{data.get('title') or ''}</title>{data.get('text') or ''}"
        return PdfProbe(
            url=url,
            status=status,
            content_type=ctype or "text/html",
            head=raw.encode("utf-8")[: 64 * 1024],
        )
    text = head.get("head")
    if isinstance(text, str) and text:
        return PdfProbe(
            url=url,
            status=status if status is not None else head.get("status"),
            content_type=str(head.get("content_type") or ctype or ""),
            head=text.encode("latin-1", errors="replace"),
        )
    log.debug("탭 안에서 PDF 앞부분을 받지 못했습니다: %s", redact(str(head.get("fetch_error"))))
    return PdfProbe(url=url, status=status, content_type=ctype, head=b"", head_read=False)


def _hide(message: str, url: str) -> str:
    """오류 글에 연 주소(일회용 값)가 들어 있으면 가린다."""
    return redact(message.replace(url, redact_url(url)))
