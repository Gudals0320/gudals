"""arXiv ID 찾기와 arXiv HTML/PDF 받기(캐시, 요청 사이 3초)."""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from pathlib import Path

NEW_ID = r"\d{4}\.\d{4,5}(?:v\d+)?"
OLD_ID = r"[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?"
ANY_ID = f"(?:{NEW_ID}|{OLD_ID})"
USER_AGENT = "paperparse/0.1"


def parse_id(text: str) -> str | None:
    """'arXiv:1512.03385v1', '1512.03385', 'https://arxiv.org/abs/…' 꼴에서 ID를 꺼낸다."""
    text = text.strip()
    m = re.search(r"arxiv\.org/(?:abs|pdf|html)/(" + ANY_ID + r")", text, re.I)
    if m:
        return m.group(1)
    m = re.fullmatch(r"(?:arxiv:)?(" + ANY_ID + r")", text, re.I)
    return m.group(1) if m else None


def id_from_pdf(pdf: Path) -> str | None:
    """파일 이름이 ID이거나, 첫 쪽에 arXiv 옆면 도장('arXiv:… [cs.CV] …')이 있으면 그 ID."""
    m = re.fullmatch(NEW_ID, pdf.stem)
    if m:
        return pdf.stem
    try:
        import pymupdf

        with pymupdf.open(pdf) as doc:
            first = doc[0].get_text() if doc.page_count else ""
    except Exception:
        return None
    m = re.search(r"arXiv:\s*(" + ANY_ID + r")\s*\[[A-Za-z.\-]+\]", first)
    return m.group(1) if m else None


class Client:
    def __init__(self, cache: Path, delay: float = 3.0):
        self.cache = cache
        self.delay = delay
        self._last = 0.0

    def _get(self, url: str, max_bytes: int = 200 * 1024 * 1024) -> bytes | None:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        if len(data) > max_bytes:
            raise ValueError(f"받은 파일이 너무 크다(>{max_bytes // 2**20}MB): {url}")
        return data

    def html(self, arxiv_id: str) -> str | None:
        path = self.cache / "arxiv" / (arxiv_id.replace("/", "_") + ".html")
        if path.exists():
            text = path.read_text(encoding="utf-8")
        else:
            data = self._get(f"https://arxiv.org/html/{arxiv_id}")
            if data is None:
                return None
            text = data.decode("utf-8", "replace")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return text if "ltx_document" in text else None

    def pdf(self, arxiv_id: str) -> Path | None:
        path = self.cache / "arxiv" / (arxiv_id.replace("/", "_") + ".pdf")
        if not path.exists():
            data = self._get(f"https://arxiv.org/pdf/{arxiv_id}")
            if not data or not data.startswith(b"%PDF"):
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return path

    def eprint(self, arxiv_id: str) -> Path | None:
        """arXiv e-print(저자가 올린 LaTeX 원본 묶음, 보통 tar.gz). 캐시 <cache>/arxiv/<id>.src. PDF만 있으면 None.
        받은 묶음은 풀지 않는다(texsource.unpack이 안전하게 푼다)."""
        path = self.cache / "arxiv" / (arxiv_id.replace("/", "_") + ".src")
        if not path.exists():
            data = self._get(f"https://arxiv.org/e-print/{arxiv_id}")
            if not data:
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        with open(path, "rb") as fh:
            head = fh.read(8)
        return None if head.startswith(b"%PDF") else path
