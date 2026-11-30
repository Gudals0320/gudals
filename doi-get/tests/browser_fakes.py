import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from doi_get.fetch.browser import PageSnapshot, PdfProbe
from doi_get.judge import is_pdf

PAGES = Path(__file__).parent / "fixtures" / "pages"

START = "https://login.openathens.net/account/sso"
REDIRECTOR = "https://go.openathens.net/redirector/"


def page(name):
    meta = json.loads((PAGES / f"{name}.json").read_text(encoding="utf-8"))
    html = (PAGES / f"{name}.html").read_text(encoding="utf-8")
    return PageSnapshot(
        url=meta["url"],
        status=meta["status"],
        title=meta["title"],
        html=html,
        text=meta["text"],
        chain=tuple(meta["chain"]),
    )


def probe(name):
    meta = json.loads((PAGES / f"{name}.json").read_text(encoding="utf-8"))
    return PdfProbe(
        url=meta["url"],
        status=meta["status"],
        content_type=meta["content_type"],
        head=meta["head"].encode("latin-1"),
    )


class FakeSession:
    """캠퍼스 하나의 각본: start(세션 시작 주소의 끝 화면), article(redirector의 끝 화면), pdf."""

    def __init__(self, start, article=None, pdf=None):
        self.start = start if isinstance(start, list) else [start]
        self.article = article if isinstance(article, list) else [article]
        self.pdf = pdf
        self.opened = []
        self.probed = []

    def _take(self, items):
        item = items.pop(0) if len(items) > 1 else items[0]
        if item is None:
            raise AssertionError("각본에 없는 열기")
        return item

    def open(self, url):
        self.opened.append(url)
        if url.startswith(START):
            return self._take(self.start)
        if url.startswith(REDIRECTOR):
            return self._take(self.article)
        raise AssertionError(f"모르는 주소: {url}")

    def probe_pdf(self, url, *, keep=False):
        self.probed.append(url)
        self.kept = keep
        if self.pdf is None:
            raise AssertionError("각본에 없는 PDF 확인")
        if keep and is_pdf(self.pdf) and self.pdf.body is None:
            # 예시 응답은 앞부분뿐이다: 그것을 PDF 전체로 친다(몇 바이트짜리 가짜 PDF)
            return replace(self.pdf, body=self.pdf.head)
        return self.pdf


class FakeBrowser:
    """BrowserFactory: session()마다 각본을 차례로 하나씩 쓴다."""

    def __init__(self, *sessions):
        self.sessions = list(sessions)
        self.used = []

    @contextmanager
    def session(self):
        if not self.sessions:
            raise AssertionError("각본보다 많은 캠퍼스 시도")
        s = self.sessions.pop(0)
        self.used.append(s)
        yield s
