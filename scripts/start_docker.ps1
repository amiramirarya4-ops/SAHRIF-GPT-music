$ErrorActionPreference = 'Stop'
Write-Host 'Building images...'
docker compose build

Write-Host 'Starting Redis and Postgres...'
docker compose up -d redis db

# Ensure sessions volume exists
if (-not (Test-Path -Path './sessions')) { New-Item -ItemType Directory -Path './sessions' | Out-Null }

Write-Host 'Starting API, Dispatcher and Poller...'
docker compose up -d download-bot-api app poller

Write-Host 'Starting 3 Telegram workers...'
docker compose up -d celery-worker celery-worker-2 celery-worker-3

Write-Host 'Services:'
docker compose ps

Write-Host "`nHealth checks:"
try { Invoke-RestMethod http://localhost:8003/health | ConvertTo-Json -Depth 3 } catch { Write-Host 'Dispatcher not responding yet.' }
try { Invoke-RestMethod http://localhost:8000/health | ConvertTo-Json -Depth 3 } catch { Write-Host 'API not responding yet.' }

Write-Host "`nTail logs: poller (press Ctrl+C to stop)"
docker compose logs -f poller

