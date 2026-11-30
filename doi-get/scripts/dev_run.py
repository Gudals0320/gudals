"""개발용 실행. 패키지에 싣지 않는다.

secret-run이 준 HYU_SSO_ID·HYU_SSO_PASSWORD를 도구가 읽는 DOIGET_HYU_ID·DOIGET_HYU_PASSWORD로
옮긴 뒤 doi_get.cli.main(인자)을 부른다.

    secret-run doi-get -- uv run python scripts/dev_run.py login --check

--dump <폴더>를 주면 브라우저가 연 페이지 스냅샷과 PDF 확인 결과를 그 폴더(리포 밖)에 남긴다.
예시 응답을 만들 때 쓰고, 남긴 파일에서 개인 값을 지운 뒤 줄여서 tests/fixtures/pages/에 둔다.
"""

from __future__ import annotations

import os
import sys

MOVES = (("HYU_SSO_ID", "DOIGET_HYU_ID"), ("HYU_SSO_PASSWORD", "DOIGET_HYU_PASSWORD"))


def _dump_to(folder: str) -> None:
    import json
    from pathlib import Path

    from doi_get.fetch import aside, browser
    from doi_get.redact import redact, redact_url

    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    count = [0]

    def name(kind: str) -> Path:
        count[0] += 1
        return out / f"{count[0]:02d}-{kind}"

    for session in (browser._PlaywrightSession, aside.AsideSession):
        _patch(session, name, redact, redact_url, json)


def _patch(session, name, redact, redact_url, json) -> None:  # type: ignore[no-untyped-def]
    real_open, real_probe = session.open, session.probe_pdf

    def open_(self, url):  # type: ignore[no-untyped-def]
        snap = real_open(self, url)
        base = name("page")
        meta = {
            "url": redact_url(snap.url),
            "status": snap.status,
            "title": redact(snap.title),
            "chain": [redact_url(u) for u in snap.chain],
            "text": redact(snap.text),
        }
        text = json.dumps(meta, ensure_ascii=False, indent=2)
        base.with_suffix(".json").write_text(text, "utf-8")
        base.with_suffix(".html").write_text(redact(snap.html), "utf-8")
        return snap

    def probe(self, url, **kw):  # type: ignore[no-untyped-def]
        res = real_probe(self, url, **kw)
        meta = {
            "url": redact_url(res.url),
            "status": res.status,
            "content_type": res.content_type,
            "head": res.head[:16].decode("latin-1"),
            "head_bytes": len(res.head),
            "head_read": res.head_read,
        }
        name("pdf").with_suffix(".json").write_text(json.dumps(meta, indent=2), "utf-8")
        return res

    session.open, session.probe_pdf = open_, probe


def main(argv: list[str]) -> int:
    if "--dump" in argv:
        i = argv.index("--dump")
        _dump_to(argv[i + 1])
        del argv[i : i + 2]
    for src, dst in MOVES:
        value = os.environ.pop(src, None)
        if value:
            os.environ[dst] = value
    from doi_get.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
