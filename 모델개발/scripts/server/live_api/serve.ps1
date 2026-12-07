. 'D:\PProjectRuntime\env.ps1'
Set-Location -LiteralPath 'D:\P실무\모델개발'
$env:PYTHONPATH='D:\P실무\모델개발'
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='2'
$root = 'D:\P실무\작업기록\CycleOn_최종모델_API_20261126'
$log = Join-Path $root 'serve.log'
$logs = Join-Path $root 'logs'
# Create this file to stop the service on purpose; otherwise every exit is restarted.
$stopFile = Join-Path $root 'runtime\STOP_SERVICE'
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Write-Supervisor([string]$text) {
    Add-Content -LiteralPath (Join-Path $logs 'supervisor.log') -Value ((Get-Date -Format o) + ' ' + $text) -Encoding UTF8
}

# Supervisor loop (2026-12-07): the scheduled task only starts at boot/logon, so a crashed or
# watchdog-stopped API stayed down. Restart the Python process here instead of relying on the task.
$code = 0
while (-not (Test-Path -LiteralPath $stopFile)) {
    # Keep the previous run's log: a restart would otherwise overwrite the crash evidence.
    if (Test-Path -LiteralPath $log) {
        Move-Item -LiteralPath $log -Destination (Join-Path $logs ('serve_' + (Get-Date -Format 'yyyyMMddTHHmmss') + '.log'))
    }
    Write-Supervisor 'start'
    $started = Get-Date
    & 'D:\P실무\모델개발\.venv\Scripts\python.exe' -B -m cycleon.live_api.host --work (Join-Path $root 'runtime') --port 18101 *> $log
    $code = $LASTEXITCODE
    $ran = ((Get-Date) - $started).TotalSeconds
    Write-Supervisor ('exit code=' + $code + ' ran_seconds=' + [int]$ran)
    # Back off when the process dies immediately (port or lock still held, bad config).
    if ($ran -lt 120) { Start-Sleep -Seconds 60 } else { Start-Sleep -Seconds 10 }
}
Write-Supervisor 'stop file present; supervisor exiting'
exit $code
