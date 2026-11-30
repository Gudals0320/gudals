<#
.SYNOPSIS
  Put the parse-cli command on PATH for this user: writes parse-cli.cmd (cmd, PowerShell) and an extensionless
  POSIX shell shim parse-cli (Git Bash, MSYS2, Cygwin: their PATH lookup ignores .cmd files).

.DESCRIPTION
  Both shims run "<python> -X utf8 -m paperparse.agentcli <args>". By default <python> is this repository's
  .envs\base\Scripts\python.exe and the shims go to %USERPROFILE%\.local\bin (already on PATH here).
  cmd.exe and PowerShell only run files whose extension is in PATHEXT, so they ignore the extensionless shim and
  run parse-cli.cmd; bash runs the extensionless one.
  The script never replaces a shim it did not write (unless -Force) and -Uninstall removes only its own shims.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_cli.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_cli.ps1 -Uninstall
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_cli.ps1 -BinDir C:\tmp\bin -Python C:\py\python.exe
#>
param(
  [string]$BinDir = (Join-Path $HOME ".local\bin"),
  [string]$Python = "",
  [switch]$Uninstall,
  [switch]$Force
)
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $Repo ".envs\base\Scripts\python.exe" }
$Shim = Join-Path $BinDir "parse-cli.cmd"
$ShShim = Join-Path $BinDir "parse-cli"
$Shims = @($Shim, $ShShim)
$Marker = "paperparse.agentcli"

function Test-Ours([string]$Path) {
  return (Test-Path -LiteralPath $Path -PathType Leaf) -and ((Get-Content -Raw -LiteralPath $Path) -match [regex]::Escape($Marker))
}

if ($Uninstall) {
  $removed = 0
  foreach ($p in $Shims) {
    if (-not (Test-Path -LiteralPath $p)) { continue }
    if (-not (Test-Ours $p)) { Write-Warning "$p was not written by install_cli.ps1; not removing it."; continue }
    Remove-Item -LiteralPath $p
    Write-Output "removed $p"
    $removed++
  }
  if ($removed -eq 0) { Write-Output "nothing to remove in $BinDir" }
  exit 0
}

if (-not (Test-Path $Python)) {
  Write-Error "python not found: $Python (create .envs\base first, see README, or pass -Python)"
}
& $Python -c "import paperparse.agentcli" 2>$null
if ($LASTEXITCODE -ne 0) {
  Write-Error "paperparse is not installed for $Python (run: uv pip install -p $Python -e $Repo)"
}
foreach ($p in $Shims) {
  if ((Test-Path -LiteralPath $p) -and -not $Force -and -not (Test-Ours $p)) {
    Write-Error "$p exists and was not written by install_cli.ps1; pass -Force to replace it."
  }
}
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$PythonFull = (Resolve-Path $Python).Path
$utf8 = New-Object System.Text.UTF8Encoding $false
$body = "@echo off`r`n" +
        "rem parse-cli shim ($Marker), written by scripts\install_cli.ps1. Remove: install_cli.ps1 -Uninstall`r`n" +
        "`"$PythonFull`" -X utf8 -m $Marker %*`r`n"
[IO.File]::WriteAllText($Shim, $body, $utf8)
# POSIX sh shim: LF line ends, forward slashes (Git Bash/MSYS accept C:/...), arguments passed through unchanged.
$PyPosix = $PythonFull -replace '\\', '/'
$sh = "#!/bin/sh`n" +
      "# parse-cli shim ($Marker), written by scripts/install_cli.ps1. Remove: install_cli.ps1 -Uninstall`n" +
      "exec `"$PyPosix`" -X utf8 -m $Marker `"`$@`"`n"
[IO.File]::WriteAllText($ShShim, $sh, $utf8)
Write-Output "installed $Shim and $ShShim (bash) -> $PythonFull"
$onPath = ($env:PATH -split ';') | Where-Object { $_ -and ((Resolve-Path -ErrorAction SilentlyContinue $_).Path -eq (Resolve-Path $BinDir).Path) }
if (-not $onPath) { Write-Output "note: $BinDir is not on PATH; add it to use 'parse-cli' from any shell." }
Write-Output "check: parse-cli version   |   remove: powershell -ExecutionPolicy Bypass -File $PSCommandPath -Uninstall"
