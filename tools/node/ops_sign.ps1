#!/usr/bin/env pwsh
# ops_sign.ps1 - attach an HMAC signature to an ops request.
#
# Usage (Windows PowerShell 5.1+):
#   .\tools\node\ops_sign.ps1 -RequestPath .\req.json `
#       -SecretFile C:\Weft\secrets\ops.key -OutFile .\req.signed.json
#
# The secret must be outside the Syncthing folder. Writes atomically.

[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$RequestPath,
    [Parameter(Mandatory)][string]$SecretFile,
    [string]$OutFile = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\common\weft.ps1')

if (-not (Test-Path -LiteralPath $RequestPath)) { throw "request not found: $RequestPath" }
if (-not (Test-Path -LiteralPath $SecretFile)) { throw "secret not found: $SecretFile" }
$req = Get-Content -LiteralPath $RequestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $req.id -or -not (Test-WeftSafeId ([string]$req.id))) { throw 'request has an invalid id' }
if (-not $req.action) { throw 'request has no action' }

$secret = Get-WeftSecret -Path $SecretFile
if (-not $secret) { throw 'secret file is empty or unreadable' }
$req | Add-Member -NotePropertyName sig -NotePropertyValue (
    Get-WeftHmac -Secret $secret -Text (Get-WeftRequestSignature -Request $req)) -Force

if (-not $OutFile) { $OutFile = $RequestPath }
Write-WeftJsonAtomic -Path $OutFile -Object $req
Write-Host "signed $($req.action) id=$($req.id) -> $OutFile"
