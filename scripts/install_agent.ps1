# install_agent.ps1 — one-shot installer for node-side scheduled tasks.
#
# Installs:
#   Weft_NodeGuard    heartbeat + self-healing             (SYSTEM, every minute)
#   Weft_OpsQueue     allowlisted remote ops               (SYSTEM, every minute)
#   Weft_JobWatch     keeps the job runner alive           (RunnerUser, every 2 min)
#
# IMPORTANT: Weft_JobWatch must NOT run as SYSTEM/HIGHEST. It starts
# job_runner.ps1, which executes synced Python code. Run it as a normal user
# (default: the installing user). For unattended boots, configure auto-logon or
# use a dedicated least-privilege service account.

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [string]$RunnerUser = '',
    [switch]$AllowElevatedRunner,
    [switch]$SkipPower,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$tasks = @('Weft_NodeGuard', 'Weft_OpsQueue', 'Weft_JobWatch')
function Say($m) { Write-Host "[weft] $m" }

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if ($Uninstall) {
    if (-not $isAdmin) { throw 'Run as Administrator.' }
    foreach ($t in $tasks) { schtasks /delete /tn $t /f 2>$null | Out-Null; Say "removed task $t" }
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*job_runner.ps1*' -or $_.CommandLine -like '*job_watchdog.ps1*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Say "stopped pid $($_.ProcessId)" }
    Say 'done (scripts and config were left in place; power policy was not restored)'
    exit 0
}

if (-not $isAdmin) { throw 'Run as Administrator to register SYSTEM tasks.' }
if (-not $RunnerUser) { $RunnerUser = "$env:USERDOMAIN\$env:USERNAME" }
if ($RunnerUser -match '(?i)(^|\\)SYSTEM$|NT AUTHORITY\\SYSTEM') { throw 'Refusing to run synced job code as SYSTEM. Pass -RunnerUser <normal user>.' }

# The installer itself must be elevated, so the default RunnerUser is an admin.
# Refuse that unless explicitly overridden; JobWatch is registered with a limited
# token either way, but a dedicated non-admin account is the correct deployment.
$runnerSid = ''
try {
    $runnerSid = (New-Object System.Security.Principal.NTAccount($RunnerUser)
    ).Translate([System.Security.Principal.SecurityIdentifier]).Value
} catch { }
$runnerIsAdmin = ($runnerSid -eq 'S-1-5-32-544')
$isCurrent = ($RunnerUser -ieq $env:USERNAME) -or ($RunnerUser -ieq "$env:USERDOMAIN\$env:USERNAME")
if ($isCurrent) {
    $runnerIsAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
if ($runnerIsAdmin -and -not $AllowElevatedRunner) {
    throw "Refusing an elevated job-runner account ($RunnerUser). Create/choose a normal account and pass -RunnerUser, or pass -AllowElevatedRunner to acknowledge the risk (the task still uses a limited token)."
}
if ($runnerIsAdmin) { Say 'WARN: job runner account is an administrator; using a limited token is weaker than a dedicated non-admin account' }
if (-not $Config) { $Config = Join-Path $RepoRoot 'config\weft.config.json' }
if (-not (Test-Path $Config)) {
    Copy-Item (Join-Path $RepoRoot 'config\weft.config.example.json') $Config
    Say "wrote starter config: $Config"
    Say 'STOP: edit the config (real absolute paths, pythonExe, nodeName), then re-run. Nothing was installed.'
    exit 2
}
$cfg = Get-Content $Config -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($p in @($cfg.dropbox, $cfg.stateDir, $cfg.pythonExe, $cfg.hmacSecretFile)) {
    if ([string]$p -match '<|REPLACE_ME|CHANGE_ME') { throw "config still contains a placeholder: $p" }
}
foreach ($p in @($cfg.dropbox, $cfg.stateDir)) {
    if (-not [IO.Path]::IsPathRooted([string]$p)) { throw "config path must be absolute: $p" }
}
if (-not $cfg.pythonExe -or -not (Test-Path ([string]$cfg.pythonExe))) {
    throw "pythonExe does not exist: $($cfg.pythonExe)"
}
# Config and signing key must not live in the synced folder: a sync writer could
# otherwise change dshRestartCmd/hmacSecretFile and gain execution as SYSTEM.
$dropboxFull = [IO.Path]::GetFullPath([string]$cfg.dropbox).TrimEnd('\')
foreach ($p in @($Config, [string]$cfg.hmacSecretFile)) {
    if (-not $p) { continue }
    $full = [IO.Path]::GetFullPath($p)
    if ($full.Equals($dropboxFull, [StringComparison]::OrdinalIgnoreCase) -or
        $full.StartsWith($dropboxFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "refusing to install: config/secret must be outside the synced folder: $p"
    }
}
if ($cfg.dshRestartCmd) {
    $cmdFull = [IO.Path]::GetFullPath([string]$cfg.dshRestartCmd)
    if ($cmdFull.Equals($dropboxFull, [StringComparison]::OrdinalIgnoreCase) -or
        $cmdFull.StartsWith($dropboxFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'refusing to install: dshRestartCmd must not live in the synced folder'
    }
}
$dropbox = $cfg.dropbox
foreach ($sub in @('', 'heartbeat', 'ops\in', 'ops\out', 'ops\log', 'jobs\in', 'jobs\out', 'jobs\logs', 'jobs\scripts', 'jobs\work')) {
    $p = if ($sub) { Join-Path $dropbox $sub } else { $dropbox }
    if (-not (Test-Path $p)) { New-Item -ItemType Directory -Force -Path $p | Out-Null }
}
if (-not (Test-Path $cfg.stateDir)) { New-Item -ItemType Directory -Force -Path $cfg.stateDir | Out-Null }

# Generate the ops HMAC key if configured but absent; never print it.
$secretPath = [string]$cfg.hmacSecretFile
if ($secretPath -and -not (Test-Path $secretPath)) {
    $dir = Split-Path $secretPath -Parent
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [IO.File]::WriteAllText($secretPath, ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant(), (New-Object Text.UTF8Encoding($false)))
    try {
        & icacls.exe $secretPath /inheritance:r /grant:r "$($env:USERNAME):(R)" "SYSTEM:(R)" "Administrators:(F)" | Out-Null
    } catch { Say 'WARN: could not tighten ACL on the ops key; verify manually' }
    Say "generated ops HMAC key: $secretPath"
} elseif (-not $secretPath) {
    Say 'WARN: no hmacSecretFile configured; state-changing ops will be disabled'
}

$cfgPath = (Resolve-Path $Config).Path
$ps = 'powershell.exe'
$specs = @(
    @{ Name = 'Weft_NodeGuard'; Script = Join-Path $RepoRoot 'tools\node\heartbeat_and_guard.ps1'; Minutes = 1; RunAs = 'SYSTEM'; Highest = $true; Interactive = $false },
    @{ Name = 'Weft_OpsQueue';  Script = Join-Path $RepoRoot 'tools\node\ops_queue.ps1';           Minutes = 1; RunAs = 'SYSTEM'; Highest = $true; Interactive = $false },
    @{ Name = 'Weft_JobWatch';  Script = Join-Path $RepoRoot 'tools\queue\job_watchdog.ps1';        Minutes = 2; RunAs = $RunnerUser; Highest = $false; Interactive = $true }
)

foreach ($spec in $specs) {
    $tr = '"' + $ps + '" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $spec.Script + '" -Config "' + $cfgPath + '"'
    $createArgs = @('/create', '/tn', $spec.Name, '/tr', $tr, '/sc', 'minute', '/mo', [string]$spec.Minutes, '/ru', [string]$spec.RunAs, '/f')
    if ($spec.Highest) { $createArgs += @('/rl', 'HIGHEST') }
    elseif ($spec.RunAs -ne 'SYSTEM') { $createArgs += @('/rl', 'LIMITED') }
    if ($spec.Interactive) { $createArgs += @('/it') }
    & schtasks.exe @createArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "schtasks failed for $($spec.Name)" }
    $t = Get-ScheduledTask -TaskName $spec.Name
    $s = $t.Settings
    $s.DisallowStartIfOnBatteries = $false
    $s.StopIfGoingOnBatteries = $false
    $s.StartWhenAvailable = $true
    $s.ExecutionTimeLimit = 'PT10M'
    $s.MultipleInstances = 'IgnoreNew'
    Set-ScheduledTask -TaskName $spec.Name -Settings $s | Out-Null
    Start-ScheduledTask -TaskName $spec.Name
    Say "task $($spec.Name) installed as $($spec.RunAs) (every $($spec.Minutes) min)"
}
Say "job runner identity: $RunnerUser (must be a non-elevated account)"

if (-not $SkipPower) {
    & powercfg /change standby-timeout-ac 0 | Out-Null
    & powercfg /change hibernate-timeout-ac 0 | Out-Null
    & powercfg /hibernate off | Out-Null
    & powercfg /setacvalueindex SCHEME_CURRENT 4f971e89-eebd-4455-a8de-9e59040e7347 5ca83367-6e45-459f-a27b-476b1d01c936 0 | Out-Null
    & powercfg /setactive SCHEME_CURRENT | Out-Null
    Say 'power: never sleep/hibernate on AC, ignore lid on AC'
}

$ts = Get-Service Tailscale -ErrorAction SilentlyContinue
if ($ts) {
    sc.exe config Tailscale start= auto | Out-Null
    sc.exe failure Tailscale reset= 86400 actions= restart/5000/restart/15000/restart/30000 | Out-Null
    Say 'tailscale: automatic start + restart on failure'
} else { Say 'WARN: Tailscale service not found' }

Start-Sleep -Seconds 5
$hb = Join-Path (Join-Path $dropbox 'heartbeat') ($env:COMPUTERNAME.ToLower() + '.json')
if (Test-Path $hb) { Say "heartbeat written: $hb" } else { Say 'WARN: heartbeat not written yet; check Task Scheduler' }
Say 'done. Verify with: .\scripts\doctor.ps1 -Config <config>'
