"""save.py: 저장 자리, 파일 이름, 반쪽 파일이 남지 않는 쓰기."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from doi_get import save
from doi_get.pipeline import Paper, SaveFailed
from doi_get.save import PdfSaver, Target, clean_name, file_stem, numbered, plan, write_pdf

ORIGINAL_DOWNLOADS = save.downloads_dir  # conftest가 바꾸기 전(모듈을 읽을 때)의 것
PDF = b"%PDF-1.4\n% fake\n"
PAPER = Paper(doi="10.1038/nature14539", title="Deep learning")


def no_downloads():
    raise AssertionError("OS 다운로드 폴더를 물으면 안 된다")


# --- 이름 ---


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Deep learning", "Deep learning"),
        ('A/B: "testing" <now>?', "A B testing"),
        ("tab\there\x00and\x1fnull\x7f", "tab here and null"),
        ("  ..Dots and spaces..  ", "Dots and spaces"),
        ("H<sub>2</sub>O &amp; <i>E. coli</i>", "H2O & E. coli"),
        ("CON", "CON_"),
        ("nul.txt", "nul.txt_"),
        ("LPT1", "LPT1_"),
        ("Console", "Console"),
        ("???", ""),
    ],
)
def test_clean_name(title, expected):
    assert clean_name(title) == expected


def test_long_title_is_cut_at_a_word():
    title = "word " * 60
    stem = clean_name(title)
    assert len(stem) <= save.STEM_MAX and not stem.endswith(" ")
    assert stem.split(" ") == ["word"] * len(stem.split(" "))


def test_long_korean_title_fits_bytes():
    stem = clean_name("한글제목" * 60)
    assert len(stem.encode("utf-8")) <= save.STEM_MAX_BYTES


def test_stem_falls_back_to_doi():
    assert file_stem(Paper(doi="10.1038/nature14539")) == "10.1038_nature14539"
    assert file_stem(Paper(doi="10.1038/nature14539", title="?*")) == "10.1038_nature14539"
    assert file_stem(PAPER) == "Deep learning"


def test_numbered():
    assert numbered("a", 1) == "a.pdf" and numbered("a", 2) == "a (2).pdf"


# --- 자리 ---


def test_plan_order(tmp_path):
    cfg = tmp_path / "cfg-dir"
    assert plan(None, None, lambda: tmp_path / "dl") == Target(tmp_path / "dl")
    assert plan(None, cfg, no_downloads) == Target(cfg)
    # -o가 설정보다 앞이다
    assert plan(str(tmp_path / "x.pdf"), cfg, no_downloads) == Target(tmp_path, "x.pdf")


def test_plan_output_forms(tmp_path):
    existing = tmp_path / "papers"
    existing.mkdir()
    assert plan(str(existing), None, no_downloads) == Target(existing)
    assert plan(str(tmp_path / "new") + "/", None, no_downloads) == Target(tmp_path / "new")
    assert plan(str(tmp_path / "new") + os.sep, None, no_downloads) == Target(tmp_path / "new")
    assert plan(str(tmp_path / "paper"), None, no_downloads) == Target(tmp_path, "paper.pdf")
    assert plan(str(tmp_path / "p.PDF"), None, no_downloads) == Target(tmp_path, "p.PDF")


def test_plan_expands_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert plan("~/a.pdf", None, no_downloads) == Target(tmp_path, "a.pdf")


def test_xdg_download(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=f"{tmp_path / 'Unduhan'}\n")

    monkeypatch.setattr(save.subprocess, "run", fake_run)
    assert ORIGINAL_DOWNLOADS("linux") == tmp_path / "Unduhan"
    assert calls == [["xdg-user-dir", "DOWNLOAD"]]


def test_xdg_unset_or_missing_falls_back(monkeypatch):
    home = Path.home()
    monkeypatch.setattr(
        save.subprocess,
        "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=f"{home}\n"),
    )
    assert ORIGINAL_DOWNLOADS("linux") == home / "Downloads"

    def missing(argv, **kw):
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(save.subprocess, "run", missing)
    assert ORIGINAL_DOWNLOADS("linux") == home / "Downloads"
    assert ORIGINAL_DOWNLOADS("darwin") == home / "Downloads"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 알려진 폴더")
def test_windows_known_folder_is_read_only_lookup():
    found = save._windows_downloads()
    assert found is not None and found.is_absolute()


def test_windows_lookup_failure_falls_back(monkeypatch):
    monkeypatch.setattr(save, "_windows_downloads", lambda: None)
    assert ORIGINAL_DOWNLOADS("win32") == Path.home() / "Downloads"


# --- 쓰기 ---


def leftovers(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_write_auto_name_and_numbers(tmp_path):
    folder = tmp_path / "made" / "here"  # 없는 폴더는 만든다
    first = write_pdf(PDF, Target(folder), PAPER)
    second = write_pdf(PDF, Target(folder), PAPER)
    assert first == folder / "Deep learning.pdf" and first.read_bytes() == PDF
    assert second == folder / "Deep learning (2).pdf"
    assert leftovers(folder) == ["Deep learning (2).pdf", "Deep learning.pdf"]  # 임시 파일 없음


def test_write_explicit_name_never_overwrites(tmp_path):
    dest = tmp_path / "x.pdf"
    dest.write_bytes(b"mine")
    with pytest.raises(SaveFailed, match="이미 있는 파일"):
        write_pdf(PDF, Target(tmp_path, "x.pdf"), PAPER)
    assert dest.read_bytes() == b"mine" and leftovers(tmp_path) == ["x.pdf"]


def test_write_race_on_explicit_name(monkeypatch, tmp_path):
    # 확인과 이름 바꾸기 사이에 누가 같은 파일을 만들었다
    real = save._write_temp

    def write_then_race(data, folder):
        tmp = real(data, folder)
        (folder / "x.pdf").write_bytes(b"theirs")
        return tmp

    monkeypatch.setattr(save, "_write_temp", write_then_race)
    with pytest.raises(SaveFailed, match="덮어쓰지"):
        write_pdf(PDF, Target(tmp_path, "x.pdf"), PAPER)
    assert (tmp_path / "x.pdf").read_bytes() == b"theirs" and leftovers(tmp_path) == ["x.pdf"]


@pytest.mark.parametrize("data", [b"<html>denied</html>", b"", b"%PD"])
def test_not_pdf_leaves_nothing(tmp_path, data):
    with pytest.raises(SaveFailed, match="PDF"):
        write_pdf(data, Target(tmp_path / "out"), PAPER)
    assert leftovers(tmp_path / "out") == []


def test_check_after_write_removes_temp(monkeypatch, tmp_path):
    # 디스크에 쓴 내용이 %PDF로 시작하지 않으면(쓰다 깨짐) 지운다
    seen = []

    def first_only(data):
        seen.append(data)
        return len(seen) == 1  # 받은 내용은 PDF, 디스크에서 다시 읽은 앞부분은 아님

    monkeypatch.setattr(save, "looks_like_pdf", first_only)
    with pytest.raises(SaveFailed, match="지웠습니다"):
        write_pdf(PDF, Target(tmp_path), PAPER)
    assert leftovers(tmp_path) == []


def test_interrupted_write_leaves_no_part(monkeypatch, tmp_path):
    real_open = open

    class Boom(KeyboardInterrupt):
        pass

    def broken_open(path, mode="r", *a, **kw):
        f = real_open(path, mode, *a, **kw)
        if "x" in mode:
            f.write(PDF[:3])
            f.close()
            raise Boom()
        return f

    monkeypatch.setattr("builtins.open", broken_open)
    with pytest.raises(Boom):
        write_pdf(PDF, Target(tmp_path), PAPER)
    monkeypatch.undo()
    assert leftovers(tmp_path) == []


def test_folder_that_is_a_file(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(SaveFailed, match="폴더를 만들지 못했습니다"):
        write_pdf(PDF, Target(blocker / "sub"), PAPER)


def test_too_big(monkeypatch, tmp_path):
    monkeypatch.setattr(save, "MAX_PDF_BYTES", 4)
    with pytest.raises(SaveFailed, match="상한"):
        write_pdf(PDF, Target(tmp_path), PAPER)
    assert leftovers(tmp_path) == []


def test_windows_long_folder_shortens_name(tmp_path):
    folder = tmp_path / ("d" * max(1, 200 - len(str(tmp_path))))
    path = write_pdf(
        PDF, Target(folder), Paper(doi="10.1/x", title="title " * 40), platform="win32"
    )
    assert len(str(path.absolute())) <= save.WIN_PATH_MAX + len(" (999).pdf")
    assert len(path.stem) >= save.STEM_MIN


def test_saver_check_and_lazy_downloads(tmp_path):
    asked = []
    saver = PdfSaver(None, None, downloads=lambda: asked.append(1) or tmp_path)
    assert asked == []  # 만들 때는 묻지 않는다
    assert saver.check() is None
    out = saver.save(PDF, PAPER)
    assert Path(out) == tmp_path / "Deep learning.pdf" and asked == [1]

    taken = tmp_path / "taken.pdf"
    taken.write_bytes(b"x")
    assert "이미 있는 파일" in PdfSaver(str(taken), None, downloads=no_downloads).check()
