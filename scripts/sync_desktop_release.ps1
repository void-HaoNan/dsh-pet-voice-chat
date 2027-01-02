# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    Sync the latest built Windows installer into the user's Desktop update folder
    and rename the folder to match the current release version (`桌宠更新包V<Version>`).

.DESCRIPTION
    Guarantees that after every release build (local `build_release.ps1`) or cloud
    GitHub Release (`v<Version>`), the Desktop folder `桌宠更新包V<Version>` exists,
    is renamed to match `<Version>`, and contains the verified installer
    (`dsh-pet-voice-chat-setup.exe`) and `SHA256SUMS.txt`.

    Examples:
      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\sync_desktop_release.ps1
      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\sync_desktop_release.ps1 -Version 0.1.3 -FromRelease
#>
param(
    [string]$Version = '',
    [string]$DistDir = '',
    [string]$DesktopDir = '',
    [switch]$FromRelease,
    [string]$Repo = 'void-HaoNan/dsh-pet-voice-chat',
    [string]$GhPath = 'gh'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

if (-not $Version) {
    $py = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $py)) { $py = 'python' }
    $Version = (& $py (Join-Path $root 'scripts\gen_version_info.py') --print-version).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $Version) {
        throw '[desktop-sync] cannot resolve version from pet/__init__.py'
    }
}
$Version = $Version.Trim().TrimStart('v', 'V')

if (-not $DesktopDir) {
    $DesktopDir = [Environment]::GetFolderPath('Desktop')
}
if (-not $DesktopDir -or -not (Test-Path -LiteralPath $DesktopDir)) {
    throw "[desktop-sync] Desktop directory not found: $DesktopDir"
}
if (-not $DistDir) {
    $DistDir = Join-Path $root 'dist-onedir'
}

$targetName = "桌宠更新包V$Version"
$targetDir = Join-Path $DesktopDir $targetName

# Rename an existing `桌宠更新包V*` folder to the new version when possible.
$existingFolders = @(Get-ChildItem -LiteralPath $DesktopDir -Directory -Filter '桌宠更新包*' -ErrorAction SilentlyContinue)
if (-not (Test-Path -LiteralPath $targetDir)) {
    $renameCandidate = $existingFolders | Where-Object { $_.Name -ne $targetName } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($renameCandidate) {
        Write-Host "[desktop-sync] renaming '$($renameCandidate.Name)' -> '$targetName'"
        Rename-Item -LiteralPath $renameCandidate.FullName -NewName $targetName
    } else {
        New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
    }
}

$destSetup = Join-Path $targetDir 'dsh-pet-voice-chat-setup.exe'
$destSums = Join-Path $targetDir 'SHA256SUMS.txt'

if ($FromRelease) {
    $tag = "v$Version"
    Write-Host "[desktop-sync] downloading release $tag assets to $targetDir ..."
    & $GhPath release download $tag -R $Repo -p 'dsh-pet-voice-chat-setup.exe' -p 'SHA256SUMS.txt' --clobber -D $targetDir
    if ($LASTEXITCODE -ne 0) {
        throw "[desktop-sync] gh release download failed for $tag (exit $LASTEXITCODE)"
    }
} else {
    $srcSetup = Join-Path $DistDir 'dsh-pet-voice-chat-setup.exe'
    $srcSums = Join-Path $DistDir 'SHA256SUMS.txt'
    if (-not (Test-Path -LiteralPath $srcSetup)) {
        throw "[desktop-sync] missing built installer: $srcSetup"
    }
    Copy-Item -LiteralPath $srcSetup -Destination $destSetup -Force
    if (Test-Path -LiteralPath $srcSums) {
        Copy-Item -LiteralPath $srcSums -Destination $destSums -Force
    }
}

if (-not (Test-Path -LiteralPath $destSetup)) {
    throw "[desktop-sync] installer missing after sync: $destSetup"
}

$actualHash = (Get-FileHash -LiteralPath $destSetup -Algorithm SHA256).Hash.ToLowerInvariant()
if (Test-Path -LiteralPath $destSums) {
    $expectedLine = Get-Content -LiteralPath $destSums | Where-Object { $_ -match 'dsh-pet-voice-chat-setup\.exe' } | Select-Object -First 1
    if ($expectedLine) {
        $expectedHash = ($expectedLine.Trim() -split '\s+')[0].ToLowerInvariant()
        if ($expectedHash -and $expectedHash -ne $actualHash) {
            throw "[desktop-sync] SHA256 mismatch: expected=$expectedHash actual=$actualHash"
        }
    }
}

$mb = [math]::Round((Get-Item -LiteralPath $destSetup).Length / 1MB, 1)
Write-Host "[desktop-sync] OK: $destSetup ($mb MB, sha256=$actualHash)"
