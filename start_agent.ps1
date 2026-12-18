# Windows launcher (counterpart of start_agent.sh)
# Starts Ollama if it isn't running, then launches the robot.
Set-Location $PSScriptRoot
$Host.UI.RawUI.WindowTitle = "Claudette - robot log"

function Test-Ollama {
    try { Invoke-RestMethod -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:11434/api/version" | Out-Null; return $true }
    catch { return $false }
}

if (-not (Test-Ollama)) {
    Write-Host "Starting Ollama..." -ForegroundColor Yellow
    $app = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
    $cli = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $cli) { $cli = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe" }
    if (Test-Path $app) { Start-Process $app }
    elseif (Test-Path $cli) { Start-Process $cli -ArgumentList "serve" -WindowStyle Hidden }
    else { Write-Host "Ollama is not installed - get it from https://ollama.com" -ForegroundColor Red }
    for ($i = 0; $i -lt 30 -and -not (Test-Ollama); $i++) { Start-Sleep -Seconds 1 }
}

Write-Host "Starting the robot... (close this window or press Escape in the robot window to quit)" -ForegroundColor Green
& .\venv\Scripts\python.exe -W ignore agent.py
if ($LASTEXITCODE -ne 0) {
    Write-Host "`nThe robot stopped with an error (code $LASTEXITCODE). See the messages above." -ForegroundColor Red
    Read-Host "Press Enter to close"
}
