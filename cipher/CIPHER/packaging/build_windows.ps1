<#
.SYNOPSIS
  Builds a standalone Windows dist\CIPHER\CIPHER.exe package via PyInstaller.
.DESCRIPTION
  Run from CIPHER\ root on Windows 10/11 PowerShell:
    .\packaging\build_windows.ps1 [-BundleChromium]
#>
param(
    [switch]$BundleChromium
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
}

& .venv\Scripts\python.exe -m pip install --upgrade pip
& .venv\Scripts\pip.exe install -r requirements.txt

Write-Host "Running CIPHER offline test suite before packaging..." -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = "offscreen"
& .venv\Scripts\pytest.exe -v

if ($BundleChromium) {
    Write-Host "Ensuring Playwright Chromium is installed for bundling..." -ForegroundColor Cyan
    & .venv\Scripts\playwright.exe install chromium
    $env:CIPHER_BUNDLE_PLAYWRIGHT = "1"
} else {
    Remove-Item Env:CIPHER_BUNDLE_PLAYWRIGHT -ErrorAction SilentlyContinue
}

Write-Host "Building dist\CIPHER\CIPHER.exe with PyInstaller..." -ForegroundColor Cyan
& .venv\Scripts\pyinstaller.exe --clean --noconfirm packaging\cipher.spec

Write-Host "Build complete: $ProjectRoot\dist\CIPHER\CIPHER.exe" -ForegroundColor Green
if (-not $BundleChromium) {
    Write-Host "Note: End-user PCs using Browser Automation should run 'playwright install chromium' once (or rebuild with -BundleChromium)." -ForegroundColor Yellow
}
