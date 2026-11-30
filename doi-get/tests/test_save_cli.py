"""PDF 저장을 cli까지: 저장 자리 순서, 이름, 덮어쓰지 않기, 오픈 액세스가 PDF가 아닐 때.

예시 응답과 가짜 부품으로 돌린다. 다운로드 폴더는 conftest가 임시 폴더로 바꾼다(실제 폴더에 쓰지
않는다). PDF는 몇 바이트짜리 가짜다.
"""

import json
from pathlib import Path

import httpx
import pytest
from aside_fakes import FakeRepl, aside_factory, data, pdf_tab
from browser_fakes import FakeBrowser, FakeSession, page, probe
from library_fakes import fixture

from doi_get import cli, save
from doi_get.auth.session import TokenStore
from doi_get.fetch import aside
from doi_get.fetch.browser import PdfProbe

API = "https://lib.hanyang.ac.kr/pyxis-api"
FIXTURES = Path(__file__).parent / "fixtures"
NATURE = "10.1038/nature14539"
CELL = "10.1016/j.cell.2018.02.010"
OA_PDF = "https://example.org/articles/oa-best.pdf"  # unpaywall/oa_best_pdf.json의 공개 PDF
FAKE_PDF = b"%PDF-1.4\n% fake\n"
NAME = "Deep learning.pdf"  # crossref/nature14539.json의 제목


class Net:
    def __init__(self):
        self.oa = None  # 공개 PDF 주소가 줄 응답(None이면 Unpaywall이 모른다)
        self.oa_hits = 0

    def handler(self, request):
        host, path = request.url.host, request.url.path
        if host == "api.crossref.org":
            name = {NATURE: "nature14539", CELL: "cell2018"}[path.removeprefix("/works/")]
            text = (FIXTURES / "crossref" / f"{name}.json").read_text(encoding="utf-8")
            return httpx.Response(200, json=json.loads(text))
        if host == "api.unpaywall.org":
            if self.oa is None:
                return httpx.Response(404, json={})
            text = (FIXTURES / "unpaywall" / "oa_best_pdf.json").read_text(encoding="utf-8")
            return httpx.Response(200, json=json.loads(text))
        if str(request.url) == OA_PDF:
            self.oa_hits += 1
            return self.oa
        if host == "lib.hanyang.ac.kr":
            if path.endswith("/api/validate"):
                return httpx.Response(200, json=fixture("validate_success"))
            if path.endswith("/api/oa-auth"):
                return httpx.Response(200, json=fixture("oa_auth_success"))
        return httpx.Response(404)


def config_dir():
    return Path(TokenStore().directory).parent  # conftest가 임시 폴더로 둔다


def write_config(text=""):
    cfg = config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "config.toml").write_text(
        "request_interval = [0, 0]\nopen_access = false\n" + text, encoding="utf-8"
    )


def oa_config():
    """오픈 액세스 확인을 켠다(시험용 이메일)."""
    (config_dir() / "config.toml").write_text(
        'request_interval = [0, 0]\nunpaywall_email = "me@example.org"\n', encoding="utf-8"
    )


@pytest.fixture
def downloads(tmp_path):
    return tmp_path / "downloads"  # conftest의 가짜 OS 다운로드 폴더


@pytest.fixture
def net():
    write_config()
    TokenStore().save(API, "tok-saved-abc")
    return Net()


@pytest.fixture
def use(monkeypatch, net):
    real = cli.build_stages

    def install(*sessions, repls=None):
        browser = FakeBrowser(*sessions)
        transport = httpx.MockTransport(net.handler)
        real_browser = None if repls is None else aside_factory(*repls)
        monkeypatch.setattr(
            cli,
            "build_stages",
            lambda cfg: real(cfg, transport=transport, browser=browser, real_browser=real_browser),
        )
        return browser

    return install


def run(argv, capsys):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def ok_session(pdf=None):
    return FakeSession(page("nature_article"), pdf=pdf or probe("nature_pdf"))


def files(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_default_saves_into_downloads(use, downloads, capsys):
    browser = use(ok_session())
    code, out, err = run([NATURE, "--json"], capsys)
    result = json.loads(out)
    assert code == 0 and result["code"] == "OK" and result["reason"] is None
    assert result["file"] == str(downloads / NAME)
    assert (downloads / NAME).read_bytes() == probe("nature_pdf").head
    assert browser.used[0].kept is True  # 판정과 같은 요청으로 전체를 받았다
    assert files(downloads) == [NAME]  # 임시 파일이 남지 않는다
    assert list(result)[:5] == ["code", "doi", "campus", "pdf_url", "file"]


def test_text_output_shows_saved_path(use, downloads, capsys):
    use(ok_session())
    code, out, _ = run([NATURE], capsys)
    assert code == 0 and f"저장: {downloads / NAME}" in out.splitlines()


def test_output_existing_folder(use, tmp_path, downloads, capsys):
    folder = tmp_path / "papers"
    folder.mkdir()
    use(ok_session())
    code, out, _ = run([NATURE, "--json", "-o", str(folder)], capsys)
    assert code == 0 and json.loads(out)["file"] == str(folder / NAME)
    assert files(downloads) == []


def test_output_new_folder_with_separator(use, tmp_path, capsys):
    use(ok_session())
    code, out, _ = run([NATURE, "--json", "--output", str(tmp_path / "new" / "sub") + "/"], capsys)
    assert code == 0 and json.loads(out)["file"] == str(tmp_path / "new" / "sub" / NAME)


def test_output_file_name_gets_pdf(use, tmp_path, capsys):
    use(ok_session())
    code, out, _ = run([NATURE, "--json", "-o", str(tmp_path / "out" / "lecun2015")], capsys)
    assert code == 0 and json.loads(out)["file"] == str(tmp_path / "out" / "lecun2015.pdf")


def test_download_dir_setting_and_output_wins(use, tmp_path, downloads, capsys):
    papers = tmp_path / "Papers"
    write_config(f"download_dir = {json.dumps(str(papers))}\n")
    use(ok_session())
    code, out, _ = run([NATURE, "--json"], capsys)
    assert code == 0 and json.loads(out)["file"] == str(papers / NAME)

    other = tmp_path / "other"
    use(ok_session())
    code, out, _ = run([NATURE, "--json", "-o", str(other) + "/"], capsys)
    assert code == 0 and json.loads(out)["file"] == str(other / NAME)
    assert files(papers) == [NAME] and files(downloads) == []


def test_no_save(use, downloads, monkeypatch, capsys):
    monkeypatch.setattr(save, "downloads_dir", lambda platform=None: pytest.fail("묻지 않는다"))
    browser = use(ok_session())
    code, out, _ = run([NATURE, "--json", "--no-save"], capsys)
    result = json.loads(out)
    assert code == 0 and result["code"] == "OK" and result["file"] is None
    assert browser.used[0].kept is False  # 앞부분만 보고 버린다
    assert files(downloads) == []


def test_same_name_gets_number(use, downloads, capsys):
    downloads.mkdir()
    (downloads / NAME).write_bytes(b"older")
    use(ok_session())
    code, out, _ = run([NATURE, "--json"], capsys)
    assert code == 0 and json.loads(out)["file"] == str(downloads / "Deep learning (2).pdf")
    assert (downloads / NAME).read_bytes() == b"older"


def test_output_file_exists_keeps_verdict(use, tmp_path, capsys):
    taken = tmp_path / "taken.pdf"
    taken.write_bytes(b"mine")
    browser = use(ok_session())
    code, out, err = run([NATURE, "--json", "-o", str(taken)], capsys)
    result = json.loads(out)
    assert code == 3  # 판정은 OK, 저장만 못 했다
    assert result["code"] == "OK" and result["pdf_url"] and result["file"] is None
    assert "이미 있는 파일" in result["reason"] and str(taken) in result["reason"]
    assert taken.read_bytes() == b"mine"
    assert browser.used[0].kept is False  # 저장하지 못할 줄 알아 전체를 받지 않았다

    use(ok_session())
    code, out, _ = run([NATURE, "-o", str(taken)], capsys)
    assert code == 3 and out.startswith("[OK]")
    assert any(line.startswith("저장하지 못했습니다: 이미 있는 파일") for line in out.splitlines())


def test_unwritable_folder_is_exit_3(use, tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    use(ok_session())
    code, out, _ = run([NATURE, "--json", "-o", str(blocker / "sub") + "/"], capsys)
    result = json.loads(out)
    assert code == 3 and result["code"] == "OK" and "폴더를 만들지 못했습니다" in result["reason"]


def test_not_pdf_leaves_no_file(use, downloads, capsys):
    use(FakeSession(page("nature_paywall"), pdf=probe("nature_paywall_pdf")))
    code, out, _ = run([NATURE, "--json", "--campus", "seoul"], capsys)
    assert code == 1 and json.loads(out)["file"] is None
    assert files(downloads) == []


def test_pdf_header_but_broken_body_leaves_no_file(use, downloads, capsys):
    # Content-Type과 앞부분은 PDF인데 넘겨받은 전체가 PDF가 아니다
    head = probe("nature_pdf")
    broken = PdfProbe(head.url, head.status, head.content_type, head.head, body=b"<html>")
    use(ok_session(broken))
    code, out, _ = run([NATURE, "--json"], capsys)
    result = json.loads(out)
    assert code == 3 and result["code"] == "OK" and "PDF(%PDF)가 아니라" in result["reason"]
    assert files(downloads) == []


def test_open_access_saved(use, net, downloads, capsys):
    oa_config()
    net.oa = httpx.Response(200, content=FAKE_PDF, headers={"content-type": "application/pdf"})
    browser = use()  # 캠퍼스로 가면 각본이 없어 실패한다
    code, out, _ = run([NATURE, "--json"], capsys)
    result = json.loads(out)
    assert code == 0 and result["code"] == "OPEN_ACCESS" and result["pdf_url"] == OA_PDF
    assert Path(result["file"]).read_bytes() == FAKE_PDF and browser.used == []
    assert net.oa_hits == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(
            200, text="<html>Landing page</html>", headers={"content-type": "text/html"}
        ),
        httpx.Response(403, text="Forbidden", headers={"content-type": "text/plain"}),
        httpx.Response(200, content=b"<html>", headers={"content-type": "application/pdf"}),
    ],
)
def test_open_access_not_pdf_goes_to_campus(use, net, downloads, response, capsys):
    oa_config()
    net.oa = response
    browser = use(ok_session())
    code, out, err = run([NATURE, "--json"], capsys)
    result = json.loads(out)
    assert code == 0 and result["code"] == "OK" and result["campus"] == "seoul"
    assert result["file"] == str(downloads / NAME) and len(browser.used) == 1
    assert "공개 PDF 주소가 PDF를 주지 않아 캠퍼스 경로로 넘어갑니다" in err
    assert files(downloads) == [NAME]


def test_open_access_no_save_does_not_download(use, net, capsys):
    oa_config()
    net.oa = httpx.Response(200, content=FAKE_PDF, headers={"content-type": "application/pdf"})
    use()
    code, out, _ = run([NATURE, "--json", "--no-save"], capsys)
    result = json.loads(out)
    assert code == 0 and result["code"] == "OPEN_ACCESS" and result["file"] is None
    assert net.oa_hits == 0  # 지금처럼 주소만 낸다


# --- 실제 브라우저(가짜 Aside) ---


def sd():
    return data(page("sciencedirect_article"))


def test_real_browser_saves_from_tab_in_chunks(use, downloads, monkeypatch, capsys):
    monkeypatch.setattr(aside, "CHUNK_BYTES", 5)  # 여러 조각으로 넘겨받게
    tab, head = pdf_tab("sciencedirect_pdf")
    repl = FakeRepl(open=[sd(), tab], head=[head])
    use(repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    result = json.loads(out)
    want = head["head"].encode("latin-1")
    assert code == 0 and Path(result["file"]).read_bytes() == want
    ops = repl.ops()
    assert "head" not in ops and ops.count("grab") == 1  # 판정과 저장에 요청 한 번
    assert ops.count("chunk") == -(-len(want) // 5)


def test_real_browser_too_big(use, downloads, capsys):
    tab, head = pdf_tab("sciencedirect_pdf")
    big = {**head, "size": 300 * 1024 * 1024, "too_big": True}
    repl = FakeRepl(open=[sd(), tab], head=[big])
    use(repls=[repl])
    code, out, _ = run([CELL, "--json"], capsys)
    result = json.loads(out)
    assert code == 3 and result["code"] == "OK" and "상한" in result["reason"]
    assert "chunk" not in repl.ops() and files(downloads) == []


def test_real_browser_no_save_reads_head_only(use, downloads, capsys):
    tab, head = pdf_tab("sciencedirect_pdf")
    repl = FakeRepl(open=[sd(), tab], head=[head])
    use(repls=[repl])
    code, out, _ = run([CELL, "--json", "--no-save"], capsys)
    assert code == 0 and json.loads(out)["file"] is None
    assert "head" in repl.ops() and "grab" not in repl.ops()
