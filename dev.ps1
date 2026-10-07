# Reconciling Tool - Windows dev script (PowerShell twin of the Makefile).
#
# Usage:  .\dev.ps1 <target>      e.g.  .\dev.ps1 setup   /   .\dev.ps1 dev
# If scripts are blocked, run once:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

param([string]$Target = "help")

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Venv = Join-Path $Backend ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"
$Uvicorn = Join-Path $Venv "Scripts\uvicorn.exe"
$DataDir = Join-Path $env:APPDATA "FamilyOfficeRecon"

function Need-Venv { if (-not (Test-Path $Uvicorn)) { throw "Backend venv missing. Run '.\dev.ps1 setup' first." } }
function Need-Node { if (-not (Test-Path (Join-Path $Frontend "node_modules"))) { throw "Frontend deps missing. Run '.\dev.ps1 setup' first." } }
# Native tools don't throw on failure; stop the script if one exits non-zero.
function Check { if ($LASTEXITCODE -ne 0) { throw "Command failed (exit $LASTEXITCODE)." } }

switch ($Target) {
  "setup" {
    # `py -3.12` is the Windows Python launcher; it finds 3.12 even if another Python is first on PATH.
    py -3.12 -m venv $Venv; Check
    & $Py -m pip install --upgrade pip; Check
    & $Py -m pip install -e "$Backend[dev]"; Check
    Push-Location $Frontend
    try { npm install; Check; npx playwright install chromium; Check } finally { Pop-Location }
    Write-Host "`nSetup complete. Run '.\dev.ps1 dev' to boot the app."
  }
  "dev" {
    Need-Venv; Need-Node
    Write-Host "Starting backend on :8000 (new window) and frontend on :5173 (here). Close both to stop."
    Start-Process powershell -WorkingDirectory $Backend -ArgumentList "-NoExit", "-Command", "& '$Uvicorn' app.main:app --reload --host 127.0.0.1 --port 8000"
    Push-Location $Frontend
    try { npm run dev -- --host 127.0.0.1 } finally { Pop-Location }
  }
  "backend" {
    Need-Venv
    Push-Location $Backend
    try { & $Uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 } finally { Pop-Location }
  }
  "frontend" {
    Need-Node
    Push-Location $Frontend
    try { npm run dev -- --host 127.0.0.1 } finally { Pop-Location }
  }
  "typecheck" {
    Push-Location $Frontend
    try { npx tsc --noEmit; Check } finally { Pop-Location }
    $Ruff = Join-Path $Venv "Scripts\ruff.exe"
    if (Test-Path $Ruff) { & $Ruff check $Backend } else { Write-Host "(ruff not installed; skip)" }
  }
  "test" {
    Need-Venv
    & (Join-Path $Venv "Scripts\pytest.exe") -q (Join-Path $Backend "tests"); Check
  }
  "e2e" {
    Need-Venv; Need-Node
    Push-Location $Frontend
    try { npx playwright test; Check } finally { Pop-Location }
  }
  "reset-dev-db" {
    if (Test-Path $DataDir) { Write-Host "Removing $DataDir"; Remove-Item -Recurse -Force $DataDir }
    else { Write-Host "No dev DB found at $DataDir" }
  }
  "clean" {
    foreach ($p in $Venv, (Join-Path $Frontend "node_modules"), (Join-Path $Frontend "dist")) {
      if (Test-Path $p) { Remove-Item -Recurse -Force $p }
    }
    Get-ChildItem $Backend -Filter *.egg-info -Directory | Remove-Item -Recurse -Force
  }
  default {
    Write-Host "Reconciling Tool - .\dev.ps1 targets (Windows twin of the Makefile)"
    Write-Host ""
    Write-Host "  setup           Install backend (venv + pip) and frontend (npm) deps"
    Write-Host "  dev             Run backend (new window) and frontend together"
    Write-Host "  backend         Run only the backend (uvicorn on :8000)"
    Write-Host "  frontend        Run only the frontend (vite on :5173)"
    Write-Host "  typecheck       Run frontend TS check + backend ruff lint"
    Write-Host "  test            Run backend pytest suite"
    Write-Host "  e2e             Run browser end-to-end tests (Playwright) on a throwaway DB"
    Write-Host "  reset-dev-db    Delete the local dev DB (%APPDATA%\FamilyOfficeRecon)"
    Write-Host "  clean           Remove venv, node_modules, build artefacts"
  }
}
