# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    Installer smoke test: silent install -> frozen self-check -> silent uninstall.

.DESCRIPTION
    Runs the real Inno Setup installer in a throwaway directory with isolated
    APPDATA / LOCALAPPDATA, then verifies:
      1. silent install exits 0 and installs dsh-pet-voice-chat.exe;
      2. the installed exe passes `--self-check` (imports, bundled resources,
         ffmpeg) with an isolated data directory;
      3. silent uninstall exits 0, removes the program, and keeps user data
         (DSH_PET_UNINSTALL_SILENT=1 makes --uninstall-data non-interactive and
         default to keeping data).

    Run this in CI or on a disposable Windows machine: the uninstaller performs
    real system cleanup (Claude hooks / DSH bridge). This script backs up and
    restores the HKCU Run autostart value so a dev machine's autostart entry is
    not lost.

    Examples:
      powershell -ExecutionPolicy Bypass -File scripts\verify_installer.ps1
      powershell -ExecutionPolicy Bypass -File scripts\verify_installer.ps1 -KeepTemp
#>
param(
    [string]$Installer = 'dist-onedir\dsh-pet-voice-chat-setup.exe',
    [switch]$KeepTemp
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not [System.IO.Path]::IsPathRooted($Installer)) { $Installer = Join-Path $root $Installer }
if (-not (Test-Path -LiteralPath $Installer)) { throw "[installer-smoke] installer not found: $Installer" }

$tmp = Join-Path $env:TEMP ("dsh-installer-smoke-" + [guid]::NewGuid().ToString('N'))
$appDir = Join-Path $tmp 'app'
$appData = Join-Path $tmp 'appdata'
$localAppData = Join-Path $tmp 'localappdata'
New-Item -ItemType Directory -Path $appDir, $appData, $localAppData -Force | Out-Null

$oldAppData = $env:APPDATA
$oldLocal = $env:LOCALAPPDATA
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$runName = 'dsh-pet-voice-chat'
$hadRun = $false
$runValue = $null
try {
    $runValue = (Get-ItemProperty -Path $runKey -Name $runName -ErrorAction Stop).$runName
    $hadRun = $true
} catch {
    $hadRun = $false
}

$failed = $null
try {
    $env:APPDATA = $appData
    $env:LOCALAPPDATA = $localAppData
    $env:DSH_PET_UNINSTALL_SILENT = '1'

    Write-Host "[installer-smoke] silent install: $Installer"
    $installArgs = @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
        "/DIR=`"$appDir`"", "/LOG=`"$tmp\install.log`""
    )
    $install = Start-Process -FilePath $Installer -ArgumentList $installArgs -Wait -PassThru
    if ($install.ExitCode -ne 0) { throw "[installer-smoke] installer exit code $($install.ExitCode)" }

    $exe = Join-Path $appDir 'dsh-pet-voice-chat.exe'
    if (-not (Test-Path -LiteralPath $exe)) { throw "[installer-smoke] installed exe missing: $exe" }

    Write-Host '[installer-smoke] frozen --self-check'
    $reportPath = Join-Path $tmp 'selfcheck.json'
    $selfCheck = Start-Process -FilePath $exe `
        -ArgumentList @('--self-check', '--self-check-out', "`"$reportPath`"") -Wait -PassThru
    if ($selfCheck.ExitCode -ne 0) { throw "[installer-smoke] self-check exit code $($selfCheck.ExitCode)" }
    if (-not (Test-Path -LiteralPath $reportPath)) { throw '[installer-smoke] self-check report missing' }
    $report = Get-Content -LiteralPath $reportPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $report.ok) {
        $failedImports = @($report.imports.PSObject.Properties | Where-Object { -not $_.Value.ok } | ForEach-Object { $_.Name })
        $failedResources = @($report.resources.PSObject.Properties | Where-Object { -not $_.Value.ok } | ForEach-Object { $_.Name })
        throw ("[installer-smoke] self-check ok=false; imports=[{0}] resources=[{1}]" -f ($failedImports -join ', '), ($failedResources -join ', '))
    }
    Write-Host ("[installer-smoke] self-check ok (version {0})" -f $report.version)

    # Sentinel: silent uninstall must keep user data.
    $dataDir = Join-Path $appData 'dsh-pet-voice-chat'
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
    $sentinel = Join-Path $dataDir 'keep.txt'
    [System.IO.File]::WriteAllText($sentinel, 'keep', [System.Text.UTF8Encoding]::new($false))

    Write-Host '[installer-smoke] silent uninstall'
    $unins = Join-Path $appDir 'unins000.exe'
    if (-not (Test-Path -LiteralPath $unins)) { throw '[installer-smoke] unins000.exe missing' }
    $uninstall = Start-Process -FilePath $unins -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -Wait -PassThru
    if ($uninstall.ExitCode -ne 0) { throw "[installer-smoke] uninstaller exit code $($uninstall.ExitCode)" }

    $deadline = (Get-Date).AddSeconds(90)
    while ((Test-Path -LiteralPath $exe) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
    if (Test-Path -LiteralPath $exe) { throw "[installer-smoke] exe still present after uninstall: $exe" }
    if (-not (Test-Path -LiteralPath $sentinel)) { throw '[installer-smoke] silent uninstall deleted user data' }
    Write-Host '[installer-smoke] OK'
} catch {
    $failed = $_
    Write-Host "[installer-smoke] FAILED: $($_.Exception.Message)" -ForegroundColor Red
    if (Test-Path -LiteralPath (Join-Path $tmp 'install.log')) {
        Write-Host "[installer-smoke] temp kept for diagnosis: $tmp"
        $KeepTemp = $true
    }
} finally {
    $env:APPDATA = $oldAppData
    $env:LOCALAPPDATA = $oldLocal
    Remove-Item Env:\DSH_PET_UNINSTALL_SILENT -ErrorAction SilentlyContinue
    try {
        if ($hadRun) {
            Set-ItemProperty -Path $runKey -Name $runName -Value $runValue -ErrorAction Stop
        } else {
            Remove-ItemProperty -Path $runKey -Name $runName -ErrorAction SilentlyContinue
        }
    } catch {
        Write-Host "[installer-smoke] warning: could not restore HKCU Run value: $($_.Exception.Message)" -ForegroundColor Yellow
    }
    if (-not $KeepTemp) {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Write-Host "[installer-smoke] temp kept: $tmp"
    }
}

if ($failed) { exit 1 }
exit 0
