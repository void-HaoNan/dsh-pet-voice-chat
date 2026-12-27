# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    Optional Authenticode signing step for dsh-pet-voice-chat release artifacts.

.DESCRIPTION
    Signs a single PE file (main exe or installer) when signing credentials are
    configured; otherwise prints a notice and exits 0 so unsigned local/CI builds
    keep working.

    Required environment variables (set from CI secrets):
      DSH_SIGN_PFX_BASE64    base64 of a .pfx code-signing certificate
      DSH_SIGN_PFX_PASSWORD  password of the .pfx
    Optional:
      DSH_SIGN_TIMESTAMP_URL timestamp server (default http://timestamp.digicert.com)

    Order matters: sign the main exe BEFORE compiling the installer, sign the
    installer AFTER ISCC, and compute SHA-256 hashes only after signing.
#>
param(
    [Parameter(Mandatory = $true)][string]$Path
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $Path)) {
    throw "[sign] file not found: $Path"
}

$pfxBase64 = $env:DSH_SIGN_PFX_BASE64
if (-not $pfxBase64) {
    Write-Host "[sign] DSH_SIGN_PFX_BASE64 not configured - skipping signing (unsigned build)"
    exit 0
}

function Find-SignTool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $roots = @()
    if (${env:ProgramFiles(x86)}) { $roots += (Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin') }
    if ($env:ProgramFiles) { $roots += (Join-Path $env:ProgramFiles 'Windows Kits\10\bin') }
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $found = Get-ChildItem -LiteralPath $root -Recurse -Filter 'signtool.exe' -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return ''
}

$signTool = Find-SignTool
if (-not $signTool) {
    throw "[sign] signtool.exe not found; install the Windows SDK or set DSH_SIGN_PFX_BASE64 only on runners with signtool"
}

$pfxPath = Join-Path $env:TEMP ("dsh-sign-" + [guid]::NewGuid().ToString('N') + '.pfx')
$timestampUrl = $env:DSH_SIGN_TIMESTAMP_URL
if (-not $timestampUrl) { $timestampUrl = 'http://timestamp.digicert.com' }

try {
    [System.IO.File]::WriteAllBytes($pfxPath, [Convert]::FromBase64String($pfxBase64))
    $signArgs = @('sign', '/fd', 'SHA256', '/f', $pfxPath, '/tr', $timestampUrl, '/td', 'SHA256')
    if ($env:DSH_SIGN_PFX_PASSWORD) {
        $signArgs += @('/p', $env:DSH_SIGN_PFX_PASSWORD)
    }
    $signArgs += $Path
    & $signTool @signArgs
    if ($LASTEXITCODE -ne 0) { throw "[sign] signtool sign failed: $LASTEXITCODE ($Path)" }
    & $signTool verify /pa /all $Path
    if ($LASTEXITCODE -ne 0) { throw "[sign] signtool verify failed: $LASTEXITCODE ($Path)" }
    Write-Host "[sign] signed and verified: $Path"
} finally {
    Remove-Item -LiteralPath $pfxPath -Force -ErrorAction SilentlyContinue
}
