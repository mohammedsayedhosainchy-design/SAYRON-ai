# SAYRON — Stage 1 Windows Setup Script
# Run from the project root in PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1

$ErrorActionPreference = "Stop"

Write-Host "=== SAYRON Stage 1 Setup (Windows) ===" -ForegroundColor Cyan

# 1. Check required tools
foreach ($tool in @("node", "npm", "python")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Error "Missing required tool: $tool. Please install it first (see README.md)."
    }
}

# 2. Frontend dependencies
Write-Host "`n[1/4] Installing frontend dependencies (npm install)..."
npm install

# 3. Backend Python virtual environment
Write-Host "`n[2/4] Setting up Python virtual environment in backend\.venv..."
if (-not (Test-Path ".\backend\.venv")) {
    python -m venv .\backend\.venv
}

Write-Host "`n[3/4] Installing backend Python dependencies..."
.\backend\.venv\Scripts\python.exe -m pip install --upgrade pip
.\backend\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt

# 4. Copy .env.example files if missing
Write-Host "`n[4/4] Preparing environment files..."
if (-not (Test-Path ".\.env")) {
    Copy-Item ".\.env.example" ".\.env"
    Write-Host "Created .env from .env.example"
}
if (-not (Test-Path ".\backend\.env")) {
    Copy-Item ".\backend\.env.example" ".\backend\.env"
    Write-Host "Created backend\.env from backend\.env.example"
}

Write-Host "`nSetup complete!" -ForegroundColor Green
Write-Host "Start backend:  .\scripts\start-backend.ps1"
Write-Host "Start frontend: npm run dev"
Write-Host "Start desktop:  .\scripts\start-desktop.ps1 (requires Rust + Tauri CLI)"
