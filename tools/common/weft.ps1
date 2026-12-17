# weft.ps1 — shared helpers for the Weft tools.
#
# Dot-source this file from every PowerShell tool:
#   . "$PSScriptRoot\..\common\weft.ps1"
#
# Design goals: no external dependencies, PowerShell 5.1 compatible, atomic writes,
# canonical request signing, and paths kept out of the code.
#
# Do NOT set StrictMode or $ErrorActionPreference here: this file is dot-sourced by
# long-running loops whose error-handling policy must stay under caller control.

Set-StrictMode -Off

function Get-WeftConfig {
    <#
    .SYNOPSIS  Load weft.config.json and merge over built-in defaults.
    .PARAMETER Path  Config file path. Defaults to <repo>/config/weft.config.json.
    #>
    param([string]$Path = '')

    $defaults = [ordered]@{
        nodeName          = $env:COMPUTERNAME
        role              = 'node'                       # 'hub' or 'node'
        weftRoot        = (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent)
        dropbox           = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'dropbox')
        stateDir          = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'state')
        dshPort           = 3081
        dshRestartCmd     = ''
        wifiSsids         = @()
        opsActions        = @('status', 'forensics', 'restart-dsh', 'restart-tailscale', 'wifi-connect')
        opsMaxPerRun      = 3
        opsRequestTimeout = 180
        jobStableSeconds  = 2
        jobPollSeconds    = 3
        jobDefaultTimeout = 3600                         # safe default; override per job
        pythonExe         = ''
        pythonEnvDir      = ''
        anchorUrl         = ''                           # optional dead-man-switch URL
        hmacSecretFile    = ''                           # required for state-changing ops
    }

    if (-not $Path) {
        $Path = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'config\weft.config.json'
    }
    $cfg = [ordered]@{}
    foreach ($k in $defaults.Keys) { $cfg[$k] = $defaults[$k] }
    if (Test-Path $Path) {
        $user = Get-Content -Path $Path -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $user.PSObject.Properties) { $cfg[$p.Name] = $p.Value }
    } else {
        Write-Warning "Weft config not found: $Path (using defaults)"
    }
    return [pscustomobject]$cfg
}

function Write-WeftJsonAtomic {
    <# Write JSON so a reader never sees a half-written file. #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)]$Object,
        [int]$Depth = 8
    )
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $tmp = "$Path.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        $json = $Object | ConvertTo-Json -Depth $Depth
        [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding($false)))
        Move-Item -Path $tmp -Destination $Path -Force
    } finally {
        if (Test-Path $tmp) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    }
}

function Write-WeftLog {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Message
    )
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Add-Content -Path $Path -Value $line -Encoding UTF8
}

function Test-WeftPort {
    param([int]$Port, [string]$TargetHost = '127.0.0.1', [int]$TimeoutMs = 1200)
    $client = New-Object Net.Sockets.TcpClient
    try {
        $ok = $client.ConnectAsync($TargetHost, $Port).Wait($TimeoutMs)
        return [bool]$ok
    } catch { return $false }
    finally { $client.Close() }
}

function Test-WeftSafeId {
    <# Queue ids become filenames; reject separators, traversal and trailing dots/spaces. #>
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Value)
    if ($Value -eq '.' -or $Value -eq '..') { return $false }
    if ($Value.TrimEnd('.') -ne $Value -or $Value.TrimEnd(' ') -ne $Value) { return $false }
    return ($Value -match '^[A-Za-z0-9._-]{1,120}$')
}

function Test-WeftConfinedPath {
    <# True only when Candidate is Root itself or below Root (not Root-evil). #>
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string]$Candidate)
    $rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\')
    $full = [IO.Path]::GetFullPath($Candidate)
    return ($full.Equals($rootFull, [StringComparison]::OrdinalIgnoreCase) -or
            $full.StartsWith($rootFull + '\', [StringComparison]::OrdinalIgnoreCase))
}

function ConvertTo-WeftCanonicalJson {
    <# Deterministic JSON: object keys sorted, arrays preserved, invariant numbers. #>
    param($Value)
    if ($null -eq $Value) { return 'null' }
    if ($Value -is [string]) {
        return '"' + ($Value -replace '\\', '\\\\' -replace '"', '\"') + '"'
    }
    if ($Value -is [bool]) { return $(if ($Value) { 'true' } else { 'false' }) }
    if ($Value -is [int] -or $Value -is [long] -or $Value -is [int16] -or $Value -is [byte]) {
        return [Convert]::ToString($Value, [Globalization.CultureInfo]::InvariantCulture)
    }
    if ($Value -is [double] -or $Value -is [single] -or $Value -is [decimal]) {
        return [Convert]::ToString($Value, [Globalization.CultureInfo]::InvariantCulture)
    }
    if ($Value -is [System.Array]) {
        return '[' + ((@($Value) | ForEach-Object { ConvertTo-WeftCanonicalJson $_ }) -join ',') + ']'
    }
    if ($Value -is [System.Collections.IDictionary]) {
        $keys = @($Value.Keys | Sort-Object)
        return '{' + ((@($keys) | ForEach-Object {
            '"' + [string]$_ + '":' + (ConvertTo-WeftCanonicalJson $Value[$_])
        }) -join ',') + '}'
    }
    if ($Value -is [PSCustomObject]) {
        $props = @($Value.PSObject.Properties | Sort-Object Name)
        return '{' + ((@($props) | ForEach-Object {
            '"' + $_.Name + '":' + (ConvertTo-WeftCanonicalJson $_.Value)
        }) -join ',') + '}'
    }
    return '"' + ([string]$Value -replace '\\', '\\\\' -replace '"', '\"') + '"'
}

function Get-WeftHmac {
    <# HMAC-SHA256 hex over canonical request text. #>
    param([Parameter(Mandatory)][string]$Secret, [Parameter(Mandatory)][string]$Text)
    $hmac = New-Object System.Security.Cryptography.HMACSHA256
    try {
        $hmac.Key = [Text.Encoding]::UTF8.GetBytes($Secret)
        $hash = $hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))
        return ([BitConverter]::ToString($hash) -replace '-', '').ToLowerInvariant()
    } finally { $hmac.Dispose() }
}

function Get-WeftSecret {
    <# Read a secret from a file (trimmed). Returns '' when unset/missing. #>
    param([string]$Path = '')
    if (-not $Path -or -not (Test-Path $Path)) { return '' }
    return (Get-Content -Path $Path -Raw -Encoding UTF8).Trim()
}

function Get-WeftRequestSignature {
    <# Canonical string: "<id>|<action>|<canonical-json(args)>". #>
    param([Parameter(Mandatory)]$Request)
    $argsJson = if ($null -ne $Request.args) { ConvertTo-WeftCanonicalJson $Request.args } else { '{}' }
    return ('{0}|{1}|{2}' -f $Request.id, $Request.action, $argsJson)
}

function Send-WeftAnchor {
    <# Best-effort external heartbeat (dead-man switch). Never throws. #>
    param([string]$Url = '')
    if (-not $Url) { return }
    try { Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 8 | Out-Null } catch { }
}
