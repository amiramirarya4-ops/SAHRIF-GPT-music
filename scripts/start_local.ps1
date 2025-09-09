$ErrorActionPreference = 'Stop'

function Import-DotEnv {
  param([string]$Path = '.env')
  if (-not (Test-Path $Path)) { return }
  Get-Content -Path $Path | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith('#') -or -not $line.Contains('=')) { return }
    $k,$v = $line.Split('=',2)
    Set-Item -Path ("Env:" + $k) -Value $v
  }
}

function Resolve-Python {
  if ($env:VIRTUAL_ENV -and (Test-Path (Join-Path $env:VIRTUAL_ENV 'Scripts/python.exe'))) {
    return (Join-Path $env:VIRTUAL_ENV 'Scripts/python.exe')
  }
  elseif (Test-Path '.\venv\Scripts\python.exe') { return '.\venv\Scripts\python.exe' }
  else { return 'python' }
}

Write-Host 'Loading .env...'
Import-DotEnv '.env'

if (-not $env:DATABASE_URL) { $env:DATABASE_URL = 'postgresql://musicbot:password@localhost:5432/musicbot' }
if (-not $env:REDIS_URL) { $env:REDIS_URL = 'redis://localhost:6379/0' }
if (-not $env:DOWNLOAD_BOT_URL) { $env:DOWNLOAD_BOT_URL = 'http://127.0.0.1:8003' }
if (-not $env:WORKER_SHARDS) { $env:WORKER_SHARDS = '3' }
if (-not $env:CELERY_QUEUE_PREFIX) { $env:CELERY_QUEUE_PREFIX = 'q_worker_' }
if (-not $env:CELERY_EAGER) { $env:CELERY_EAGER = '1' } # ساده‌سازی اجرا: وظایف داخل Dispatcher اجرا می‌شوند

$py = Resolve-Python

Write-Host 'Starting Download Bot API (8003)...'
Start-Process -WindowStyle Minimized powershell -ArgumentList "-NoProfile -Command `"& '$py' -m uvicorn download_bot_system:download_app --host 127.0.0.1 --port 8003 --reload`""

Start-Sleep -Seconds 1
Write-Host 'Starting Main API (8000)...'
Start-Process -WindowStyle Minimized powershell -ArgumentList "-NoProfile -Command `"& '$py' -m uvicorn final_music_bot:app --host 127.0.0.1 --port 8000 --reload`""

Start-Sleep -Seconds 1
Write-Host 'Starting Telegram Poller...'
Start-Process -WindowStyle Minimized powershell -ArgumentList "-NoProfile -Command `"& '$py' poller.py`""

if ($env:CELERY_EAGER -eq '1') {
  Write-Host 'CELERY_EAGER=1 -> skipping Celery workers (Dispatcher runs tasks).'
}
else {
  Write-Host 'Starting Celery workers (solo pool)...'
  Start-Process -WindowStyle Minimized powershell -ArgumentList "-NoProfile -Command `"& '$py' -m celery -A tasks.celery_app worker --loglevel=info --pool=solo -Q q_worker_1 -n w1@%COMPUTERNAME%`""
  Start-Process -WindowStyle Minimized powershell -ArgumentList "-NoProfile -Command `"& '$py' -m celery -A tasks.celery_app worker --loglevel=info --pool=solo -Q q_worker_2 -n w2@%COMPUTERNAME%`""
  Start-Process -WindowStyle Minimized powershell -ArgumentList "-NoProfile -Command `"& '$py' -m celery -A tasks.celery_app worker --loglevel=info --pool=solo -Q q_worker_3 -n w3@%COMPUTERNAME%`""
}

Write-Host "\nAll processes launched."
Write-Host "- API:        http://127.0.0.1:8000"
Write-Host "- Dispatcher: http://127.0.0.1:8003"
Write-Host "Note: To stop, close the opened windows."





