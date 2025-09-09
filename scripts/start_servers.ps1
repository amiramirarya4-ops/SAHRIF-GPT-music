$ErrorActionPreference = 'Stop'
$env:PYTHONUNBUFFERED = '1'

$python = "venv\Scripts\python.exe"

$cmd1 = "$env:REDIS_URL='memory://'; & `"$python`" -m uvicorn download_bot_system:download_app --host 127.0.0.1 --port 8003"
$p1 = Start-Process -PassThru -FilePath "powershell.exe" -ArgumentList @('-NoProfile','-Command',$cmd1)
Start-Sleep -Seconds 1
$p2 = Start-Process -PassThru -FilePath $python -ArgumentList @('-m','uvicorn','final_music_bot:app','--host','127.0.0.1','--port','8000')

"{0}`n{1}" -f $p1.Id, $p2.Id | Set-Content -Path servers.pids
Write-Output ("Started servers. PIDs: {0}, {1}" -f $p1.Id, $p2.Id)
