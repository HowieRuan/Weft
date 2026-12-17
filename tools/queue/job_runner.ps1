# job_runner.ps1 — durable file-bus job executor.
#
# Contract:
#   in/<id>.json    {"id":"...","script":"scripts/job.py","args":[...],
#                    "cwd":"work","timeout_s":3600}
#   out/<id>.json   {"id":"...","ok":true,"exit":0,"seconds":1.2,
#                    "host":"...","at":"...","log":"logs/<id>.log",
#                    "timed_out":false}
#   logs/<id>.log   full stdout/stderr
#   heartbeat.json  atomic liveness + current job (updated while waiting and idle)
#
# Rules:
#   * NEVER move/delete `in/`; `out/<id>.json` is the execution high-water mark.
#   * Read after a stability window; Syncthing can hand you a half-written file.
#   * Scripts are confined to jobs/scripts and reparse points are rejected.
#   * One runner per queue (named mutex). Never run this as Administrator/SYSTEM.

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$JobsRoot = '',
    [string]$PythonExe = '',
    [string]$EnvDir = '',
    [int]$StableSeconds = -1,
    [int]$PollSeconds = -1,
    [int]$DefaultTimeoutSec = -1
)

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')

$cfg = Get-WeftConfig -Path $Config
if (-not $JobsRoot) { $JobsRoot = Join-Path $cfg.dropbox 'jobs' }
if (-not $PythonExe) { $PythonExe = $cfg.pythonExe }
if (-not $EnvDir) { $EnvDir = $cfg.pythonEnvDir }
if ($StableSeconds -lt 0) { $StableSeconds = [int]$cfg.jobStableSeconds }
if ($PollSeconds -lt 0) { $PollSeconds = [int]$cfg.jobPollSeconds }
if ($DefaultTimeoutSec -lt 0) { $DefaultTimeoutSec = [int]$cfg.jobDefaultTimeout }

$inDir = Join-Path $JobsRoot 'in'
$outDir = Join-Path $JobsRoot 'out'
$logDir = Join-Path $JobsRoot 'logs'
$badDir = Join-Path $JobsRoot 'bad'
# Local lock/diagnostic state must not live in the replicated queue.
$stateDir = Join-Path $cfg.stateDir 'job-runner'
foreach ($d in @($inDir, $outDir, $logDir, $stateDir, $badDir)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
}

$runnerLog = Join-Path $logDir 'runner.log'
$heartbeat = Join-Path $JobsRoot 'heartbeat.json'
$scriptsRoot = [IO.Path]::GetFullPath((Join-Path $JobsRoot 'scripts'))
$workRoot = [IO.Path]::GetFullPath((Join-Path $JobsRoot 'work'))
$jobsRootFull = [IO.Path]::GetFullPath($JobsRoot)
$pidFile = Join-Path $stateDir 'runner.pid'

function Log([string]$m) { Write-WeftLog -Path $runnerLog -Message $m }

if (-not $PythonExe -or -not (Test-Path $PythonExe)) {
    Log "FATAL: python not found: '$PythonExe' (set pythonExe in weft.config.json)"
    exit 2
}

# Atomic single-instance guard. A pid file alone has a check/write race.
$sha = [Security.Cryptography.SHA256]::Create()
try { $queueHash = ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($jobsRootFull)) | ForEach-Object { $_.ToString('x2') }) -join '' }
finally { $sha.Dispose() }
$mutex = New-Object System.Threading.Mutex($false, "Global\WeftJobRunner-$queueHash")
$owned = $false
try { $owned = $mutex.WaitOne(0) }
catch [Threading.AbandonedMutexException] { $owned = $true }
if (-not $owned) { Log 'FATAL: another runner owns this queue'; exit 3 }
Set-Content -Path $pidFile -Value $PID -Encoding ASCII

if ($EnvDir -and (Test-Path $EnvDir)) {
    $env:PATH = (Join-Path $EnvDir 'Library\bin') + ';' + $EnvDir + ';' + $env:PATH
}
# Optional per-deployment environment (e.g. a scientific Python env). Values are
# applied to the runner process and inherited by the job child.
if ($cfg.jobEnv) {
    foreach ($p in $cfg.jobEnv.PSObject.Properties) {
        [Environment]::SetEnvironmentVariable([string]$p.Name, [string]$p.Value, 'Process')
    }
}

Log "runner start pid=$PID host=$env:COMPUTERNAME jobs=$JobsRoot"

function Test-NoReparseInPath {
    param([string]$Root, [string]$Candidate)
    $rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $full = [IO.Path]::GetFullPath($Candidate)
    if (-not $full.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)) { return $false }
    $rel = $full.Substring($rootFull.Length).TrimStart('\')
    $cur = $rootFull
    foreach ($part in ($rel -split '\\')) {
        if (-not $part) { continue }
        $cur = Join-Path $cur $part
        if (Test-Path -LiteralPath $cur) {
            $item = Get-Item -LiteralPath $cur -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        }
    }
    return $true
}

# Heartbeat is written from the wait loop, not a .NET Timer: a Timer callback runs
# on a threadpool thread with no PowerShell runspace and can terminate the runner.
$script:CurrentJobId = ''
$script:CurrentJobStarted = ''
function Write-RunnerHeartbeat {
    try {
        $hb = [ordered]@{
            schema = 1; host = $env:COMPUTERNAME; pid = $PID
            at = (Get-Date).ToString('o'); queue = 'jobs'
        }
        if ($script:CurrentJobId) {
            $hb['current_job'] = $script:CurrentJobId
            $hb['job_started_at'] = $script:CurrentJobStarted
        }
        if ($cfg.heartbeatExtra) {
            foreach ($p in $cfg.heartbeatExtra.PSObject.Properties) {
                if ($p.Name -notin @('schema', 'host', 'pid', 'at', 'queue', 'current_job', 'job_started_at')) {
                    $hb[$p.Name] = [string]$p.Value
                }
            }
        }
        Write-WeftJsonAtomic -Path $heartbeat -Object $hb
    } catch { }
}
Write-RunnerHeartbeat

while ($true) {
    try {
        # Refresh liveness even while idle; during a job the wait loop also writes it.
        Write-RunnerHeartbeat
        $cand = Get-ChildItem $inDir -Filter '*.json' -File -ErrorAction SilentlyContinue |
            Where-Object { ((Get-Date) - $_.LastWriteTime).TotalSeconds -gt $StableSeconds } |
            Sort-Object LastWriteTime

        foreach ($f in $cand) {
            $spec = $null
            try { $spec = Get-Content $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json }
            catch {
                Copy-Item $f.FullName (Join-Path $badDir $f.Name) -Force -ErrorAction SilentlyContinue
                $badId = [IO.Path]::GetFileNameWithoutExtension($f.Name)
                if (Test-WeftSafeId $badId) {
                    Write-WeftJsonAtomic -Path (Join-Path $outDir "$badId.json") -Object ([ordered]@{
                        schema = 1; id = $badId; ok = $false; exit = -2; timed_out = $false
                        seconds = 0; host = $env:COMPUTERNAME; at = (Get-Date).ToString('o')
                        error = 'malformed json'
                    })
                }
                Log "bad json copied to bad/: $($f.Name)"
                continue
            }

            $fileId = [IO.Path]::GetFileNameWithoutExtension($f.Name)
            $id = if ($spec.id) { [string]$spec.id } else { $fileId }
            if ($id -ne $fileId) { Log "id/filename mismatch; using filename id: $fileId"; $id = $fileId }
            if (-not (Test-WeftSafeId $id)) { Log "skip unsafe id: $id"; continue }

            $outFile = Join-Path $outDir "$id.json"
            if (Test-Path $outFile) { continue }

            $logFile = Join-Path $logDir "$id.log"
            $ok = $false; $code = -1; $timedOut = $false
            $t0 = Get-Date
            $script:CurrentJobId = $id
            $script:CurrentJobStarted = $t0.ToString('o')
            try {
                if (-not $spec.script) { throw 'script is required' }
                $scriptFull = [IO.Path]::GetFullPath((Join-Path $JobsRoot ([string]$spec.script)))
                if (-not (Test-WeftConfinedPath -Root $scriptsRoot -Candidate $scriptFull)) {
                    throw "script escapes scripts/: $($spec.script)"
                }
                if (-not (Test-NoReparseInPath -Root $jobsRootFull -Candidate $scriptFull)) {
                    throw "script path contains a reparse point: $scriptFull"
                }
                if (-not (Test-Path -LiteralPath $scriptFull)) { throw "script not found: $scriptFull" }

                $cwd = if ($spec.cwd) { [IO.Path]::GetFullPath((Join-Path $JobsRoot ([string]$spec.cwd))) }
                       elseif ($cfg.jobDefaultCwd) { [IO.Path]::GetFullPath((Join-Path $JobsRoot ([string]$cfg.jobDefaultCwd))) }
                       else { Join-Path $workRoot $id }
                if (-not (Test-WeftConfinedPath -Root $jobsRootFull -Candidate $cwd)) { throw "cwd escapes jobs root: $($spec.cwd)" }
                if (-not (Test-NoReparseInPath -Root $jobsRootFull -Candidate $cwd)) { throw "cwd contains a reparse point: $cwd" }
                if (-not (Test-Path -LiteralPath $cwd)) { New-Item -ItemType Directory -Force -Path $cwd | Out-Null }

                $timeoutSec = $DefaultTimeoutSec
                if ($null -ne $spec.timeout_s) { $timeoutSec = [int]$spec.timeout_s }
                if ($timeoutSec -lt 0 -or $timeoutSec -gt 604800) { throw 'timeout_s must be 0..604800' }

                $argv = @("`"$scriptFull`"")
                if ($spec.args) {
                    foreach ($a in @($spec.args)) {
                        $s = [string]$a
                        if ($s -match '[\s"]') {
                            # Windows argv quoting: double trailing backslashes before the quote.
                            $q = $s -replace '(\\*)"', '$1$1\"'
                            $q = $q -replace '(\\+)$', '$1$1'
                            $argv += '"' + $q + '"'
                        } else { $argv += $s }
                    }
                }

                Log "start id=$id script=$scriptFull timeout=$timeoutSec"
                $psi = New-Object System.Diagnostics.ProcessStartInfo
                $psi.FileName = $PythonExe
                $psi.Arguments = ($argv -join ' ')
                $psi.WorkingDirectory = $cwd
                $psi.UseShellExecute = $false
                $psi.CreateNoWindow = $true
                $psi.RedirectStandardOutput = $true
                $psi.RedirectStandardError = $true
                $proc = [System.Diagnostics.Process]::Start($psi)
                $outTask = $proc.StandardOutput.ReadToEndAsync()
                $errTask = $proc.StandardError.ReadToEndAsync()

                $finished = $proc.HasExited
                $deadline = if ($timeoutSec -gt 0) { (Get-Date).AddSeconds($timeoutSec) } else { $null }
                while (-not $finished) {
                    Write-RunnerHeartbeat
                    if ($deadline -and (Get-Date) -ge $deadline) { break }
                    $waitMs = 5000
                    if ($deadline) {
                        $remain = [int]([Math]::Max(50, ($deadline - (Get-Date)).TotalMilliseconds))
                        if ($remain -lt $waitMs) { $waitMs = $remain }
                    }
                    if ($proc.WaitForExit($waitMs)) { $finished = $true }
                }
                if ($finished -and $proc.HasExited) { $timedOut = $false }
                if (-not $finished) {
                    $timedOut = $true
                    Log "timeout kill id=$id pid=$($proc.Id)"
                    # Direct child kill is intentionally used instead of taskkill /T:
                    # taskkill can block indefinitely in non-interactive scheduled
                    # task contexts. Grandchildren may survive; see docs/code-review.md.
                    try { $proc.Kill() } catch { }
                    if (-not $proc.WaitForExit(10000)) { try { $proc.Kill() } catch { } }
                    Log "timeout wait-returned id=$id exited=$($proc.HasExited)"
                }
                $stdout = ''; $stderr = ''
                if ($timedOut) {
                    # Do not wait on async pipe readers after killing the tree:
                    # a surviving grandchild can hold the pipe open forever. The
                    # timeout is recorded; output on the timeout path is best effort.
                    $stdout = ''; $stderr = ''
                } else {
                    try { $stdout = $outTask.GetAwaiter().GetResult() } catch { }
                    try { $stderr = $errTask.GetAwaiter().GetResult() } catch { }
                }
                $logText = $stdout
                if ($stderr) { $logText += "`r`n[stderr]`r`n" + $stderr }
                [IO.File]::WriteAllText($logFile, $logText, (New-Object Text.UTF8Encoding($false)))

                if ($timedOut) { $code = -9 } else { try { $code = $proc.ExitCode } catch { $code = -1 } }
                $ok = (-not $timedOut) -and ($code -eq 0)
            } catch {
                $_ | Out-String | Add-Content -Path $logFile -Encoding UTF8
                $code = -1
            } finally {
                $script:CurrentJobId = ''
                $script:CurrentJobStarted = ''
                Write-RunnerHeartbeat
            }

            $secs = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
            $res = [ordered]@{
                schema = 1; id = $id; ok = $ok; exit = $code; timed_out = $timedOut
                seconds = $secs; host = $env:COMPUTERNAME; at = (Get-Date).ToString('o')
                log = "logs/$id.log"
            }
            Write-WeftJsonAtomic -Path $outFile -Object $res
            Log ("done id=$id ok=$ok exit=$code timeout=$timedOut ${secs}s")
        }
        Start-Sleep -Seconds $PollSeconds
    } catch {
        Log ("loop error: " + $_.Exception.Message)
        Start-Sleep -Seconds ([Math]::Max(5, $PollSeconds))
    }
}
