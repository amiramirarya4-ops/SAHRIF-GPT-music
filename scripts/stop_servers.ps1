$ErrorActionPreference = 'Continue'
if (Test-Path servers.pids) {
  $pids = Get-Content servers.pids
  foreach ($pid in $pids) {
    try { Stop-Process -Id ([int]$pid) -Force } catch {}
  }
  Remove-Item servers.pids -Force
  Write-Output "Stopped servers."
} else {
  Write-Output "No servers.pids file found."
}

