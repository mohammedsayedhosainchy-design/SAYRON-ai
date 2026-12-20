# SAYRON — Build Native Windows Desktop Installer (.exe / .msi)
# Produces standalone installable Windows packages via Tauri 2:
#   src-tauri\target\release\bundle\nsis\SAYRON_0.1.0_x64-setup.exe
#   src-tauri\target\release\bundle\msi\SAYRON_0.1.0_x64_en-US.msi
#
# Run from project root in PowerShell:
#   .\scripts\build-windows.ps1

$ErrorActionPreference = "Stop"

foreach ($tool in @("node", "npm", "cargo")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Error "Missing required tool: $tool. Install prerequisites listed in README.md."
    }
}

Write-Host "=== Building SAYRON Native Windows Desktop Application ===" -ForegroundColor Cyan
Write-Host "Compiling frontend assets and Tauri 2 NSIS/MSI Windows installers..."
npx @tauri-apps/cli@2 build

Write-Host "`nBuild finished!" -ForegroundColor Green
Write-Host "Find your Windows installers in:"
Write-Host "  src-tauri\target\release\bundle\nsis\"
Write-Host "  src-tauri\target\release\bundle\msi\"
