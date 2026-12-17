# Run a harmless file job on one machine

This is a plumbing check, **not** a GPU benchmark. [hello.py](hello.py) uses only the Python standard library. The directory name describes a possible destination, not a hardware requirement.

## 🧪 Terminal A: start a disposable queue

Use a normal user in an isolated Windows environment. Open Windows PowerShell at the repository root in **both** terminals. This walkthrough creates only a new mailbox under your temporary directory. If the directory already exists, stop and use a different name in both terminals. Do not point this example at an existing queue.

```powershell
$ErrorActionPreference = 'Stop'
$demo = Join-Path $env:TEMP 'weft-sample-001'
if (Test-Path -LiteralPath $demo) { throw 'Use a new sample directory.' }
$jobs = Join-Path $demo 'jobs'
New-Item -ItemType Directory -Path (Join-Path $jobs 'scripts') | Out-Null
Copy-Item .\examples\gpu-job\hello.py (Join-Path $jobs 'scripts\hello.py')
$config = Join-Path $demo 'sample.json'
@{
  nodeName = 'node-a'
  dropbox = $demo
  stateDir = Join-Path $demo 'local'
  pythonExe = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
  jobDefaultTimeout = 60
} | ConvertTo-Json | Out-File -LiteralPath $config -Encoding utf8 -NoClobber
.\tools\queue\job_runner.ps1 -Config $config
```

The runner stays in the foreground. Leave this terminal open for the next step.

## 📤 Terminal B: submit once

```powershell
$demo = Join-Path $env:TEMP 'weft-sample-001'
$config = Join-Path $demo 'sample.json'
.\tools\queue\job_submit.ps1 -Config $config -Id sample-001 `
  -Script scripts/hello.py -JobArgs '--n','3' `
  -Cwd work/sample-001 -TimeoutSec 60 -Wait -WaitTimeoutSec 90
```

## 📥 Read the receipt and the artifact

A successful receipt includes `ok: true`, `exit: 0`, `timed_out: false`. The separate output `jobs/work/sample-001/result.json` should contain `n: 3`. The log is at `jobs/logs/sample-001.log` on the execution host. These runtime files include local details: keep them private.

If the wait expires, check the **same** ID again. A waiting client does not cancel the job. After the receipt is visible and the runner is idle, stop the foreground runner with Ctrl+C. This walkthrough deliberately leaves the sample for inspection. Use a new ID and output directory for a new attempt.

For another computer, configure the correct local paths separately and synchronize only the dedicated mailbox. Confirm delivery of the script before the request. Do not install optional maintenance tasks just to try this example.
