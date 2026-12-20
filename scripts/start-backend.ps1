# SAYRON — Start Local FastAPI Backend (Windows)
# Run from the project root in PowerShell:
#   .\scripts\start-backend.ps1

$ErrorActionPreference = "Stop"

$venvPython = ".\backend\.venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Error "Python virtual environment not found. Run .\scripts\setup-windows.ps1 first."
}

Push-Location ".\backend"
try {
    Write-Host "Starting SAYRON FastAPI backend at http://127.0.0.1:8000 ..." -ForegroundColor Cyan
    & .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
} finally {
    Pop-Location
}
