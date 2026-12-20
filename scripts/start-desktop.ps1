# SAYRON — Launch Native Windows Desktop App (Dev Mode)
# Tauri 2 opens the standalone desktop window and automatically starts the local
# Python + FastAPI backend if backend\.venv is installed via setup-windows.ps1.

$ErrorActionPreference = "Stop"

if (-not (Get-Command "cargo" -ErrorAction SilentlyContinue)) {
    Write-Error "Rust/Cargo is not installed. Install Rust from https://rustup.rs/ before launching the SAYRON Windows desktop app."
}

Write-Host "Launching SAYRON Windows Desktop App (Tauri 2)..." -ForegroundColor Cyan
npx @tauri-apps/cli@2 dev
