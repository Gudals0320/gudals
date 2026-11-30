from pathlib import Path

import pytest

from doi_get.config import (
    Config,
    ConfigError,
    config_dir,
    config_path,
    load_config,
    parse_config,
    session_dir,
)


def test_dir_override():
    env = {"DOIGET_CONFIG_DIR": "/tmp/x", "APPDATA": "C:/Users/u/AppData/Roaming"}
    assert config_dir(env, "win32") == Path("/tmp/x")


def test_dir_windows():
    env = {"APPDATA": "C:/Users/u/AppData/Roaming"}
    assert config_dir(env, "win32") == Path("C:/Users/u/AppData/Roaming/doi-get")


def test_dir_xdg():
    assert config_dir({"XDG_CONFIG_HOME": "/home/u/.cfg"}, "linux") == Path("/home/u/.cfg/doi-get")


def test_dir_default_posix():
    assert config_dir({}, "darwin") == Path.home() / ".config" / "doi-get"


def test_session_and_config_path():
    env = {"DOIGET_CONFIG_DIR": "/c"}
    assert session_dir(env) == Path("/c/session")
    assert config_path(env) == Path("/c/config.toml")


def test_missing_file_gives_defaults(tmp_path):
    cfg = load_config(tmp_path / "none.toml")
    assert cfg == Config()
    assert cfg.campus_order == ("seoul", "erica")
    assert cfg.open_access is True
    assert cfg.unpaywall_email is None
    assert cfg.request_interval == (3.0, 5.0)
    assert cfg.download_dir is None


def test_default_path_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DOIGET_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text("open_access = false\n", encoding="utf-8")
    assert load_config().open_access is False


def test_full_file(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(
        'campus_order = ["erica"]\n'
        "open_access = false\n"
        'unpaywall_email = "me@example.org"\n'
        "request_interval = [4, 6.5]\n"
        'download_dir = "~/papers"\n',
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.campus_order == ("erica",)
    assert cfg.open_access is False
    assert cfg.unpaywall_email == "me@example.org"
    assert cfg.request_interval == (4.0, 6.5)
    assert cfg.download_dir == Path("~/papers").expanduser()


def test_unknown_key():
    with pytest.raises(ConfigError, match="모르는 키 'campus'"):
        parse_config({"campus": "seoul"})


@pytest.mark.parametrize(
    ("data", "key"),
    [
        ({"campus_order": []}, "campus_order"),
        ({"campus_order": ["busan"]}, "campus_order"),
        ({"campus_order": ["seoul", "seoul"]}, "campus_order"),
        ({"campus_order": "seoul"}, "campus_order"),
        ({"open_access": "yes"}, "open_access"),
        ({"unpaywall_email": "nobody"}, "unpaywall_email"),
        ({"unpaywall_email": 3}, "unpaywall_email"),
        ({"request_interval": [5, 3]}, "request_interval"),
        ({"request_interval": [-1, 3]}, "request_interval"),
        ({"request_interval": [3]}, "request_interval"),
        ({"request_interval": [True, 3]}, "request_interval"),
        ({"request_interval": 3}, "request_interval"),
        ({"download_dir": ""}, "download_dir"),
    ],
)
def test_bad_values(data, key):
    with pytest.raises(ConfigError, match=f"{key}: .*받은 값"):
        parse_config(data)


def test_all_errors_reported():
    with pytest.raises(ConfigError) as e:
        parse_config({"x": 1, "open_access": 1, "request_interval": [9, 1]})
    msg = str(e.value)
    assert "'x'" in msg and "open_access" in msg and "request_interval" in msg


def test_bad_toml(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("open_access = \n", encoding="utf-8")
    with pytest.raises(ConfigError, match="TOML"):
        load_config(p)
