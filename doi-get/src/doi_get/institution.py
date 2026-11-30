"""기관 설정 읽기: 도서관 API 주소, 지점 값, 학외접속 주소 틀.

기관마다 다른 값은 패키지에 실은 institutions/*.toml에만 둔다.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from typing import Any
from urllib.parse import quote

PACKAGE = "doi_get"
FOLDER = "institutions"
LIBRARY_KINDS = frozenset({"pyxis"})


class InstitutionError(Exception):
    """기관 설정이 틀렸거나 없을 때. 메시지에 무엇이 틀렸는지 담는다."""


@dataclass(frozen=True)
class Pages:
    """학외접속(OpenAthens) 화면을 알아보는 문구와 주소. 문구는 제목·보이는 글에서 찾는다."""

    not_found: tuple[str, ...] = ()  # 모르는 출판사 주소에 내는 화면
    login: tuple[str, ...] = ()  # 세션이 없어 로그인으로 떨어진 화면
    login_urls: tuple[str, ...] = ()  # 로그인 화면 주소의 앞부분


@dataclass(frozen=True)
class Institution:
    campus: str  # seoul, erica
    name: str
    library_kind: str
    api_base: str  # 끝에 / 없음
    login_path: str
    validate_path: str
    token_header: str
    oa_auth_path: str  # {homepage_id}를 채운 경로
    homepage_id: int
    branch_id: int
    return_url_type: str
    redirector: str  # {url} 자리가 있는 학외접속 주소 틀
    pages: Pages = Pages()

    def api_url(self, path: str) -> str:
        return self.api_base + path

    @property
    def login_url(self) -> str:
        return self.api_url(self.login_path)

    @property
    def validate_url(self) -> str:
        return self.api_url(self.validate_path)

    @property
    def oa_auth_url(self) -> str:
        return self.api_url(self.oa_auth_path)

    def redirect_url(self, url: str) -> str:
        """논문 주소를 학외접속 주소로 바꾼다."""
        return self.redirector.replace("{url}", quote(url, safe=""))


_TOP = {"campus": str, "name": str}
_LIBRARY = {
    "kind": str,
    "api_base": str,
    "login_path": str,
    "validate_path": str,
    "token_header": str,
}
_OPENATHENS = {
    "oa_auth_path": str,
    "homepage_id": int,
    "branch_id": int,
    "return_url_type": str,
    "redirector": str,
}
_TABLES = {"library": _LIBRARY, "openathens": _OPENATHENS}
_PAGES = ("not_found", "login", "login_urls")  # [pages]는 없어도 된다


def parse_institution(data: Mapping[str, Any], *, source: str = "기관 설정") -> Institution:
    """toml에서 읽은 값을 확인해 Institution을 만든다. 틀리면 InstitutionError."""
    errors: list[str] = []

    def take(
        table: Mapping[str, Any],
        spec: Mapping[str, type],
        prefix: str,
        also: frozenset = frozenset(),
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in sorted(set(table) - set(spec) - also):
            errors.append(f"모르는 키 '{prefix}{key}'")
        for key, typ in spec.items():
            if key not in table:
                errors.append(f"'{prefix}{key}'가 없습니다")
                continue
            value = table[key]
            ok = isinstance(value, typ) and not isinstance(value, bool)
            if ok and typ is str and not value.strip():
                ok = False
            if not ok:
                kind = "정수" if typ is int else "비어 있지 않은 문자열"
                errors.append(f"'{prefix}{key}'는 {kind}여야 합니다 (받은 값: {value!r})")
                continue
            out[key] = value.strip() if typ is str else value
        return out

    top = take(data, _TOP, "", frozenset(_TABLES) | {"pages"})
    tables: dict[str, dict[str, Any]] = {}
    for name, spec in _TABLES.items():
        table = data.get(name)
        if not isinstance(table, Mapping):
            errors.append(f"[{name}] 표가 없습니다")
            tables[name] = {}
            continue
        tables[name] = take(table, spec, f"{name}.")

    lib, oa = tables["library"], tables["openathens"]
    if "kind" in lib and lib["kind"] not in LIBRARY_KINDS:
        errors.append(
            f"'library.kind'는 {sorted(LIBRARY_KINDS)} 중 하나여야 합니다"
            f" (받은 값: {lib['kind']!r})"
        )
    if "api_base" in lib and not lib["api_base"].startswith("https://"):
        errors.append(
            f"'library.api_base'는 https:// 주소여야 합니다 (받은 값: {lib['api_base']!r})"
        )
    for key in ("login_path", "validate_path"):
        if key in lib and not lib[key].startswith("/"):
            errors.append(f"'library.{key}'는 /로 시작해야 합니다 (받은 값: {lib[key]!r})")
    if "oa_auth_path" in oa:
        path = oa["oa_auth_path"]
        if not path.startswith("/"):
            errors.append(f"'openathens.oa_auth_path'는 /로 시작해야 합니다 (받은 값: {path!r})")
        try:
            oa["oa_auth_path"] = path.format(homepage_id=oa.get("homepage_id", 0))
        except (KeyError, IndexError, ValueError):
            errors.append(
                "'openathens.oa_auth_path'에는 {homepage_id} 말고 다른 자리를 둘 수 없습니다"
                f" (받은 값: {path!r})"
            )
    if "redirector" in oa:
        r = oa["redirector"]
        if not r.startswith("https://") or r.count("{url}") != 1:
            errors.append(
                "'openathens.redirector'는 {url} 자리가 한 번 있는 https:// 주소여야 합니다"
                f" (받은 값: {r!r})"
            )

    pages = _pages(data.get("pages", {}), errors)

    if errors:
        raise InstitutionError(f"{source}: " + "; ".join(errors))
    return Institution(
        campus=top["campus"],
        name=top["name"],
        library_kind=lib["kind"],
        api_base=lib["api_base"].rstrip("/"),
        login_path=lib["login_path"],
        validate_path=lib["validate_path"],
        token_header=lib["token_header"],
        oa_auth_path=oa["oa_auth_path"],
        homepage_id=oa["homepage_id"],
        branch_id=oa["branch_id"],
        return_url_type=oa["return_url_type"],
        redirector=oa["redirector"],
        pages=pages,
    )


def _pages(table: Any, errors: list[str]) -> Pages:
    if not isinstance(table, Mapping):
        errors.append("[pages]는 표여야 합니다")
        return Pages()
    for key in sorted(set(table) - set(_PAGES)):
        errors.append(f"모르는 키 'pages.{key}'")
    out: dict[str, tuple[str, ...]] = {}
    for key in _PAGES:
        value = table.get(key, [])
        if not isinstance(value, list) or any(
            not isinstance(v, str) or not v.strip() for v in value
        ):
            errors.append(f"'pages.{key}'는 비어 있지 않은 문자열의 목록이어야 합니다")
            continue
        out[key] = tuple(v.strip() for v in value)
    return Pages(**out)


def load_all(folder: Any = None) -> dict[str, Institution]:
    """기관 설정 파일을 모두 읽어 캠퍼스 이름으로 묶는다. folder는 시험용."""
    root = resources.files(PACKAGE).joinpath(FOLDER) if folder is None else folder
    found: dict[str, Institution] = {}
    for entry in sorted(root.iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".toml"):
            continue
        source = f"{FOLDER}/{entry.name}"
        try:
            data = tomllib.loads(entry.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as e:
            raise InstitutionError(f"{source}: TOML 형식이 틀렸습니다 ({e})") from e
        inst = parse_institution(data, source=source)
        if inst.campus in found:
            raise InstitutionError(f"{source}: 캠퍼스 '{inst.campus}'가 다른 파일과 겹칩니다")
        found[inst.campus] = inst
    return found


def load_institution(campus: str, folder: Any = None) -> Institution:
    """캠퍼스 이름(seoul, erica)으로 기관 설정을 찾는다."""
    found = load_all(folder)
    try:
        return found[campus]
    except KeyError:
        names = ", ".join(sorted(found)) or "없음"
        raise InstitutionError(
            f"캠퍼스 '{campus}'의 기관 설정이 없습니다 (있는 것: {names})"
        ) from None
