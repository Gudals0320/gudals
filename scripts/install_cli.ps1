<#
.SYNOPSIS
  Put the parse-cli command on PATH for this user: writes a small parse-cli.cmd shim.

.DESCRIPTION
  The shim runs "<python> -X utf8 -m paperparse.agentcli %*". By default <python> is this repository's
  .envs\base\Scripts\python.exe and the shim goes to %USERPROFILE%\.local\bin (already on PATH here).
  The script never replaces a parse-cli.cmd it did not write (unless -Force).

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
$Marker = "paperparse.agentcli"

function Test-Ours([string]$Path) {
  return (Test-Path $Path) -and ((Get-Content -Raw $Path) -match [regex]::Escape($Marker))
}

if ($Uninstall) {
  if (-not (Test-Path $Shim)) { Write-Output "nothing to remove: $Shim"; exit 0 }
  if (-not (Test-Ours $Shim)) { Write-Error "$Shim was not written by install_cli.ps1; not removing it." }
  Remove-Item $Shim
  Write-Output "removed $Shim"
  exit 0
}

if (-not (Test-Path $Python)) {
  Write-Error "python not found: $Python (create .envs\base first, see README, or pass -Python)"
}
& $Python -c "import paperparse.agentcli" 2>$null
if ($LASTEXITCODE -ne 0) {
  Write-Error "paperparse is not installed for $Python (run: uv pip install -p $Python -e $Repo)"
}
if ((Test-Path $Shim) -and -not $Force -and -not (Test-Ours $Shim)) {
  Write-Error "$Shim exists and was not written by install_cli.ps1; pass -Force to replace it."
}
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$PythonFull = (Resolve-Path $Python).Path
$body = "@echo off`r`n" +
        "rem parse-cli shim ($Marker), written by scripts\install_cli.ps1. Remove: install_cli.ps1 -Uninstall`r`n" +
        "`"$PythonFull`" -X utf8 -m $Marker %*`r`n"
[IO.File]::WriteAllText($Shim, $body, (New-Object System.Text.UTF8Encoding $false))
Write-Output "installed $Shim -> $PythonFull"
$onPath = ($env:PATH -split ';') | Where-Object { $_ -and ((Resolve-Path -ErrorAction SilentlyContinue $_).Path -eq (Resolve-Path $BinDir).Path) }
if (-not $onPath) { Write-Output "note: $BinDir is not on PATH; add it to use 'parse-cli' from any shell." }
Write-Output "check: parse-cli version   |   remove: powershell -ExecutionPolicy Bypass -File $PSCommandPath -Uninstall"
