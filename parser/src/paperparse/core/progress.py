"""진행 알림. 콜백은 JSON으로 옮길 수 있는 사전 하나를 받는다.

{"stage": str, "message": str, "level": "info"|"debug"|"warning", "doc": slug|None,
 "current": int|None, "total": int|None, "data": {...}}

stage: plan(입력 풀기) · arxiv(arXiv HTML) · mineru(MinerU 일괄 처리) · import · process(처리기, data.processor) ·
       export(출력기, data.exporter) · done(문서 하나 끝, data.result) · failed(문서 하나 실패, data.error) · finish(전체 끝)
current/total: 문서 번호/전체 문서 수, 또는 처리기 안의 쪽 번호/쪽 수.
level info의 message는 지금 CLI가 찍는 글과 같다. debug는 앱 진행 막대용.
"""
from __future__ import annotations

from typing import Any, Callable

from .document import jsonable

STAGES = ("plan", "arxiv", "mineru", "import", "process", "export", "done", "failed", "finish")
ProgressFn = Callable[[dict], None]


def event(stage: str, message: str = "", *, doc: str | None = None, current: int | None = None,
          total: int | None = None, level: str = "info", **data: Any) -> dict:
    ev = {"stage": stage, "message": message, "level": level, "doc": doc, "current": current, "total": total}
    if data:
        ev["data"] = jsonable(data)
    return ev


class Reporter:
    """콜백 감싸개. 콜백이 없으면 아무것도 하지 않는다."""

    def __init__(self, callback: ProgressFn | None = None):
        self.callback = callback

    def __call__(self, stage: str, message: str = "", **kw: Any) -> None:
        if self.callback is not None:
            self.callback(event(stage, message, **kw))
