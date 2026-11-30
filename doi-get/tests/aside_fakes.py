"""가짜 Aside: AsideSession이 부르는 동작(open, poll, read, head, mark, front, show, fpoll,
close)에 답한다."""

import base64
import json

from browser_fakes import PAGES

from doi_get.fetch.aside import AsideBrowser
from doi_get.fetch.browser import PageSnapshot


def data(snap: PageSnapshot, content_type="text/html"):
    """스냅샷을 aside repl이 돌려주는 꼴(dict)로."""
    return {
        "url": snap.url,
        "status": snap.status,
        "title": snap.title,
        "content_type": content_type,
        "text": snap.text,
        "html": snap.html,
        "chain": list(snap.chain),
    }


def pdf_tab(name):
    """PDF 확인 예시(<이름>.json)를 PDF 문서로 뜬 탭과 그 탭 안에서 받은 앞부분으로."""
    meta = json.loads((PAGES / f"{name}.json").read_text(encoding="utf-8"))
    tab = {
        "url": meta["url"],
        "status": meta["status"],
        "title": "",
        "content_type": meta["content_type"],
        "text": "",
        "html": "",
        "chain": [meta["url"]],
    }
    head = {"status": 206, "content_type": meta["content_type"], "head": meta["head"]}
    return tab, head


class FakeRepl:
    """동작마다 답을 차례로 꺼낸다. 답이 예외면 던진다. 부른 동작을 남긴다."""

    def __init__(
        self, *, open=(), poll=(), read=(), head=(), front=(), fpoll=(), trail=None, on_front=None
    ):
        self.queues = {
            "open": list(open),
            "poll": list(poll),
            "read": list(read),
            "head": list(head),
            "front": list(front),
            "fpoll": list(fpoll),
        }
        self.calls = []
        self.grabbed = {}
        self.closed = False
        self.trail = trail  # 창 층과 함께 쓰는 호출 기록
        self.on_front = on_front  # front에 답하기 전에 부른다(새 창 제목 바꾸기 등)

    def call(self, op, **args):
        self.calls.append((op, args))
        if self.trail is not None:
            self.trail.append(op)
        if op == "close":
            return {"closed": True}
        if op == "mark":
            return {"marked": 3}
        if op == "show":
            return {"active": True, "visible": True, "frames": 1, "shown": True}
        if op == "front" and self.on_front is not None:
            self.on_front()
        if op == "chunk":
            data = self.grabbed.get("head", "").encode("latin-1")
            part = data[args["at"] : args["at"] + args["n"]]
            return {"data": base64.b64encode(part).decode("ascii"), "n": len(part)}
        if op == "grab":
            # 전체 받기는 앞부분 각본(head)을 그대로 전체로 친다
            item = self.queues["head"].pop(0) if self.queues["head"] else None
            if item is None:
                raise AssertionError("각본에 없는 grab")
            if isinstance(item, BaseException):
                raise item
            if "head" in item and "size" not in item:
                item = {**item, "size": len(item["head"].encode("latin-1")), "too_big": False}
            self.grabbed = item
            return item
        queue = self.queues[op]
        if not queue:
            raise AssertionError(f"각본에 없는 {op}")
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def ops(self):
        return [op for op, _ in self.calls]

    def close(self):
        self.closed = True


class Clock:
    """부를 때마다 step초씩 가는 시계."""

    def __init__(self, step=2.0):
        self.now = 0.0
        self.step = step

    def __call__(self):
        self.now += self.step
        return self.now


def aside_factory(*repls, notify=None, wait_s=10.0, used=None, window=None):
    """cli.build_stages(real_browser=...)에 넣을 함수: session()마다 repl을 하나씩 쓴다."""
    queue = list(repls)

    def start():
        if not queue:
            raise AssertionError("각본보다 많은 실제 브라우저 시도")
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        if used is not None:
            used.append(r)
        return r

    def make(limiter):
        return AsideBrowser(
            limiter, start=start, notify=notify, wait_s=wait_s, clock=Clock(), window=window
        )

    return make
