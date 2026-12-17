# heartbeat_and_guard.ps1 — make a node observable and self-healing.
#
# Runs every minute from a scheduled task (SYSTEM). Each run:
#   1. writes <dropbox>/heartbeat/<host>.json atomically (liveness + health facts)
#   2. restarts the local agent/DSH port if it is closed (rate-limited)
#   3. restarts the Tailscale service if it is not Running (rate-limited)
#   4. reconnects Wi-Fi if there is no internet (rate-limited)
#
# It never reboots, never sleeps, never touches user documents.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File heartbeat_and_guard.ps1 `
#       -Config .\config\weft.config.json

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$DropboxRoot = '',
    [int]$DshPort = -1,
    [string]$WifiSsid = ''
)

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')

$cfg = Get-WeftConfig -Path $Config
if (-not $DropboxRoot) { $DropboxRoot = $cfg.dropbox }
if ($DshPort -lt 0) { $DshPort = [int]$cfg.dshPort }

$hbDir = Join-Path $DropboxRoot 'heartbeat'
$stateDir = Join-Path $cfg.stateDir 'node-guard'
foreach ($d in @($hbDir, $stateDir)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
}

$stateFile = Join-Path $stateDir 'state.json'
$logFile = Join-Path $stateDir 'node-guard.log'
function Log([string]$m) { Write-WeftLog -Path $logFile -Message $m }

# Per-action rate limiting, persisted so a reboot does not reset the clock.
$state = @{}
if (Test-Path $stateFile) {
    try {
        $obj = Get-Content $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $obj.PSObject.Properties) { $state[$p.Name] = $p.Value }
    } catch { }
}
function Test-Due([string]$key, [int]$minutes) {
    if (-not $state[$key]) { return $true }
    try { return ((Get-Date) - [datetime]$state[$key]).TotalMinutes -ge $minutes } catch { return $true }
}
function Set-Tried([string]$key) {
    $state[$key] = (Get-Date).ToString('o')
    try { Write-WeftJsonAtomic -Path $stateFile -Object $state } catch { }
}

# ---- 1. heartbeat -----------------------------------------------------------
$os = Get-CimInstance Win32_OperatingSystem
$ts = Get-Service Tailscale -ErrorAction SilentlyContinue
$batt = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1
$wifi = (& netsh wlan show interfaces 2>&1 | Out-String)
$ssidMatch = ($wifi | Select-String -Pattern '^\s*SSID\s*:\s*(.+)$' | Select-Object -First 1)
$dshUp = Test-WeftPort -Port $DshPort

$hb = [ordered]@{
    schema = 1
    host = $env:COMPUTERNAME
    at = (Get-Date).ToString('o')
    boot = $os.LastBootUpTime.ToString('o')
    uptime_h = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 2)
    dsh_port = $DshPort
    dsh_up = $dshUp
    tailscale = $(if ($ts) { [string]$ts.Status } else { 'missing' })
    ssid = $(if ($ssidMatch) { $ssidMatch.Matches[0].Groups[1].Value.Trim() } else { '' })
    battery = $(if ($batt) { [int]$batt.EstimatedChargeRemaining } else { -1 })
    ac = $(if ($batt) { -not [bool]$batt.Discharging } else { $true })
}
$hbFile = Join-Path $hbDir ($env:COMPUTERNAME.ToLower() + '.json')
Write-WeftJsonAtomic -Path $hbFile -Object $hb

# ---- 2. agent / DSH port ----------------------------------------------------
if (-not $dshUp -and (Test-Due 'dsh' 5)) {
    Set-Tried 'dsh'
    Log "dsh port $DshPort closed; restart command: $($cfg.dshRestartCmd)"
    if ($cfg.dshRestartCmd -and (Test-Path $cfg.dshRestartCmd)) {
        $out = (& $cfg.dshRestartCmd 2>&1 | Out-String)
        Log ('restart result: ' + (($out.Trim() -split "`n") -join ' / '))
    } else {
        Log 'no restart command configured'
    }
}

# ---- 3. Tailscale -----------------------------------------------------------
if ($ts -and $ts.Status -ne 'Running' -and (Test-Due 'tailscale' 5)) {
    Set-Tried 'tailscale'
    Log ("tailscale is " + $ts.Status + '; restarting')
    try { Restart-Service Tailscale -Force -ErrorAction Stop }
    catch { Log ('tailscale restart failed: ' + $_.Exception.Message) }
}

# ---- 4. internet ------------------------------------------------------------
$netOk = Test-WeftPort -Port 53 -TargetHost '1.1.1.1' -TimeoutMs 3000
if ($netOk) {
    if ($state['net_fail']) { $state['net_fail'] = 0; Write-WeftJsonAtomic -Path $stateFile -Object $state }
} elseif (Test-Due 'net' 10) {
    Set-Tried 'net'
    $state['net_fail'] = [int]$state['net_fail'] + 1
    Write-WeftJsonAtomic -Path $stateFile -Object $state
    Log "no internet; trying Wi-Fi recovery (failure $($state['net_fail'])/3)"
    $profiles = (& netsh wlan show profiles 2>&1 | Out-String)
    $target = $WifiSsid
    if (-not $target -and @($cfg.wifiSsids).Count -gt 0) { $target = [string]@($cfg.wifiSsids)[0] }
    if (-not $target) {
        $m = [regex]::Match($profiles, 'All User Profile\s*:\s*(.+)')
        if ($m.Success) { $target = $m.Groups[1].Value.Trim() }
    }
    if ($target -and ($profiles -match [regex]::Escape($target))) {
        $r = (& netsh wlan connect name="$target" ssid="$target" 2>&1 | Out-String)
        Log ('wifi connect: ' + (($r.Trim() -split "`n") -join ' / '))
    }
    # Restarting WLAN on every failed probe is disruptive. Escalate only after
    # three consecutive failures, then reset the counter.
    if ([int]$state['net_fail'] -ge 3) {
        try { Restart-Service WlanSvc -Force -ErrorAction Stop }
        catch { Log ('WlanSvc restart failed: ' + $_.Exception.Message) }
        $state['net_fail'] = 0
        Write-WeftJsonAtomic -Path $stateFile -Object $state
    }
}

# ---- 5. optional external dead-man switch -----------------------------------
$tsRunning = ($ts -and $ts.Status -eq 'Running')
if ($cfg.anchorUrl -and $dshUp -and $tsRunning -and $netOk) {
    Send-WeftAnchor -Url $cfg.anchorUrl
}
