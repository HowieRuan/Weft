# ops_queue.ps1 — run allowlisted operations that arrive through a synced folder.
#
# Protocol:
#   in/<id>.json   {"id":"...","action":"status","args":{},"at":"...","sig":"..."}
#   out/<id>.json  {"id":"...","action":"...","ok":true,"text":"...","at":"...","host":"..."}
#
# Security:
#   * No reboot/shutdown/sleep actions. Ever.
#   * State-changing actions (restart-dsh, restart-tailscale, wifi-connect) require
#     a configured HMAC secret and a valid signature. Read-only status/forensics
#     may run unsigned on a fully trusted sync folder.
#   * Idempotent: out/<id>.json exists => do not execute again.
#   * ids are validated as filenames; path traversal is rejected.

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$OpsRoot = '',
    [int]$MaxPerRun = -1
)

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')

$cfg = Get-WeftConfig -Path $Config
if (-not $OpsRoot) { $OpsRoot = Join-Path $cfg.dropbox 'ops' }
if ($MaxPerRun -lt 0) { $MaxPerRun = [int]$cfg.opsMaxPerRun }
$allowed = @($cfg.opsActions)
$dangerous = @('restart-dsh', 'restart-tailscale', 'wifi-connect')

$inDir = Join-Path $OpsRoot 'in'
$outDir = Join-Path $OpsRoot 'out'
$logDir = Join-Path $OpsRoot 'log'
$badDir = Join-Path $OpsRoot 'bad'
$doneDir = Join-Path $OpsRoot 'done'
foreach ($d in @($inDir, $outDir, $logDir, $badDir, $doneDir)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
}

# One executor per ops mailbox, even if two scheduled tasks overlap. Use a stable
# hash (String.GetHashCode is randomized per process and would not synchronize).
$sha = [Security.Cryptography.SHA256]::Create()
try { $opsHash = ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($OpsRoot))) | ForEach-Object { $_.ToString('x2') }) -join '' }
finally { $sha.Dispose() }
$mutex = New-Object System.Threading.Mutex($false, "Global\WeftOps-$opsHash")
$owned = $false
try { $owned = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
if (-not $owned) { exit 0 }

$log = Join-Path $logDir 'ops-queue.log'
$secret = Get-WeftSecret -Path $cfg.hmacSecretFile
if (-not $secret) { Write-WeftLog -Path $log -Message 'WARN: no hmacSecretFile; state-changing ops are disabled' }
function Log([string]$m) { Write-WeftLog -Path $log -Message $m }

function Run-Action {
    param([string]$Action, $ArgsObj)
    switch ($Action) {
        'status' {
            $os = Get-CimInstance Win32_OperatingSystem
            $ts = Get-Service Tailscale -ErrorAction SilentlyContinue
            $batt = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1
            $wifi = (& netsh wlan show interfaces 2>&1 | Out-String)
            $ssid = ($wifi | Select-String -Pattern '^\s*SSID\s*:\s*(.+)$' | Select-Object -First 1)
            return @{
                ok = $true
                text = (@(
                    'host=' + $env:COMPUTERNAME,
                    'boot=' + $os.LastBootUpTime.ToString('yyyy-MM-dd HH:mm:ss'),
                    'uptime_h=' + [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1),
                    'dsh=' + (Test-WeftPort -Port ([int]$cfg.dshPort)),
                    'tailscale=' + $(if ($ts) { $ts.Status } else { 'missing' }),
                    'wifi_ssid=' + $(if ($ssid) { $ssid.Matches[0].Groups[1].Value.Trim() } else { '-' }),
                    'battery=' + $(if ($batt) { $batt.EstimatedChargeRemaining } else { 'ac' })
                ) -join "`n")
            }
        }
        'restart-dsh' {
            if (-not $cfg.dshRestartCmd -or -not (Test-Path $cfg.dshRestartCmd)) {
                return @{ ok = $false; text = "dshRestartCmd not configured or missing: $($cfg.dshRestartCmd)" }
            }
            $out = (& cmd.exe /c "`"$($cfg.dshRestartCmd)`"" 2>&1 | Out-String)
            Start-Sleep -Seconds 8
            $ok = Test-WeftPort -Port ([int]$cfg.dshPort)
            return @{ ok = [bool]$ok; text = "restarted via $($cfg.dshRestartCmd)`n" + $out.Trim() }
        }
        'restart-tailscale' {
            try {
                Restart-Service Tailscale -Force -ErrorAction Stop
                Start-Sleep -Seconds 5
                $ts = Get-Service Tailscale
                return @{ ok = ($ts.Status -eq 'Running'); text = 'Tailscale now ' + $ts.Status }
            } catch { return @{ ok = $false; text = $_.Exception.Message } }
        }
        'wifi-connect' {
            $ssid = [string]$ArgsObj.ssid
            if (-not $ssid) { return @{ ok = $false; text = 'args.ssid required' } }
            $profiles = (& netsh wlan show profiles 2>&1 | Out-String)
            if ($profiles -notmatch [regex]::Escape($ssid)) { return @{ ok = $false; text = "saved Wi-Fi profile not found: $ssid" } }
            $r = (& netsh wlan connect name="$ssid" ssid="$ssid" 2>&1 | Out-String)
            $rc = $LASTEXITCODE
            return @{ ok = ($rc -eq 0); text = $r.Trim() }
        }
        'forensics' {
            $events = ''
            try {
                $events = (Get-WinEvent -FilterHashtable @{
                    LogName = 'System'; Id = 1, 41, 42, 107, 109, 1074, 6005, 6006, 6008, 6013
                } -MaxEvents 40 -ErrorAction Stop |
                    Select-Object TimeCreated, Id, ProviderName,
                        @{ n = 'msg'; e = { ($_.Message -split "`r?`n")[0] } } |
                    Format-Table -AutoSize | Out-String -Width 200)
            } catch { $events = 'event log read failed: ' + $_.Exception.Message }
            $wake = (& powercfg /lastwake 2>&1 | Out-String)
            $req = (& powercfg /requests 2>&1 | Out-String)
            return @{ ok = $true; text = (@('== powercfg /lastwake', $wake.Trim(), '== powercfg /requests', $req.Trim(), '== system events', $events.Trim()) -join "`n") }
        }
        default { return @{ ok = $false; text = "action not allowlisted: $Action" } }
    }
}

$files = Get-ChildItem -Path $inDir -Filter '*.json' -File -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime | Select-Object -First $MaxPerRun

foreach ($f in $files) {
    $req = $null
    try { $req = Get-Content $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json }
    catch {
        Log ('bad json: ' + $f.Name)
        Copy-Item $f.FullName (Join-Path $badDir $f.Name) -Force -ErrorAction SilentlyContinue
        $badId = [IO.Path]::GetFileNameWithoutExtension($f.Name)
        if (Test-WeftSafeId $badId) {
            Write-WeftJsonAtomic -Path (Join-Path $outDir "$badId.json") -Object ([ordered]@{
                id = $badId; action = ''; ok = $false; text = 'malformed json'
                at = (Get-Date).ToString('o'); host = $env:COMPUTERNAME
            })
        }
        continue
    }

    $fileId = [IO.Path]::GetFileNameWithoutExtension($f.Name)
    $id = if ($req.id) { [string]$req.id } else { $fileId }
    if ($id -ne $fileId) { Log "id/filename mismatch; using filename id: $fileId"; $id = $fileId }
    if (-not (Test-WeftSafeId $id)) { Log "reject unsafe id: $id"; continue }
    $action = [string]$req.action
    $outFile = Join-Path $outDir ($id + '.json')

    if (Test-Path $outFile) {
        Copy-Item $f.FullName (Join-Path $doneDir $f.Name) -Force -ErrorAction SilentlyContinue
        Log "skip already-done: $id"
        continue
    }

    if ($allowed -notcontains $action) {
        Log "reject not-allowlisted: $id action=$action"
        Write-WeftJsonAtomic -Path $outFile -Object ([ordered]@{ id = $id; action = $action; ok = $false; text = "action not allowlisted: $action"; at = (Get-Date).ToString('o'); host = $env:COMPUTERNAME })
        Copy-Item $f.FullName (Join-Path $badDir $f.Name) -Force -ErrorAction SilentlyContinue
        continue
    }

    if ($dangerous -contains $action) {
        if (-not $secret) {
            Log "reject unsigned dangerous op: $id action=$action"
            Write-WeftJsonAtomic -Path $outFile -Object ([ordered]@{ id = $id; action = $action; ok = $false; text = 'signing secret required for this action'; at = (Get-Date).ToString('o'); host = $env:COMPUTERNAME })
            Copy-Item $f.FullName (Join-Path $badDir $f.Name) -Force -ErrorAction SilentlyContinue
            continue
        }
        $want = Get-WeftHmac -Secret $secret -Text (Get-WeftRequestSignature -Request $req)
        if (-not $req.sig -or ([string]$req.sig).ToLowerInvariant() -ne $want) {
            Log "reject bad-signature: $id action=$action"
            Write-WeftJsonAtomic -Path $outFile -Object ([ordered]@{ id = $id; action = $action; ok = $false; text = 'invalid signature'; at = (Get-Date).ToString('o'); host = $env:COMPUTERNAME })
            Copy-Item $f.FullName (Join-Path $badDir $f.Name) -Force -ErrorAction SilentlyContinue
            continue
        }
    }

    Log "run id=$id action=$action"
    $res = try { Run-Action -Action $action -ArgsObj $req.args } catch { @{ ok = $false; text = $_.Exception.Message } }
    $obj = [ordered]@{
        id = $id; action = $action; ok = [bool]$res.ok; text = [string]$res.text
        at = (Get-Date).ToString('o'); host = $env:COMPUTERNAME
    }
    Write-WeftJsonAtomic -Path $outFile -Object $obj
    # The executor never deletes the requester's file. Archive a copy for humans;
    # the out marker makes repeated scans idempotent.
    Copy-Item $f.FullName (Join-Path $doneDir $f.Name) -Force -ErrorAction SilentlyContinue
    Log ("done id=$id ok=" + $obj.ok)
}
