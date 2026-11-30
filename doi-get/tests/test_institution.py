from pathlib import Path

import pytest

from doi_get.institution import (
    InstitutionError,
    load_all,
    load_institution,
    parse_institution,
)

SRC = Path(__file__).parents[1] / "src" / "doi_get"


def test_seoul():
    inst = load_institution("seoul")
    assert inst.api_base == "https://lib.hanyang.ac.kr/pyxis-api"
    assert inst.login_url == "https://lib.hanyang.ac.kr/pyxis-api/api/login"
    assert inst.validate_url == "https://lib.hanyang.ac.kr/pyxis-api/api/validate"
    assert inst.oa_auth_url == "https://lib.hanyang.ac.kr/pyxis-api/1/api/oa-auth"
    assert (inst.homepage_id, inst.branch_id, inst.return_url_type) == (1, 3, "PAIKNAM_PROXY")
    assert inst.token_header == "pyxis-auth-token"


def test_erica():
    inst = load_institution("erica")
    assert inst.oa_auth_url == "https://lib.hanyang.ac.kr/pyxis-api/2/api/oa-auth"
    assert (inst.homepage_id, inst.branch_id, inst.return_url_type) == (2, 9, "ERICA_PROXY")


def test_all_campuses():
    assert sorted(load_all()) == ["erica", "seoul"]


def test_redirect_url():
    inst = load_institution("seoul")
    url = inst.redirect_url("https://www.nature.com/articles/x?a=1&b=2")
    assert url == (
        "https://go.openathens.net/redirector/hanyang.ac.kr?url="
        "https%3A%2F%2Fwww.nature.com%2Farticles%2Fx%3Fa%3D1%26b%3D2"
    )


def test_unknown_campus():
    with pytest.raises(InstitutionError, match="busan.*erica, seoul"):
        load_institution("busan")


def good():
    return {
        "campus": "x",
        "name": "X 도서관",
        "library": {
            "kind": "pyxis",
            "api_base": "https://lib.example.org/api/",
            "login_path": "/login",
            "validate_path": "/validate",
            "token_header": "tok",
        },
        "openathens": {
            "oa_auth_path": "/{homepage_id}/oa",
            "homepage_id": 7,
            "branch_id": 1,
            "return_url_type": "T",
            "redirector": "https://go.example.org/r?url={url}",
        },
    }


def test_parse_good():
    inst = parse_institution(good())
    assert inst.api_base == "https://lib.example.org/api"
    assert inst.oa_auth_url == "https://lib.example.org/api/7/oa"


@pytest.mark.parametrize(
    "change, expect",
    [
        (lambda d: d.pop("name"), "'name'가 없습니다"),
        (lambda d: d.update(speed=1), "모르는 키 'speed'"),
        (lambda d: d.pop("library"), r"\[library\] 표가 없습니다"),
        (lambda d: d["openathens"].update(branch_id="3"), "'openathens.branch_id'는 정수"),
        (lambda d: d["openathens"].update(branch_id=True), "'openathens.branch_id'는 정수"),
        (lambda d: d["library"].update(api_base="http://x"), "https:// 주소"),
        (lambda d: d["library"].update(kind="alma"), "'library.kind'"),
        (lambda d: d["library"].update(login_path="login"), "/로 시작"),
        (lambda d: d["openathens"].update(redirector="https://x/r"), r"\{url\} 자리"),
        (lambda d: d["openathens"].update(oa_auth_path="/{nope}/oa"), "homepage_id"),
        (lambda d: d["library"].update(extra=1), "모르는 키 'library.extra'"),
    ],
)
def test_parse_bad(change, expect):
    data = good()
    change(data)
    with pytest.raises(InstitutionError, match=expect):
        parse_institution(data, source="x.toml")


def test_bad_toml_and_duplicates(tmp_path):
    (tmp_path / "a.toml").write_text("campus = ", encoding="utf-8")
    with pytest.raises(InstitutionError, match="a.toml: TOML 형식"):
        load_all(tmp_path)


def test_duplicate_campus(tmp_path):
    seoul = (SRC / "institutions" / "hanyang-seoul.toml").read_text(encoding="utf-8")
    (tmp_path / "a.toml").write_text(seoul, encoding="utf-8")
    (tmp_path / "b.toml").write_text(seoul, encoding="utf-8")
    with pytest.raises(InstitutionError, match="b.toml: 캠퍼스 'seoul'가 다른 파일과 겹칩니다"):
        load_all(tmp_path)


def test_no_institution_values_in_code():
    # 기관마다 다른 값은 institutions/*.toml에만 둔다
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "hanyang" not in text and "openathens.net" not in text, path


def test_pages_loaded():
    pages = load_institution("seoul").pages
    assert "OpenAthens: 404" in pages.not_found
    assert any(u.startswith("https://login.openathens.net/") for u in pages.login_urls)


def test_pages_optional_and_checked():
    data = good()
    assert parse_institution(data).pages.not_found == ()
    data["pages"] = {"not_found": ["x", ""], "bogus": []}
    with pytest.raises(InstitutionError) as e:
        parse_institution(data)
    assert "pages.not_found" in str(e.value) and "pages.bogus" in str(e.value)
