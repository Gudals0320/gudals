import dataclasses
import json
from pathlib import Path

import httpx
import pytest

from doi_get import cli
from doi_get.config import Config
from doi_get.fetch.http import HttpClient
from doi_get.fetch.ratelimit import RateLimiter
from doi_get.pipeline import StageVerdict
from doi_get.resolve import CrossrefResolver, normalize_doi
from doi_get.verdict import Code

FIXTURES = Path(__file__).parent / "fixtures" / "crossref"
FILES = {
    "10.1038/nature14539": "nature14539.json",
    "10.1016/j.cell.2018.02.010": "cell2018.json",
    "10.1109/5.726791": "ieee726791.json",
}


def crossref(req: httpx.Request) -> httpx.Response:
    """저장한 Crossref 응답을 돌려준다. 모르는 DOI는 404."""
    assert req.url.host == "api.crossref.org"
    doi = req.url.path.removeprefix("/works/")
    if name := FILES.get(doi):
        return httpx.Response(
            200,
            content=(FIXTURES / name).read_bytes(),
            headers={"content-type": "application/json"},
        )
    return httpx.Response(
        404, content=(FIXTURES / "missing.txt").read_bytes(), headers={"content-type": "text/plain"}
    )


def resolver(handler=crossref):
    client = HttpClient(limiter=RateLimiter((0.0, 0.0)), transport=httpx.MockTransport(handler))
    return CrossrefResolver(client)


@pytest.mark.parametrize(
    "text",
    [
        "10.1038/nature14539",
        "  10.1038/nature14539.  ",
        "doi:10.1038/nature14539",
        "DOI: 10.1038/NATURE14539",
        "https://doi.org/10.1038/nature14539",
        "http://dx.doi.org/10.1038/nature14539",
        "https://www.doi.org/10.1038/nature14539",
        "https%3A%2F%2Fdoi.org%2F10.1038%2Fnature14539",
        "10.1038%2Fnature14539",
    ],
)
def test_normalize(text):
    assert normalize_doi(text) == "10.1038/nature14539"


def test_normalize_keeps_inner_dots():
    assert normalize_doi("10.1109/5.726791") == "10.1109/5.726791"
    assert normalize_doi("10.1000.10/abc") == "10.1000.10/abc"


@pytest.mark.parametrize(
    "text",
    ["", "nature14539", "10.1038", "10.12/x", "https://example.org/10.1038/x", "10.1038/a b"],
)
def test_normalize_rejects(text):
    assert normalize_doi(text) is None


@pytest.mark.parametrize(
    "doi, publisher, journal, title, url",
    [
        (
            "10.1038/nature14539",
            "Springer Science and Business Media LLC",
            "Nature",
            "Deep learning",
            "https://www.nature.com/articles/nature14539",
        ),
        (
            "10.1016/j.cell.2018.02.010",
            "Elsevier BV",
            "Cell",
            "Identifying Medical Diagnoses and Treatable Diseases by Image-Based Deep Learning",
            "https://linkinghub.elsevier.com/retrieve/pii/S0092867418301545",
        ),
        (
            "10.1109/5.726791",
            "Institute of Electrical and Electronics Engineers (IEEE)",
            "Proceedings of the IEEE",
            "Gradient-based learning applied to document recognition",
            "http://ieeexplore.ieee.org/document/726791/",
        ),
    ],
)
def test_crossref_fills_paper(doi, publisher, journal, title, url):
    paper = resolver()(f"https://doi.org/{doi}")
    assert (paper.doi, paper.publisher, paper.journal, paper.title, paper.url) == (
        doi,
        publisher,
        journal,
        title,
        url,
    )


def test_url_falls_back_to_message_url():
    data = json.loads((FIXTURES / "nature14539.json").read_bytes())
    del data["message"]["resource"]

    def handler(req):
        return httpx.Response(200, json=data)

    assert resolver(handler)("10.1038/nature14539").url == "https://doi.org/10.1038/nature14539"


def test_no_email_to_crossref():
    seen = []

    def handler(req):
        seen.append(req)
        return crossref(req)

    resolver(handler)("10.1038/nature14539")
    req = seen[0]
    assert not req.url.query
    assert "@" not in req.headers["user-agent"]


def test_not_a_doi():
    with pytest.raises(StageVerdict) as e:
        resolver()("not a doi")
    assert e.value.code is Code.NOT_FOUND and "DOI 꼴이 아님" in e.value.reason


def test_missing_doi():
    with pytest.raises(StageVerdict) as e:
        resolver()("10.5555/doi-get-does-not-exist")
    assert e.value.code is Code.NOT_FOUND and "Crossref에 없는 DOI" in e.value.reason


@pytest.mark.parametrize(
    "handler",
    [
        lambda req: httpx.Response(503, text="busy"),
        lambda req: httpx.Response(200, text="not json"),
    ],
)
def test_server_error_is_error(handler):
    with pytest.raises(StageVerdict) as e:
        resolver(handler)("10.1038/nature14539")
    assert e.value.code is Code.ERROR


def test_network_error_is_error():
    def handler(req):
        raise httpx.ConnectError("down", request=req)

    with pytest.raises(StageVerdict) as e:
        resolver(handler)("10.1038/nature14539")
    assert e.value.code is Code.ERROR and "네트워크 오류" in e.value.reason


# cli까지


def run_cli(argv, capsys, monkeypatch, handler):
    """실제 build_stages에 가짜 transport를 넣고, 캠퍼스 접근은 불리면 안 되는 가짜로 바꾼다."""
    real = cli.build_stages
    accessed = []

    def build(cfg):
        stages = real(cfg, transport=httpx.MockTransport(handler))
        return dataclasses.replace(stages, access=lambda p, c: accessed.append(c))

    monkeypatch.setattr(cli, "build_stages", build)
    code = cli.main(argv)
    return code, json.loads(capsys.readouterr().out), accessed


@pytest.mark.parametrize("doi", ["10.5555/doi-get-does-not-exist", "nature14539"])
def test_cli_not_found(doi, capsys, monkeypatch):
    code, data, accessed = run_cli([doi, "--json"], capsys, monkeypatch, crossref)
    assert code == 1 and data["code"] == "NOT_FOUND" and accessed == []


def test_cli_network_error(capsys, monkeypatch):
    def handler(req):
        raise httpx.ConnectError("down", request=req)

    code, data, accessed = run_cli(["10.1038/nature14539", "--json"], capsys, monkeypatch, handler)
    assert code == 1 and data["code"] == "ERROR" and accessed == []
    assert "Crossref" in data["reason"]


@pytest.mark.network
def test_crossref_live():
    from doi_get.fetch.http import make_client

    with make_client(Config()) as client:
        paper = CrossrefResolver(client)("10.1038/nature14539")
    assert paper.url == "https://www.nature.com/articles/nature14539"


def test_build_stages_defaults():
    stages = cli.build_stages(Config(), transport=httpx.MockTransport(crossref))
    assert isinstance(stages.resolve, CrossrefResolver) and stages.open_access is not None
