import json

import pytest

from doi_get.verdict import (
    DEFAULT_ALTERNATIVES,
    Attempt,
    Code,
    Result,
    exit_code,
    render_text,
    to_dict,
    to_json,
)

LABELS = {"seoul": "서울", "erica": "ERICA"}


def test_seven_codes():
    assert [c.value for c in Code] == [
        "OK",
        "OPEN_ACCESS",
        "NOT_SUBSCRIBED",
        "AUTH_FAILED",
        "BLOCKED",
        "NOT_FOUND",
        "ERROR",
    ]


@pytest.mark.parametrize(
    ("code", "expected"),
    [(Code.OK, 0), (Code.OPEN_ACCESS, 0)]
    + [(c, 1) for c in Code if c not in (Code.OK, Code.OPEN_ACCESS)],
)
def test_exit_code(code, expected):
    assert exit_code(Result(code=code, doi="10.1/x")) == expected


def test_json_shape():
    r = Result(
        code=Code.OK,
        doi="10.1016/j.cell.2020.01.001",
        campus="erica",
        pdf_url="https://example.org/a.pdf",
        publisher="Elsevier",
        journal="Cell",
        title="제목",
        attempts=(
            Attempt("seoul", Code.NOT_SUBSCRIBED, "구매하기 페이지", "https://example.org/s"),
            Attempt("erica", Code.OK, None, "https://example.org/a.pdf"),
        ),
    )
    data = json.loads(to_json(r))
    assert data == to_dict(r)
    assert list(data) == [
        "code",
        "doi",
        "campus",
        "pdf_url",
        "file",
        "manual_url",
        "publisher",
        "journal",
        "title",
        "reason",
        "attempts",
        "alternatives",
    ]
    assert data["code"] == "OK"
    assert data["attempts"][0] == {
        "campus": "seoul",
        "code": "NOT_SUBSCRIBED",
        "reason": "구매하기 페이지",
        "url": "https://example.org/s",
    }
    assert data["alternatives"] == []
    assert "제목" in to_json(r)  # 한글을 이스케이프하지 않는다


def test_render_ok():
    r = Result(code=Code.OK, doi="10.1/x", campus="seoul", pdf_url="https://e.org/x.pdf")
    out = render_text(r, labels=LABELS)
    assert "서울" in out and "https://e.org/x.pdf" in out


def test_render_open_access():
    out = render_text(Result(code=Code.OPEN_ACCESS, doi="10.1/x", pdf_url="https://oa/x.pdf"))
    assert "공개" in out and "https://oa/x.pdf" in out


def test_render_not_subscribed():
    r = Result(
        code=Code.NOT_SUBSCRIBED,
        doi="10.1/x",
        publisher="Wiley",
        journal="J. Test",
        attempts=(
            Attempt("seoul", Code.NOT_SUBSCRIBED, "구독 범위 밖"),
            Attempt("erica", Code.NOT_SUBSCRIBED),
        ),
        alternatives=DEFAULT_ALTERNATIVES,
    )
    out = render_text(r, labels=LABELS)
    assert "Wiley" in out and "J. Test" in out
    assert "서울: NOT_SUBSCRIBED (구독 범위 밖)" in out and "ERICA: NOT_SUBSCRIBED" in out
    for alt in DEFAULT_ALTERNATIVES:
        assert alt in out


def test_render_auth_failed():
    out = render_text(Result(code=Code.AUTH_FAILED, doi="10.1/x", reason="2단계 인증 필요"))
    assert "2단계 인증 필요" in out and "doi-get vault set" in out


def test_render_blocked():
    out = render_text(Result(code=Code.BLOCKED, doi="10.1/x", reason="캡차"))
    assert "캡차" in out and "잠시 뒤" in out


def test_render_not_found():
    out = render_text(Result(code=Code.NOT_FOUND, doi="10.1/x", reason="PDF 위치 없음"))
    assert "DOI가 맞는지" in out and "지원하지 않는 출판사" in out


def test_render_error_verbose_hint():
    r = Result(code=Code.ERROR, doi="10.1/x", reason="연결 끊김")
    assert "--verbose" in render_text(r)
    assert "--verbose" not in render_text(r, verbose=True)


def test_render_verbose_shows_attempts():
    r = Result(
        code=Code.BLOCKED,
        doi="10.1/x",
        attempts=(Attempt("seoul", Code.BLOCKED, "캡차", "https://e.org/p"),),
    )
    assert "시도한 경로" not in render_text(r)
    assert "https://e.org/p" in render_text(r, verbose=True)
