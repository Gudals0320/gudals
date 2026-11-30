"""config.toml 읽기와 사용자 폴더 경로."""

from __future__ import annotations

import os
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

APP_NAME = "doi-get"
CONFIG_FILE = "config.toml"
CAMPUSES: tuple[str, ...] = ("seoul", "erica")
CAMPUS_LABELS: Mapping[str, str] = {"seoul": "서울", "erica": "ERICA"}


class ConfigError(Exception):
    """설정 파일이 틀렸을 때. 메시지에 무엇이 틀렸는지 담는다."""


@dataclass(frozen=True)
class Config:
    campus_order: tuple[str, ...] = CAMPUSES
    open_access: bool = True
    unpaywall_email: str | None = None
    request_interval: tuple[float, float] = (3.0, 5.0)  # 초, (최소, 최대)
    download_dir: Path | None = None  # PDF 저장 폴더(-o가 없을 때). 없으면 OS의 다운로드 폴더
    fallback_browser: str = "auto"  # 차단 대체 경로의 실제 브라우저(auto: 있으면 쓴다, none: 끈다)
    challenge_popup: bool = True  # 사람 확인 동안 실제 브라우저 창을 마우스 옆 작은 창으로 옮긴다


KEYS = frozenset(Config.__dataclass_fields__)


def config_dir(env: Mapping[str, str] | None = None, platform: str | None = None) -> Path:
    """설정 폴더. DOIGET_CONFIG_DIR > Windows %APPDATA% > XDG_CONFIG_HOME > ~/.config."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if override := env.get("DOIGET_CONFIG_DIR"):
        return Path(override)
    if platform == "win32":
        appdata = env.get("APPDATA")
        root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    else:
        xdg = env.get("XDG_CONFIG_HOME")
        root = Path(xdg) if xdg else Path.home() / ".config"
    return root / APP_NAME


def session_dir(env: Mapping[str, str] | None = None, platform: str | None = None) -> Path:
    return config_dir(env, platform) / "session"


def config_path(env: Mapping[str, str] | None = None, platform: str | None = None) -> Path:
    return config_dir(env, platform) / CONFIG_FILE


def load_config(path: Path | None = None) -> Config:
    """파일이 없으면 기본값. 틀리면 ConfigError."""
    path = config_path() if path is None else path
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path}: 읽을 수 없습니다 ({e})") from e
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: TOML 형식이 틀렸습니다 ({e})") from e
    return parse_config(data, source=str(path))


def parse_config(data: Mapping[str, Any], *, source: str = CONFIG_FILE) -> Config:
    errors: list[str] = []
    for key in sorted(set(data) - KEYS):
        errors.append(f"모르는 키 '{key}' (쓸 수 있는 키: {', '.join(sorted(KEYS))})")

    values: dict[str, Any] = {}
    for key, check in _CHECKS.items():
        if key in data:
            try:
                values[key] = check(data[key])
            except ValueError as e:
                errors.append(f"{key}: {e} (받은 값: {data[key]!r})")

    if errors:
        raise ConfigError(f"{source}: " + "; ".join(errors))
    return Config(**values)


def _campus_order(value: Any) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or any(v not in CAMPUSES for v in value)
        or len(set(value)) != len(value)
    ):
        raise ValueError(f"{list(CAMPUSES)} 중에서 겹치지 않게 고른 목록이어야 합니다")
    return tuple(value)


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("true 또는 false여야 합니다")
    return value


def _unpaywall_email(value: Any) -> str:
    if not isinstance(value, str) or "@" not in value.strip():
        raise ValueError("이메일 주소 문자열이어야 합니다")
    return value.strip()


def _request_interval(value: Any) -> tuple[float, float]:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or any(isinstance(v, bool) or not isinstance(v, int | float) for v in value)
    ):
        raise ValueError("[최소, 최대] 초 두 개의 숫자여야 합니다")
    lo, hi = float(value[0]), float(value[1])
    if lo < 0 or lo > hi:
        raise ValueError("0 이상이고 최소가 최대보다 크지 않아야 합니다")
    return (lo, hi)


def _download_dir(value: Any) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("폴더 경로 문자열이어야 합니다")
    return Path(value).expanduser()


def fallback_browsers() -> tuple[str, ...]:
    """fallback_browser에 쓸 수 있는 값: auto, 실제 브라우저 이름들(fetch/real.py의 표), none."""
    from .fetch.real import BUILDERS  # 늦게 읽는다(fetch가 config를 읽으므로)

    return ("auto", *BUILDERS, "none")


def _fallback_browser(value: Any) -> str:
    choices = fallback_browsers()
    if value not in choices:
        raise ValueError(f"{', '.join(map(repr, choices))} 가운데 하나여야 합니다")
    return value


_CHECKS = {
    "campus_order": _campus_order,
    "open_access": _bool,
    "unpaywall_email": _unpaywall_email,
    "request_interval": _request_interval,
    "download_dir": _download_dir,
    "fallback_browser": _fallback_browser,
    "challenge_popup": _bool,
}
