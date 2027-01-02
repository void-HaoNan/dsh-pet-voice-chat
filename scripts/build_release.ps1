# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    Official Windows release orchestration for dsh-pet-voice-chat.

.DESCRIPTION
    One command from source to release artifacts (run from anywhere):

      version -> onedir build (release variant) -> sign exe -> portable zip
              -> Inno Setup installer -> sign installer -> installer smoke
              -> update.json manifest -> manifest check

    Outputs (dist-onedir/):
      dsh-pet-voice-chat/                 PyInstaller onedir directory
      dsh-pet-voice-chat-portable.zip     portable package (signed exe inside)
      dsh-pet-voice-chat-setup.exe        Inno Setup installer
      update.json                         release manifest (also written to repo root)

    The installer step needs Inno Setup 6 (ISCC.exe on PATH or in the default
    install locations). Signing is optional: without DSH_SIGN_PFX_BASE64 the
    script prints a notice and produces an unsigned build.

    Examples:
      powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
      powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1 -SkipBuild -SkipSmoke
#>
param(
    [string]$Version = '',
    [switch]$SkipBuild,
    [switch]$SkipInstaller,
    [switch]$SkipSmoke,
    [switch]$SkipDesktopSync,
    [string]$NotesFile = ''
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

if (-not $Version) {
    $Version = (& python scripts\gen_version_info.py --print-version).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $Version) { throw '[release] cannot resolve version from pet/__init__.py' }
}
Write-Host "[release] version $Version"

$appDir = Join-Path $root 'dist-onedir\dsh-pet-voice-chat'
$exe = Join-Path $appDir 'dsh-pet-voice-chat.exe'
$zip = Join-Path $root 'dist-onedir\dsh-pet-voice-chat-portable.zip'
$setup = Join-Path $root 'dist-onedir\dsh-pet-voice-chat-setup.exe'

if (-not $SkipBuild) {
    # -SkipZip: the portable zip must be packed AFTER signing the exe, so the zip
    # never ships an unsigned copy. It is created below.
    & powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_onedir.ps1 -Variant release -SkipZip
    if ($LASTEXITCODE -ne 0) { throw "[release] build_onedir failed: $LASTEXITCODE" }
}

if (-not (Test-Path -LiteralPath $exe)) { throw "[release] missing exe: $exe" }

& powershell -NoProfile -ExecutionPolicy Bypass -File scripts\sign_windows.ps1 -Path $exe
if ($LASTEXITCODE -ne 0) { throw "[release] sign exe failed: $LASTEXITCODE" }

Write-Host '[release] packing portable zip...'
Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $appDir '*') -DestinationPath $zip -CompressionLevel Optimal
if (-not (Test-Path -LiteralPath $zip)) { throw "[release] portable zip missing: $zip" }
Write-Host ("[release] {0} ({1:N1} MB)" -f $zip, ((Get-Item -LiteralPath $zip).Length / 1MB))

if (-not $SkipInstaller) {
    $isccCandidates = @()
    $isccCmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($isccCmd) { $isccCandidates += $isccCmd.Source }
    if ($env:LOCALAPPDATA) { $isccCandidates += (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe') }
    if (${env:ProgramFiles(x86)}) { $isccCandidates += (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe') }
    if ($env:ProgramFiles) { $isccCandidates += (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe') }
    $iscc = $isccCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (-not $iscc) { throw '[release] ISCC.exe not found; install Inno Setup 6 (or put ISCC on PATH)' }

    Write-Host "[release] compiling installer with $iscc ..."
    & $iscc "/DMyAppVersion=$Version" (Join-Path $root 'packaging\dsh-pet-voice-chat.iss')
    if ($LASTEXITCODE -ne 0) { throw "[release] ISCC failed: $LASTEXITCODE" }
    if (-not (Test-Path -LiteralPath $setup)) { throw "[release] missing installer: $setup" }

    & powershell -NoProfile -ExecutionPolicy Bypass -File scripts\sign_windows.ps1 -Path $setup
    if ($LASTEXITCODE -ne 0) { throw "[release] sign installer failed: $LASTEXITCODE" }

    if (-not $SkipSmoke) {
        & powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_installer.ps1 -Installer $setup
        if ($LASTEXITCODE -ne 0) { throw "[release] verify_installer failed: $LASTEXITCODE" }
    }
}

# Release manifest: single source of truth for the updater (update.json).
$manifestArgs = @('scripts\gen_update_manifest.py', '--write', '--dist', 'dist-onedir', '--tag', "v$Version")
if ($NotesFile) { $manifestArgs += @('--notes-file', $NotesFile) }
& python @manifestArgs
if ($LASTEXITCODE -ne 0) { throw "[release] gen_update_manifest failed: $LASTEXITCODE" }
& python scripts\gen_update_manifest.py --check --dist dist-onedir
if ($LASTEXITCODE -ne 0) { throw '[release] update.json check failed' }

if (-not $SkipInstaller -and -not $SkipDesktopSync -and $env:GITHUB_ACTIONS -ne 'true') {
    & powershell -NoProfile -ExecutionPolicy Bypass -File scripts\sync_desktop_release.ps1 -Version $Version -DistDir (Join-Path $root 'dist-onedir')
    if ($LASTEXITCODE -ne 0) { throw "[release] sync_desktop_release failed: $LASTEXITCODE" }
}

Write-Host '[release] done.'
Write-Host "  exe:       $exe"
Write-Host "  portable:  $zip"
if (-not $SkipInstaller) { Write-Host "  installer: $setup" }
Write-Host "  manifest:  $(Join-Path $root 'update.json')"
