# job_runner_selftest.ps1 — integration self-test for the file-bus job queue.
#
# Creates a temporary queue, starts job_runner.ps1, and verifies:
#   1. a normal job succeeds and writes out/<id>.json
#   2. a traversal script path is rejected without execution
#   3. a timeout is enforced and recorded
#   4. an existing out marker prevents re-execution after a runner restart
#
# Usage (Windows PowerShell 5.1+):
#   .\tests\job_runner_selftest.ps1
# Exit 0 on success; 1 on failure. It only touches a temp directory it creates.

[CmdletBinding()]
param(
    [string]$PythonExe = ''
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$runner = Join-Path $repo 'tools\queue\job_runner.ps1'
if (-not $PythonExe) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if (-not $cmd) { throw 'python.exe not found; pass -PythonExe' }
    $PythonExe = $cmd.Source
}
if (-not (Test-Path $runner)) { throw "runner not found: $runner" }

$tmp = Join-Path $env:TEMP ('weft-selftest-' + [guid]::NewGuid().ToString('N'))
$jobs = Join-Path $tmp 'jobs'
foreach ($d in @($jobs, (Join-Path $jobs 'scripts'), (Join-Path $jobs 'work'))) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}

$hello = @'
import json, sys
n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 1
open("result.json", "w", encoding="utf-8").write(json.dumps({"n": n}))
print("hello", n)
'@
Set-Content -Path (Join-Path $jobs 'scripts\hello.py') -Value $hello -Encoding UTF8
$sleepy = @'
import time
print("sleeping", flush=True)
time.sleep(30)
'@
Set-Content -Path (Join-Path $jobs 'scripts\sleepy.py') -Value $sleepy -Encoding UTF8
$long = @'
import time
print("long-start", flush=True)
time.sleep(18)
print("long-end", flush=True)
'@
Set-Content -Path (Join-Path $jobs 'scripts\long.py') -Value $long -Encoding UTF8

$cfg = [ordered]@{
    nodeName = 'selftest'; dropbox = $tmp; stateDir = (Join-Path $tmp 'state')
    pythonExe = $PythonExe; jobPollSeconds = 1; jobStableSeconds = 1; jobDefaultTimeout = 30
}
$cfgPath = Join-Path $tmp 'config.json'
$cfg | ConvertTo-Json | Set-Content -Path $cfgPath -Encoding UTF8

function Start-Runner {
    Start-Process powershell.exe -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-WindowStyle', 'Hidden', '-File', $runner, '-Config', $cfgPath) -WindowStyle Hidden -PassThru
}
function Wait-Out([string]$id, [int]$seconds) {
    $f = Join-Path $jobs "out\$id.json"
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path $f) { return (Get-Content $f -Raw -Encoding UTF8 | ConvertFrom-Json) }
        Start-Sleep -Milliseconds 300
    }
    return $null
}
function Submit([string]$id, [string]$script, [int]$timeout = 30) {
    $req = [ordered]@{ schema = 1; id = $id; script = $script; args = @('--n', '2'); cwd = 'work'; timeout_s = $timeout }
    $tmpFile = Join-Path $jobs "in\$id.json.tmp"
    $req | ConvertTo-Json -Depth 5 | Set-Content -Path $tmpFile -Encoding UTF8
    Move-Item $tmpFile (Join-Path $jobs "in\$id.json") -Force
}

$failures = 0
function Check([string]$name, [bool]$ok, [string]$detail) {
    if ($ok) { Write-Host "PASS $name" } else { Write-Host "FAIL $name $detail"; $script:failures++ }
}

$p = Start-Runner
try {
    Start-Sleep -Seconds 3
    Submit 'self-ok' 'scripts/hello.py'
    $r = Wait-Out 'self-ok' 30
    Check 'normal job' ($r -and $r.ok -eq $true -and $r.exit -eq 0) ($r | ConvertTo-Json -Compress)
    Check 'heartbeat exists' (Test-Path (Join-Path $jobs 'heartbeat.json')) 'missing jobs/heartbeat.json'
    $hbIdle = Join-Path $jobs 'heartbeat.json'
    $hbBefore = (Get-Item $hbIdle).LastWriteTime
    Start-Sleep -Seconds 6
    Check 'idle heartbeat advances' ((Get-Item $hbIdle).LastWriteTime -gt $hbBefore) 'heartbeat did not refresh while idle'

    # >15 s job: a broken Timer heartbeat used to kill the runner around 15 s.
    Submit 'self-long' 'scripts/long.py' 60
    $r = Wait-Out 'self-long' 45
    Check 'long job survives' ($r -and $r.ok -eq $true -and $r.timed_out -eq $false) ($r | ConvertTo-Json -Compress)
    $hb = Join-Path $jobs 'heartbeat.json'
    Check 'long-job heartbeat advanced' ((Test-Path $hb) -and ((Get-Item $hb).LastWriteTime -gt (Get-Date).AddMinutes(-5))) 'heartbeat stale/missing'

    Submit 'self-trav' '..\..\..\Windows\System32\evil.py' 10
    $r = Wait-Out 'self-trav' 30
    Check 'traversal rejected' ($r -and $r.ok -eq $false) ($r | ConvertTo-Json -Compress)

    Submit 'self-timeout' 'scripts/sleepy.py' 2
    $r = Wait-Out 'self-timeout' 30
    Check 'timeout recorded' ($r -and $r.timed_out -eq $true -and $r.exit -eq -9) ($r | ConvertTo-Json -Compress)

    $before = (Get-Item (Join-Path $jobs 'out\self-ok.json')).LastWriteTime
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
    $p2 = Start-Runner
    Start-Sleep -Seconds 4
    $after = (Get-Item (Join-Path $jobs 'out\self-ok.json')).LastWriteTime
    Check 'idempotent restart' ($before -eq $after) "before=$before after=$after"
    Stop-Process -Id $p2.Id -Force -ErrorAction SilentlyContinue
} finally {
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*$tmp*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

if ($failures -gt 0) { Write-Host "FAILURES: $failures"; exit 1 }
Write-Host 'all job-runner self-tests passed'
exit 0
