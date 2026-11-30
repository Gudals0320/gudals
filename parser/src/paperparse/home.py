"""앱 데이터 홈. 환경 변수 PAPERPARSE_HOME, 없으면 <저장소>/library.

<home>/uploads/        올린 파일(작업마다 하위 폴더)
<home>/docs/<doc_id>/  출력기 결과(paper.md, document.json, …)와 source/(원문 PDF, MinerU zip)
<home>/jobs/<job_id>/  작업 중간 폴더(끝나면 지운다, 실패하면 남긴다)
<home>/cache/          arXiv 내려받기 캐시
<home>/paperparse.sqlite  작업·문서·설정
<home>/gpu.lock        MinerU(GPU)를 한 프로세스만 돌리게 하는 잠금 파일(서버와 CLI가 함께 쓴다)
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def home() -> Path:
    env = os.environ.get("PAPERPARSE_HOME")
    return Path(env).expanduser().resolve() if env else REPO / "library"
