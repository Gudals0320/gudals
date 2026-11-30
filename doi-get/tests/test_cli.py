import json

import pytest

from doi_get import cli


def run(argv, capsys):
    try:
        code = cli.main(argv)
    except SystemExit as e:
        code = e.code
    out = capsys.readouterr()
    return code, out.out, out.err


def test_help(capsys):
    code, out, _ = run(["--help"], capsys)
    assert code == 0
    assert "사용법: doi-get <DOI|doi.org URL>" in out
    assert "login --check" in out and "vault set|clear" in out


def test_json_not_implemented(capsys, monkeypatch):
    from doi_get.pipeline import Stages

    monkeypatch.setattr(cli, "build_stages", lambda cfg: Stages())
    code, out, _ = run(["10.1000/xyz", "--json"], capsys)
    assert code == 1
    data = json.loads(out)
    assert data["code"] == "ERROR"
    assert data["doi"] == "10.1000/xyz"
    assert "아직 구현되지 않음" in data["reason"]
    assert data["attempts"] == [] and data["alternatives"] == []


def test_text_output(capsys, monkeypatch):
    from doi_get.pipeline import Stages

    monkeypatch.setattr(cli, "build_stages", lambda cfg: Stages())
    code, out, _ = run(["10.1000/xyz", "--campus", "erica"], capsys)
    assert code == 1
    assert out.startswith("[ERROR]") and "아직 구현되지 않음" in out


def test_exit_zero_on_ok(capsys, monkeypatch):
    from doi_get.pipeline import Paper, Stages

    monkeypatch.setattr(
        cli,
        "build_stages",
        lambda cfg: Stages(resolve=lambda d: Paper(doi=d), open_access=lambda p: "https://oa"),
    )
    code, out, _ = run(["10.1/x", "--json", "--no-save"], capsys)
    assert code == 0 and json.loads(out)["code"] == "OPEN_ACCESS"


def test_campus_passed(capsys, monkeypatch):
    from doi_get.pipeline import Access, Paper, Stages
    from doi_get.verdict import Code

    calls = []

    def access(paper, campus, **kw):
        calls.append(campus)
        return Access(Code.NOT_SUBSCRIBED)

    monkeypatch.setattr(
        cli,
        "build_stages",
        lambda cfg: Stages(
            resolve=lambda d: Paper(doi=d), open_access=lambda p: None, access=access
        ),
    )
    code, out, _ = run(["10.1/x", "--campus", "erica"], capsys)
    assert code == 1 and calls == ["erica"]
    assert "ERICA: NOT_SUBSCRIBED" in out


@pytest.mark.parametrize(
    "argv",
    [[], ["10.1/x", "--campus", "busan"], ["10.1/x", "--nope"], ["vault"], ["vault", "show"]],
)
def test_usage_error(argv, capsys):
    code, _, err = run(argv, capsys)
    assert code == 2
    assert "오류" in err


def test_bad_config_is_error(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("DOIGET_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text("speed = 1\n", encoding="utf-8")
    code, out, _ = run(["10.1/x", "--json"], capsys)
    data = json.loads(out)
    assert code == 1 and data["code"] == "ERROR"
    assert "설정 파일 오류" in data["reason"] and "speed" in data["reason"]
