import dataclasses
import json
from pathlib import Path

import httpx
import pytest

from doi_get import cli
from doi_get.fetch.http import HttpClient
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.openaccess import UnpaywallFinder, pick_pdf_url
from doi_get.pipeline import Paper

FIXTURES = Path(__file__).parent / "fixtures"
EMAIL = "reader@example.invalid"  # 시험용, 실제로 보내지 않는다
BEST = "https://example.org/articles/oa-best.pdf"
OTHER = "https://repository.example.edu/bitstream/oa-other.pdf"
FAKE_PDF = b"%PDF-1.4\n% fake\n"  # 몇 바이트짜리 가짜 PDF
UNPAYWALL = {
    "10.5555/oa-best": "oa_best_pdf.json",
    "10.5555/oa-other": "oa_other_pdf.json",
    "10.5555/closed": "closed.json",
}


def load(name):
    return json.loads((FIXTURES / "unpaywall" / name).read_bytes())


def unpaywall(req: httpx.Request) -> httpx.Response:
    assert req.url.host == "api.unpaywall.org"
    assert req.url.params["email"] == EMAIL
    doi = req.url.path.removeprefix("/v2/")
    name = UNPAYWALL.get(doi, "not_found.json")
    status = 404 if name == "not_found.json" else 200
    return httpx.Response(
        status,
        content=(FIXTURES / "unpaywall" / name).read_bytes(),
        headers={"content-type": "application/json"},
    )


def finder(handler=unpaywall, email=EMAIL):
    client = HttpClient(limiter=RateLimiter((0.0, 0.0)), transport=httpx.MockTransport(handler))
    return UnpaywallFinder(client, email)


def log_text(caplog):
    return "\n".join(r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    "name, url", [("oa_best_pdf.json", BEST), ("oa_other_pdf.json", OTHER), ("closed.json", None)]
)
def test_pick_pdf_url(name, url):
    assert pick_pdf_url(load(name)) == url


def test_pick_pdf_url_odd_shapes():
    assert pick_pdf_url(None) is None
    assert pick_pdf_url({"best_oa_location": {"url_for_pdf": ""}, "oa_locations": None}) is None


@pytest.mark.parametrize(
    "doi, url", [("10.5555/oa-best", BEST), ("10.5555/oa-other", OTHER), ("10.5555/closed", None)]
)
def test_finder(doi, url):
    assert finder()(Paper(doi=doi)) == url


def test_no_email_skips_without_request(caplog):
    caplog.set_level("DEBUG", logger="doi_get")

    def handler(req):
        raise AssertionError("요청하면 안 된다")

    assert finder(handler, email=None)(Paper(doi="10.5555/oa-best")) is None
    assert "건너뜀" in log_text(caplog)


def test_not_found_warns_and_returns_none(caplog):
    caplog.set_level("DEBUG", logger="doi_get")
    assert finder()(Paper(doi="10.5555/missing")) is None
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "Unpaywall" in warnings[0].getMessage()


@pytest.mark.parametrize(
    "handler",
    [
        lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=req)),
        lambda req: httpx.Response(500),
        lambda req: httpx.Response(200, text="<html>"),
    ],
)
def test_failure_warns_and_returns_none(handler, caplog):
    caplog.set_level("DEBUG", logger="doi_get")
    assert finder(handler)(Paper(doi="10.5555/oa-best")) is None
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1


def test_email_not_logged(caplog):
    caplog.set_level("DEBUG", logger="doi_get")
    f = finder()
    f(Paper(doi="10.5555/oa-best"))
    f(Paper(doi="10.5555/missing"))
    text = log_text(caplog)
    assert "api.unpaywall.org" in text
    assert EMAIL not in text and "reader%40example.invalid" not in text


# cli까지


def handler_all(req):
    if req.url.host == "api.crossref.org":
        # Crossref는 저장한 nature 응답을 DOI만 바꿔 돌려준다
        data = json.loads((FIXTURES / "crossref" / "nature14539.json").read_bytes())
        data["message"]["DOI"] = req.url.path.removeprefix("/works/")
        return httpx.Response(200, json=data)
    if str(req.url) == BEST:
        return httpx.Response(200, content=FAKE_PDF, headers={"content-type": "application/pdf"})
    return unpaywall(req)


def run_cli(argv, capsys, monkeypatch, tmp_path, email=EMAIL):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    if email:
        (cfg_dir / "config.toml").write_text(f'unpaywall_email = "{email}"\n', encoding="utf-8")
    monkeypatch.setenv("DOIGET_CONFIG_DIR", str(cfg_dir))
    real = cli.build_stages
    accessed = []

    def access(paper, campus, **kw):
        from doi_get.pipeline import Access
        from doi_get.verdict import Code

        accessed.append(campus)
        return Access(Code.NOT_SUBSCRIBED)

    def build(cfg):
        stages = real(cfg, transport=httpx.MockTransport(handler_all))
        return dataclasses.replace(stages, access=access)

    monkeypatch.setattr(cli, "build_stages", build)
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, json.loads(out.out), out.err, accessed


def test_cli_open_access(capsys, monkeypatch, tmp_path):
    code, data, err, accessed = run_cli(
        ["https://doi.org/10.5555/OA-BEST", "--json"], capsys, monkeypatch, tmp_path
    )
    assert code == 0 and data["code"] == "OPEN_ACCESS"
    assert data["pdf_url"] == BEST and data["doi"] == "10.5555/oa-best"
    assert data["journal"] == "Nature" and accessed == []
    assert EMAIL not in err


def test_cli_closed_goes_to_campus(capsys, monkeypatch, tmp_path):
    code, data, _, accessed = run_cli(["10.5555/closed", "--json"], capsys, monkeypatch, tmp_path)
    assert data["code"] == "NOT_SUBSCRIBED" and accessed == ["seoul", "erica"]


def test_cli_unpaywall_404_goes_to_campus(capsys, monkeypatch, tmp_path):
    code, data, err, accessed = run_cli(
        ["10.5555/missing", "--json"], capsys, monkeypatch, tmp_path
    )
    assert data["code"] == "NOT_SUBSCRIBED" and accessed == ["seoul", "erica"]
    assert "Unpaywall" in err and EMAIL not in err


def test_cli_no_email_skips(capsys, monkeypatch, tmp_path):
    code, data, err, accessed = run_cli(
        ["10.5555/oa-best", "--json", "--verbose"], capsys, monkeypatch, tmp_path, email=None
    )
    assert data["code"] == "NOT_SUBSCRIBED" and accessed == ["seoul", "erica"]
    assert "unpaywall_email" in err and "건너뜀" in err
