# job_submit.ps1 — submit a job to the file-bus queue (hub side).
#
# Writes <dropbox>/jobs/in/<id>.json atomically. Optionally waits for
# <dropbox>/jobs/out/<id>.json and prints the result.
#
# Usage:
#   .\job_submit.ps1 -Config ..\..\config\weft.config.json `
#       -Script scripts/hello.py -JobArgs '--n','3' -Wait -TimeoutSec 600
#
# Exit codes: 0 submitted/completed; 2 usage/config error; 3 wait timeout; 4 failed.

[CmdletBinding()]
param(
    [string]$Config = '',
    [string]$JobsRoot = '',
    [Parameter(Mandatory)][string]$Script,
    [Alias('Args')][string[]]$JobArgs = @(),
    [string]$Cwd = 'work',
    [int]$TimeoutSec = 3600,
    [string]$Id = '',
    [switch]$Wait,
    [int]$WaitTimeoutSec = 0
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')
$cfg = Get-WeftConfig -Path $Config
if (-not $JobsRoot) { $JobsRoot = Join-Path $cfg.dropbox 'jobs' }

$inDir = Join-Path $JobsRoot 'in'
$outDir = Join-Path $JobsRoot 'out'
foreach ($d in @($inDir, $outDir)) { if (-not (Test-Path $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null } }

if ($Script -match '(^|[\\/])\.\.([\\/]|$)' -or [IO.Path]::IsPathRooted($Script)) { Write-Error 'Script must be a root-relative path without ..'; exit 2 }
if ($Cwd -match '(^|[\\/])\.\.([\\/]|$)' -or [IO.Path]::IsPathRooted($Cwd)) { Write-Error 'Cwd must be a root-relative path without ..'; exit 2 }

if (-not $Id) {
    $Id = 'job-{0}-{1}' -f (Get-Date -Format 'yyyyMMddHHmmss'), (-join ((48..57) + (97..102) | Get-Random -Count 6 | ForEach-Object { [char]$_ }))
}
if (-not (Test-WeftSafeId $Id)) { Write-Error "bad id: $Id"; exit 2 }

$file = Join-Path $inDir "$Id.json"
if (Test-Path $file) { Write-Error "job id already exists: $Id"; exit 2 }
if (Test-Path (Join-Path $outDir "$Id.json")) { Write-Error "job id already completed: $Id"; exit 2 }

$req = [ordered]@{
    schema = 1; id = $Id; script = ($Script -replace '\\', '/')
    args = @($JobArgs); cwd = $Cwd; timeout_s = $TimeoutSec
    submitted_by = $cfg.nodeName; submitted_at = (Get-Date).ToString('o')
}
Write-WeftJsonAtomic -Path $file -Object $req
Write-Host "submitted $Id -> $file"

if (-not $Wait) { exit 0 }
if ($WaitTimeoutSec -le 0) { $WaitTimeoutSec = if ($TimeoutSec -gt 0) { $TimeoutSec + 120 } else { 3600 } }

$deadline = (Get-Date).AddSeconds($WaitTimeoutSec)
$outFile = Join-Path $outDir "$Id.json"
while ((Get-Date) -lt $deadline) {
    if (Test-Path $outFile) {
        Start-Sleep -Milliseconds 200
        $res = Get-Content $outFile -Raw -Encoding UTF8 | ConvertFrom-Json
        Write-Host ("result: ok={0} exit={1} seconds={2} log={3}" -f $res.ok, $res.exit, $res.seconds, $res.log)
        if ($res.ok) { exit 0 } else { exit 4 }
    }
    Start-Sleep -Seconds 2
}
Write-Warning "timed out waiting for $Id (the job may still be running; check out/ later)"
exit 3
