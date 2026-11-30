import pytest

from doi_get import save
from doi_get.fetch import aside
from doi_get.redact import default_redactor


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    # 사용자 설정 폴더를 읽지 않게 한다
    monkeypatch.setenv("DOIGET_CONFIG_DIR", str(tmp_path / "config"))
    # 사용자의 실제 브라우저(Aside)를 쓰지 않게 한다
    monkeypatch.setattr(aside, "find_executable", lambda: None)
    # PDF 저장이 사용자의 실제 다운로드 폴더에 쓰지 않게 한다
    monkeypatch.setattr(save, "downloads_dir", lambda platform=None: tmp_path / "downloads")
    default_redactor.clear()
    yield
    default_redactor.clear()
