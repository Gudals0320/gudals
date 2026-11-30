"""PDF 저장: 저장 자리 정하기, 파일 이름 짓기, 반쪽 파일이 남지 않게 쓰기.

자리 순서: 명령줄 -o > 설정 download_dir > OS의 다운로드 폴더.
이름은 논문 제목(없으면 DOI)으로 짓는다. 이름 규칙은 file_stem 하나에 모은다.
이미 있는 파일은 덮어쓰지 않는다: -o로 준 파일이 있으면 저장하지 않고, 자동 이름은 번호를 붙인다.
"""

from __future__ import annotations

import html
import logging
import os
import re
import subprocess
import sys
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .fetch.browser import MAX_PDF_BYTES, too_big
from .pipeline import Paper, SaveFailed

log = logging.getLogger(__name__)

PDF_MAGIC = b"%PDF"
STEM_MAX = 120  # 자동 이름(확장자 앞) 최대 글자 수
STEM_MAX_BYTES = 200  # UTF-8 바이트 상한(리눅스 파일 이름 255바이트)
STEM_MIN = 20  # 경로가 길어 줄일 때도 남기는 글자 수
WIN_PATH_MAX = 250  # Windows 경로 길이(MAX_PATH 260)에 여유를 둔다
NUMBER_MAX = 999  # 같은 이름에 붙이는 번호 상한
SUFFIX = ".pdf"
PART = ".doi-get-{}.part"  # 쓰는 중인 임시 파일

# 파일 이름에 못 쓰는 글자(Windows 기준, 다른 OS에서도 같이 피한다)
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_TAG = re.compile(r"<[^>]{0,200}>")
_SPACE = re.compile(r"\s+")
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in "123456789¹²³"}
    | {f"LPT{i}" for i in "123456789¹²³"}
)


# --- 이름 ---


def clean_name(text: str, max_chars: int = STEM_MAX) -> str:
    """파일 이름으로 쓸 수 있게 다듬는다. 남는 것이 없으면 빈 문자열."""
    text = unicodedata.normalize("NFC", html.unescape(_TAG.sub("", text)))
    text = _BAD.sub(" ", text)
    text = _SPACE.sub(" ", text).strip(" .")
    if len(text) > max_chars or len(text.encode("utf-8")) > STEM_MAX_BYTES:
        text = _shorten(text, max_chars)
    if text.split(".")[0].upper().rstrip() in _RESERVED:
        text = f"{text}_"
    return text


def _shorten(text: str, max_chars: int) -> str:
    cut = text[:max_chars]
    while len(cut.encode("utf-8")) > STEM_MAX_BYTES:
        cut = cut[:-1]
    # 낱말 가운데서 자르지 않는다(띄어쓰기가 너무 앞에 있으면 그냥 자른다)
    space = cut.rfind(" ")
    if len(cut) < len(text) and space >= len(cut) // 2:
        cut = cut[:space]
    return cut.strip(" .")


def file_stem(paper: Paper, max_chars: int = STEM_MAX) -> str:
    """자동 파일 이름(확장자 앞). 제목, 없으면 DOI(/는 _로)."""
    if paper.title and (stem := clean_name(paper.title, max_chars)):
        return stem
    return clean_name(paper.doi.replace("/", "_"), max_chars) or "paper"


def numbered(stem: str, n: int) -> str:
    """n번째 후보 이름: 1이면 '이름.pdf', 그 뒤는 '이름 (n).pdf'."""
    return f"{stem}{SUFFIX}" if n == 1 else f"{stem} ({n}){SUFFIX}"


# --- 자리 ---


@dataclass(frozen=True)
class Target:
    """저장할 자리: 폴더와 정한 파일 이름(None이면 자동 이름)."""

    folder: Path
    name: str | None = None

    @property
    def path(self) -> Path | None:
        return self.folder / self.name if self.name else None


def _ends_with_sep(text: str) -> bool:
    seps = {"/", os.sep} | ({os.altsep} if os.altsep else set())
    return text[-1:] in seps


def plan(output: str | None, download_dir: Path | None, downloads: Callable[[], Path]) -> Target:
    """-o > download_dir > OS 다운로드 폴더 순서로 자리를 정한다.

    -o가 있는 폴더이거나 끝이 구분자면 그 폴더 안 자동 이름, 그 밖에는 그 파일 이름
    (확장자가 없으면 .pdf를 붙인다).
    """
    if output is not None and output.strip():
        path = Path(output).expanduser()
        if _ends_with_sep(output) or path.is_dir():
            return Target(path)
        name = path.name if path.suffix else path.name + SUFFIX
        return Target(path.parent, name)
    if download_dir is not None:
        return Target(Path(download_dir).expanduser())
    return Target(downloads())


def downloads_dir(platform: str | None = None) -> Path:
    """OS의 다운로드 폴더. Windows는 알려진 폴더(사용자가 옮겼을 수 있다), 리눅스는
    xdg-user-dir DOWNLOAD, 못 찾으면 ~/Downloads. 시험은 이것을 바꿔 실제 폴더에 쓰지 않는다."""
    platform = sys.platform if platform is None else platform
    found: Path | None = None
    if platform == "win32":
        found = _windows_downloads()
    elif platform.startswith("linux") or "bsd" in platform:
        found = _xdg_downloads()
    return found or Path.home() / "Downloads"


# FOLDERID_Downloads {374DE290-123F-4565-9164-39C4925E467B}
_FOLDERID_DOWNLOADS = (0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))


def _windows_downloads() -> Path | None:
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        d1, d2, d3, d4 = _FOLDERID_DOWNLOADS
        guid = GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
        out = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        ole32 = ctypes.windll.ole32  # type: ignore[attr-defined]
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            if hr != 0 or not out.value:
                return None
            return Path(out.value)
        finally:
            ole32.CoTaskMemFree(out)
    except (OSError, AttributeError, ValueError) as e:
        log.debug("Windows 다운로드 폴더를 묻지 못했습니다: %s", e)
        return None


def _xdg_downloads() -> Path | None:
    try:
        done = subprocess.run(
            ["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = done.stdout.strip()
    if done.returncode != 0 or not text:
        return None
    path = Path(text)
    # 정해 두지 않았으면 홈 폴더를 준다: 그때는 ~/Downloads로
    return None if path == Path.home() else path


# --- 쓰기 ---


def looks_like_pdf(data: bytes) -> bool:
    return data.lstrip()[:4] == PDF_MAGIC


def _stem_limit(folder: Path, platform: str) -> int:
    if platform != "win32":
        return STEM_MAX
    room = WIN_PATH_MAX - len(str(folder.absolute())) - len(numbered("", NUMBER_MAX)) - 1
    return max(STEM_MIN, min(STEM_MAX, room))


def _place(tmp: Path, dest: Path) -> None:
    """tmp를 dest로 옮긴다. dest가 있으면 FileExistsError(덮어쓰지 않는다)."""
    if sys.platform == "win32":
        os.rename(tmp, dest)  # Windows의 rename은 있는 파일을 덮지 않는다
        return
    try:
        os.link(tmp, dest)  # 있는 파일이면 FileExistsError
    except FileExistsError:
        raise
    except OSError:
        # 하드 링크를 못 쓰는 파일 시스템
        if dest.exists():
            raise FileExistsError(dest) from None
        os.rename(tmp, dest)
        return
    tmp.unlink()


def _write_temp(data: bytes, folder: Path) -> Path:
    tmp = folder / PART.format(uuid.uuid4().hex[:12])
    try:
        with open(tmp, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with open(tmp, "rb") as f:
            head = f.read(1024)
        if not looks_like_pdf(head):
            raise SaveFailed("쓴 파일이 %PDF로 시작하지 않아 지웠습니다")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def write_pdf(data: bytes, target: Target, paper: Paper, *, platform: str | None = None) -> Path:
    """PDF를 임시 파일에 쓰고 %PDF를 확인한 뒤 이름을 바꿔 완성한다. 실패하면 SaveFailed."""
    platform = sys.platform if platform is None else platform
    if not looks_like_pdf(data):
        raise SaveFailed("받은 내용이 PDF(%PDF)가 아니라 저장하지 않았습니다")
    if len(data) > MAX_PDF_BYTES:
        raise SaveFailed(f"{too_big(len(data))}. 저장하지 않았습니다")
    folder = target.folder
    explicit = target.path
    if explicit is not None and explicit.exists():
        raise SaveFailed(f"이미 있는 파일이라 덮어쓰지 않았습니다: {explicit}")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SaveFailed(f"폴더를 만들지 못했습니다: {folder} ({_why(e)})") from None
    try:
        tmp = _write_temp(data, folder)
    except OSError as e:
        raise SaveFailed(f"폴더에 쓰지 못했습니다: {folder} ({_why(e)})") from None
    try:
        if explicit is not None:
            try:
                _place(tmp, explicit)
            except FileExistsError:
                raise SaveFailed(f"이미 있는 파일이라 덮어쓰지 않았습니다: {explicit}") from None
            return explicit.absolute()
        stem = file_stem(paper, _stem_limit(folder, platform))
        for n in range(1, NUMBER_MAX + 1):
            dest = folder / numbered(stem, n)
            try:
                _place(tmp, dest)
            except FileExistsError:
                continue
            return dest.absolute()
        raise SaveFailed(f"같은 이름의 파일이 너무 많습니다: {folder / numbered(stem, 1)}")
    except OSError as e:
        raise SaveFailed(f"파일을 만들지 못했습니다: {folder} ({_why(e)})") from None
    finally:
        tmp.unlink(missing_ok=True)


def _why(e: OSError) -> str:
    return e.strerror or type(e).__name__


class PdfSaver:
    """pipeline.Saver: 명령줄 -o와 설정 download_dir로 자리를 정해 PDF를 저장한다."""

    def __init__(
        self,
        output: str | None = None,
        download_dir: Path | None = None,
        *,
        downloads: Callable[[], Path] | None = None,
    ) -> None:
        self.output = output
        self.download_dir = download_dir
        # 늦게 찾는다(--no-save면 OS 폴더를 묻지 않는다). 시험은 downloads_dir을 바꾼다
        self._downloads = downloads or (lambda: downloads_dir())
        self._target: Target | None = None

    @property
    def target(self) -> Target:
        if self._target is None:
            self._target = plan(self.output, self.download_dir, self._downloads)
        return self._target

    def check(self) -> str | None:
        """받기 전에 알 수 있는 저장 실패(-o로 준 파일이 이미 있음)."""
        path = self.target.path
        if path is not None and path.exists():
            return f"이미 있는 파일이라 덮어쓰지 않았습니다: {path.absolute()}"
        return None

    def save(self, data: bytes, paper: Paper) -> str:
        path = write_pdf(data, self.target, paper)
        log.info("PDF를 저장했습니다: %s (%d바이트)", path, len(data))
        return str(path)
