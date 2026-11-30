import pytest

from doi_get.config import Config
from doi_get.pipeline import NOT_IMPLEMENTED, Access, Paper, Stages, StageVerdict, run
from doi_get.redact import register_secret
from doi_get.verdict import DEFAULT_ALTERNATIVES, Code

PAPER = Paper(doi="10.1/x", publisher="Elsevier", journal="J", title="T", url="https://e.org/x")


def resolve(doi):
    return PAPER


def no_oa(paper):
    return None


class FakeAccess:
    """캠퍼스별로 정해 둔 결과를 내고 불린 순서를 기록한다."""

    def __init__(self, **outcomes):
        self.outcomes = outcomes
        self.calls = []

    def __call__(self, paper, campus):
        self.calls.append(campus)
        out = self.outcomes[campus]
        if isinstance(out, BaseException):
            raise out
        return out


def stages(access, oa=no_oa):
    return Stages(resolve=resolve, open_access=oa, access=access)


CFG = Config()


def test_open_access_skips_campuses():
    access = FakeAccess()
    r = run("10.1/x", stages(access, oa=lambda p: "https://oa/x.pdf"), config=CFG)
    assert r.code is Code.OPEN_ACCESS
    assert r.pdf_url == "https://oa/x.pdf"
    assert access.calls == [] and r.attempts == ()
    assert r.publisher == "Elsevier"


def test_open_access_disabled_skips_finder():
    def boom(paper):
        raise AssertionError("불리면 안 된다")

    access = FakeAccess(seoul=Access(Code.OK, pdf_url="https://e.org/x.pdf"))
    r = run("10.1/x", stages(access, oa=boom), config=Config(open_access=False))
    assert r.code is Code.OK


def test_seoul_ok():
    access = FakeAccess(seoul=Access(Code.OK, url="https://p/x", pdf_url="https://p/x.pdf"))
    r = run("10.1/x", stages(access), config=CFG)
    assert (r.code, r.campus, r.pdf_url) == (Code.OK, "seoul", "https://p/x.pdf")
    assert access.calls == ["seoul"]


def test_ok_falls_back_to_opened_url():
    access = FakeAccess(seoul=Access(Code.OK, url="https://p/x.pdf"))
    assert run("10.1/x", stages(access), config=CFG).pdf_url == "https://p/x.pdf"


def test_not_subscribed_moves_to_erica():
    access = FakeAccess(
        seoul=Access(Code.NOT_SUBSCRIBED, "구매하기", url="https://s/x"),
        erica=Access(Code.OK, pdf_url="https://e/x.pdf"),
    )
    r = run("10.1/x", stages(access), config=CFG)
    assert (r.code, r.campus) == (Code.OK, "erica")
    assert access.calls == ["seoul", "erica"]
    assert [(a.campus, a.code, a.reason, a.url) for a in r.attempts] == [
        ("seoul", Code.NOT_SUBSCRIBED, "구매하기", "https://s/x"),
        ("erica", Code.OK, None, None),
    ]


@pytest.mark.parametrize("code", [Code.AUTH_FAILED, Code.BLOCKED, Code.NOT_FOUND, Code.ERROR])
def test_other_codes_stop_immediately(code):
    access = FakeAccess(seoul=Access(code, "이유"), erica=Access(Code.OK))
    r = run("10.1/x", stages(access), config=CFG)
    assert (r.code, r.reason) == (code, "이유")
    assert access.calls == ["seoul"]


def test_all_not_subscribed():
    access = FakeAccess(seoul=Access(Code.NOT_SUBSCRIBED), erica=Access(Code.NOT_SUBSCRIBED))
    r = run("10.1/x", stages(access), config=CFG)
    assert r.code is Code.NOT_SUBSCRIBED
    assert r.alternatives == DEFAULT_ALTERNATIVES
    assert len(r.attempts) == 2
    assert (r.publisher, r.journal) == ("Elsevier", "J")


@pytest.mark.parametrize("campus", ["seoul", "erica"])
def test_single_campus(campus):
    access = FakeAccess(seoul=Access(Code.NOT_SUBSCRIBED), erica=Access(Code.NOT_SUBSCRIBED))
    r = run("10.1/x", stages(access), config=CFG, campus=campus)
    assert access.calls == [campus]
    assert r.code is Code.NOT_SUBSCRIBED


def test_campus_order_from_config():
    access = FakeAccess(seoul=Access(Code.OK), erica=Access(Code.NOT_SUBSCRIBED))
    r = run("10.1/x", stages(access), config=Config(campus_order=("erica", "seoul")))
    assert access.calls == ["erica", "seoul"] and r.campus == "seoul"


def test_campus_exception_is_error():
    access = FakeAccess(seoul=RuntimeError("연결 끊김"), erica=Access(Code.OK))
    r = run("10.1/x", stages(access), config=CFG)
    assert r.code is Code.ERROR and "연결 끊김" in r.reason
    assert access.calls == ["seoul"]
    assert r.attempts[0].code is Code.ERROR


def test_campus_stage_verdict():
    access = FakeAccess(
        seoul=StageVerdict(Code.NOT_SUBSCRIBED, "구독 범위 밖"), erica=Access(Code.OK)
    )
    r = run("10.1/x", stages(access), config=CFG)
    assert r.code is Code.OK and r.attempts[0].reason == "구독 범위 밖"


def test_resolver_not_found():
    def missing(doi):
        raise StageVerdict(Code.NOT_FOUND, "DOI가 없음")

    r = run(" 10.1/none ", Stages(resolve=missing), config=CFG)
    assert (r.code, r.reason, r.doi) == (Code.NOT_FOUND, "DOI가 없음", "10.1/none")


def test_resolver_exception_is_error():
    def broken(doi):
        raise ValueError("나쁜 응답")

    r = run("10.1/x", Stages(resolve=broken), config=CFG)
    assert r.code is Code.ERROR and r.reason == "ValueError: 나쁜 응답"


def test_open_access_exception_is_error():
    def broken(paper):
        raise TimeoutError()

    r = run("10.1/x", stages(FakeAccess(), oa=broken), config=CFG)
    assert (r.code, r.reason) == (Code.ERROR, "TimeoutError")
    assert r.title == "T"


def test_error_reason_is_redacted():
    register_secret("hunter2")
    access = FakeAccess(seoul=RuntimeError("password=hunter2 거부"))
    r = run("10.1/x", stages(access), config=CFG)
    assert "hunter2" not in r.reason


def test_resolved_doi_is_used():
    r = run(
        "https://doi.org/10.1/X",
        Stages(resolve=lambda d: Paper(doi="10.1/x"), open_access=lambda p: "https://oa"),
        config=CFG,
    )
    assert r.doi == "10.1/x"


@pytest.mark.parametrize(
    ("st", "cfg", "stage"),
    [
        (Stages(), CFG, "DOI 해석"),
        (Stages(resolve=resolve), CFG, "오픈 액세스 확인"),
        (Stages(resolve=resolve, open_access=no_oa), CFG, "캠퍼스 접근"),
        (Stages(resolve=resolve), Config(open_access=False), "캠퍼스 접근"),
    ],
)
def test_missing_stage_is_not_implemented(st, cfg, stage):
    r = run("10.1/x", st, config=cfg)
    assert r.code is Code.ERROR
    assert r.reason == f"{stage}: {NOT_IMPLEMENTED}"
