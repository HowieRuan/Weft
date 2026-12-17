# doctor.ps1 — read-only health check for a hub or node.
#
# Checks: config, heartbeat freshness, queue counts, runner process, agent port,
# gateway health endpoints, tailnet reachability. Never writes or restarts.
#
# Usage:
#   .\scripts\doctor.ps1 -Config .\config\weft.config.json
#   .\scripts\doctor.ps1 -Config .\config\weft.config.json -PeerAddress 100.64.0.2

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [string]$PeerAddress = '',
    [int]$AgentPort = 8791,
    [int]$GatewayPort = 8793
)

$ErrorActionPreference = 'Continue'
. (Join-Path $RepoRoot 'tools\common\weft.ps1')

if (-not $Config) { $Config = Join-Path $RepoRoot 'config\weft.config.json' }
$results = New-Object System.Collections.Generic.List[object]
function Check([string]$name, [bool]$ok, [string]$detail) {
    $results.Add([pscustomobject]@{ Check = $name; Result = $(if ($ok) { 'PASS' } else { 'FAIL' }); Detail = $detail })
}

if (Test-Path $Config) {
    $cfg = Get-WeftConfig -Path $Config
    Check 'config' $true $Config
} else {
    Check 'config' $false "missing: $Config (copy config/weft.config.example.json)"
    $cfg = Get-WeftConfig
}

$hbDir = Join-Path $cfg.dropbox 'heartbeat'
$hbFile = Join-Path $hbDir ($env:COMPUTERNAME.ToLower() + '.json')
if (Test-Path $hbFile) {
    $ageMin = ((Get-Date) - (Get-Item $hbFile).LastWriteTime).TotalMinutes
    Check 'heartbeat' ($ageMin -lt 5) ("age=" + [math]::Round($ageMin, 1) + ' min')
} else {
    Check 'heartbeat' $false "missing $hbFile (task not installed or Syncthing not running)"
}

foreach ($q in @(@{ n = 'ops in'; p = (Join-Path $cfg.dropbox 'ops\in') },
                 @{ n = 'ops out'; p = (Join-Path $cfg.dropbox 'ops\out') },
                 @{ n = 'jobs in'; p = (Join-Path $cfg.dropbox 'jobs\in') },
                 @{ n = 'jobs out'; p = (Join-Path $cfg.dropbox 'jobs\out') })) {
    if (Test-Path $q.p) {
        $c = (Get-ChildItem $q.p -Filter *.json -File -ErrorAction SilentlyContinue | Measure-Object).Count
        Check $q.n $true "$c files"
    } else {
        Check $q.n $false "missing $($q.p)"
    }
}

$runner = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*job_runner.ps1*' }
Check 'job runner' ([bool]$runner) $(if ($runner) { 'pid=' + ($runner | Select-Object -First 1).ProcessId } else { 'not running' })

Check "agent port $AgentPort" (Test-WeftPort -Port $AgentPort) "$AgentPort on 127.0.0.1"
Check "gateway port $GatewayPort" (Test-WeftPort -Port $GatewayPort) "$GatewayPort on 127.0.0.1"
if (Test-WeftPort -Port $GatewayPort) {
    try {
        $h = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$GatewayPort/__health" -TimeoutSec 6
        Check 'gateway health' ($h.StatusCode -eq 200) $h.Content
    } catch { Check 'gateway health' $false $_.Exception.Message }
}

if ($PeerAddress) {
    Check "peer $PeerAddress agent" (Test-WeftPort -Port $AgentPort -TargetHost $PeerAddress) "$PeerAddress`:$AgentPort"
    Check "peer $PeerAddress dsh" (Test-WeftPort -Port ([int]$cfg.dshPort) -TargetHost $PeerAddress) "$PeerAddress`:$($cfg.dshPort)"
}

$results | Format-Table -AutoSize | Out-String -Width 200
$failed = ($results | Where-Object { $_.Result -eq 'FAIL' }).Count
Write-Host ("summary: " + $results.Count + ' checks, ' + $failed + ' failed')
exit $(if ($failed -gt 0) { 1 } else { 0 })
