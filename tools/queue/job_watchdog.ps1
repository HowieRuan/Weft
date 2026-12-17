# job_watchdog.ps1 — keep the file-bus job runner alive.
#
# Runs every 2 minutes from a scheduled task. Starts the runner if no live
# process is found. It never kills a running runner (a hanging job is the
# runner's own timeout problem, not the watchdog's).
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File job_watchdog.ps1 `
#       -Config .\config\weft.config.json

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$JobsRoot = '',
    [string]$RunnerScript = ''
)

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')

$cfg = Get-WeftConfig -Path $Config
if (-not $JobsRoot) { $JobsRoot = Join-Path $cfg.dropbox 'jobs' }
if (-not $RunnerScript) { $RunnerScript = Join-Path $PSScriptRoot 'job_runner.ps1' }

$logDir = Join-Path $JobsRoot 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
$log = Join-Path $logDir 'watchdog.log'

$live = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*$([IO.Path]::GetFileName($RunnerScript))*" }

if ($live) {
    Write-WeftLog -Path $log -Message ("runner alive pid=" + ($live | Select-Object -First 1).ProcessId)
    exit 0
}

Write-WeftLog -Path $log -Message 'runner not running; starting'
$runnerArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
                '-File', $RunnerScript)
if ($Config) { $runnerArgs += @('-Config', $Config) }
if ($JobsRoot) { $runnerArgs += @('-JobsRoot', $JobsRoot) }
Start-Process -FilePath 'powershell.exe' -ArgumentList $runnerArgs -WindowStyle Hidden
exit 0
