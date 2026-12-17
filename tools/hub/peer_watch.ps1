# peer_watch.ps1 — watch a peer node's liveness from the hub and record outages.
#
# Runs every 3 minutes from a scheduled task. It distinguishes:
#   healthy    heartbeat fresh + agent port up + DSH port up
#   degraded   heartbeat fresh, agent up, DSH down  (restart the DSH only)
#   half-open  heartbeat stale but agent port reachable (Syncthing/agent only)
#   offline    nothing answers
#
# Optional: ntfy topic for alerts (set env NTFY_TOPIC or -NtfyTopic).
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File peer_watch.ps1 `
#       -Config ..\..\config\weft.config.json -PeerName peer-a `
#       -PeerAddress 100.64.0.2 -AgentPort 8791 -DshPort 3081

[CmdletBinding()]
param(
    [string]$Config = '',
    [Parameter(Mandatory)][string]$PeerName,
    [Parameter(Mandatory)][string]$PeerAddress,
    [int]$AgentPort = 8791,
    [int]$DshPort = 3081,
    [string]$NtfyTopic = '',
    [switch]$ReadOnly
)

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')

$cfg = Get-WeftConfig -Path $Config
if (-not (Test-WeftSafeId $PeerName)) { throw "invalid PeerName: $PeerName" }
$watchDir = Join-Path $cfg.stateDir 'peer-watch'
if (-not (Test-Path $watchDir)) { New-Item -ItemType Directory -Force -Path $watchDir | Out-Null }
$stateFile = Join-Path $watchDir "$PeerName.json"
$logFile = Join-Path $watchDir "$PeerName.log"
if (-not $NtfyTopic) { $NtfyTopic = [string]$env:NTFY_TOPIC }

function Log([string]$m) { Write-WeftLog -Path $logFile -Message $m }

$agentUp = Test-WeftPort -Port $AgentPort -TargetHost $PeerAddress
$dshUp = Test-WeftPort -Port $DshPort -TargetHost $PeerAddress

# Heartbeat freshness comes from the synced heartbeat folder (if present).
$hbFile = Join-Path (Join-Path $cfg.dropbox 'heartbeat') ($PeerName.ToLower() + '.json')
$hbAgeMin = 9999.0
if (Test-Path $hbFile) {
    $hbAgeMin = ((Get-Date) - (Get-Item $hbFile).LastWriteTime).TotalMinutes
}

$state = 'offline'
$detail = "agent=$agentUp dsh=$dshUp hb_age_min=$([math]::Round($hbAgeMin,1))"
if ($hbAgeMin -lt 3 -and $agentUp -and $dshUp) { $state = 'healthy' }
elseif ($hbAgeMin -lt 3 -and $agentUp -and -not $dshUp) { $state = 'degraded' }
elseif ($agentUp -or $dshUp) { $state = 'half-open' }

$prev = if (Test-Path $stateFile) { (Get-Content $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json).state } else { '' }
$snapshot = [ordered]@{
    schema = 1; peer = $PeerName; address = $PeerAddress; state = $state; detail = $detail
    at = (Get-Date).ToString('o'); previous = $prev
}
if (-not $ReadOnly) { Write-WeftJsonAtomic -Path $stateFile -Object $snapshot }

if ($prev -ne $state) {
    Log "state $prev -> $state ($detail)"
    if ($NtfyTopic) {
        try {
            $msg = "peer $PeerName is $state ($detail)"
            Invoke-WebRequest -UseBasicParsing -Uri ("https://ntfy.sh/" + [uri]::EscapeDataString($NtfyTopic)) `
                -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($msg)) -Headers @{ Title = 'Weft peer' } -TimeoutSec 10 | Out-Null
        } catch { }
    }
} elseif (-not $ReadOnly) {
    Log "state=$state ($detail)"
}

switch ($state) {
    'degraded' { Write-Host "DEGRADED: agent up, DSH down. Consider a restart-dsh ops request." }
    'offline' { Write-Host 'OFFLINE: no port answers.' }
    default { Write-Host "state=$state ($detail)" }
}
exit 0
