"""scripts/install_cli.ps1: parse-cli.cmd for cmd/PowerShell and an extensionless POSIX shim for Git Bash."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "install_cli.ps1"
PS = shutil.which("powershell") or shutil.which("pwsh")

pytestmark = pytest.mark.skipif(os.name != "nt" or PS is None, reason="Windows PowerShell script")


def _ps(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def _git_bash() -> str | None:
    git = shutil.which("git")
    cands = [Path(git).resolve().parents[1] / "bin" / "bash.exe"] if git else []
    cands.append(Path(r"C:\Program Files\Git\bin\bash.exe"))
    return next((str(c) for c in cands if c.exists()), None)


@pytest.fixture
def installed(tmp_path):
    bin_dir = tmp_path / "bin dir"  # a space on purpose
    r = _ps("-BinDir", str(bin_dir), "-Python", sys.executable)
    assert r.returncode == 0, r.stdout + r.stderr
    return bin_dir


def test_writes_both_shims(installed):
    cmd, sh = installed / "parse-cli.cmd", installed / "parse-cli"
    assert cmd.is_file() and sh.is_file()
    body = sh.read_bytes()
    assert body.startswith(b"#!/bin/sh\n") and b"\r" not in body
    assert b"paperparse.agentcli" in body and b'"$@"' in body
    assert sys.executable.replace("\\", "/").encode() in body


def _env(bin_dir: Path) -> dict:
    return {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", "")}


def test_cmd_runs_the_cmd_shim(installed):
    bat = installed.parent / "t.bat"
    bat.write_text("@echo off\r\ncall parse-cli version\r\n", encoding="ascii")
    r = subprocess.run(["cmd", "/c", str(bat)], capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env(installed), timeout=60)
    assert r.returncode == 0 and "parse-cli" in r.stdout, r.stdout + r.stderr


def test_powershell_runs_the_cmd_shim(installed):
    r = subprocess.run([PS, "-NoProfile", "-Command", "(Get-Command parse-cli).Source; parse-cli version"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env(installed), timeout=60)
    assert r.returncode == 0, r.stderr
    first = r.stdout.splitlines()[0]
    assert first.lower().endswith("parse-cli.cmd"), r.stdout  # the extensionless shim is ignored by PowerShell
    assert "parse-cli 0" in r.stdout


def test_git_bash_finds_extensionless_shim(installed):
    bash = _git_bash()
    if bash is None:
        pytest.skip("Git Bash not installed")
    script = ('export PATH="$(cygpath -u "$BIN"):$PATH"; command -v parse-cli; '
              "parse-cli version; parse-cli read \"a b's \\$x\" --json")
    r = subprocess.run([bash, "-c", script], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                       env={**os.environ, "BIN": str(installed)})
    assert "parse-cli 0" in r.stdout, r.stdout + r.stderr
    assert "a b's $x" in r.stdout  # arguments reach python unchanged (spaces, quotes, $)


def test_uninstall_removes_both_but_not_foreign(installed):
    foreign = installed / "parse-cli"
    foreign.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    r = _ps("-BinDir", str(installed), "-Uninstall")
    assert r.returncode == 0, r.stderr
    assert not (installed / "parse-cli.cmd").exists()
    assert foreign.exists()  # not written by the script: kept
    foreign.unlink()
    _ps("-BinDir", str(installed), "-Python", sys.executable)
    r = _ps("-BinDir", str(installed), "-Uninstall")
    assert not (installed / "parse-cli").exists() and not (installed / "parse-cli.cmd").exists()


def test_refuses_to_replace_foreign_shim(tmp_path):
    bin_dir = tmp_path / "b"
    bin_dir.mkdir()
    (bin_dir / "parse-cli").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    r = _ps("-BinDir", str(bin_dir), "-Python", sys.executable)
    assert r.returncode != 0
    assert (bin_dir / "parse-cli").read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"
