# paperparse 앱 켜기: 서버(paperparse serve)가 없으면 숨겨서 띄우고, 브라우저로 연다.
# launch.vbs가 콘솔 창 없이 이 파일을 부른다. 직접: powershell -ExecutionPolicy Bypass -File launch.ps1 [-Port 8765]
param([int]$Port = 8765, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$url = "http://127.0.0.1:$Port/"

function Test-Health {
  try { return [bool](Invoke-RestMethod -Uri ($url + 'api/health') -TimeoutSec 2).ok } catch { return $false }
}
function Show-Message([string]$text) {
  Add-Type -AssemblyName PresentationFramework
  [System.Windows.MessageBox]::Show($text, 'paperparse') | Out-Null
}
function Test-AppDeps([string]$py) {
  # Start-Process는 인자를 공백으로 이어 붙이므로 코드 문자열을 따옴표로 감싼다
  $p = Start-Process -FilePath $py -ArgumentList '-c "import fastapi, uvicorn, filelock, multipart, paperparse.app.server"' -WindowStyle Hidden -Wait -PassThru
  return $p.ExitCode -eq 0
}

if (-not (Test-Health)) {
  $py = @("$repo\.envs\base\Scripts\python.exe", "$repo\.venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $py) { Show-Message "Python 환경(.envs\base)이 없습니다. README의 '설치'를 먼저 하세요."; exit 1 }
  if (-not (Test-AppDeps $py)) {
    # pyproject.toml이 바뀌어 앱 패키지(fastapi 등)가 아직 없으면 한 번 설치한다
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) { Start-Process -FilePath $uv.Source -ArgumentList @('pip', 'install', '-p', $py, '-e', $repo) -WindowStyle Hidden -Wait | Out-Null }
    if (-not (Test-AppDeps $py)) {
      Show-Message "앱에 필요한 패키지가 없습니다. 터미널에서 다음을 실행하세요:`n`nuv pip install -p `"$py`" -e `"$repo`""
      exit 1
    }
  }
  $dataHome = if ($env:PAPERPARSE_HOME) { $env:PAPERPARSE_HOME } else { Join-Path $repo 'library' }
  New-Item -ItemType Directory -Force -Path $dataHome | Out-Null
  $log = Join-Path $dataHome 'server.log'
  Start-Process -FilePath $py -ArgumentList @('-X', 'utf8', '-m', 'paperparse', 'serve', '--port', "$Port") `
    -WorkingDirectory $repo -WindowStyle Hidden -RedirectStandardOutput $log -RedirectStandardError "$log.err"
  $ok = $false
  for ($i = 0; $i -lt 120; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-Health) { $ok = $true; break }
  }
  if (-not $ok) { Show-Message "서버가 켜지지 않았습니다. 기록: $log.err"; exit 1 }
}
if (-not $NoBrowser) { Start-Process $url }
