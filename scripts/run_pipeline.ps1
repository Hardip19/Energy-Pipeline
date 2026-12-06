# Run the Energy Pipeline and open the Streamlit dashboard in the browser.
# Usage: powershell -ExecutionPolicy Bypass -File .\scripts\run_pipeline.ps1

param(
    [switch]$SkipPipeline,
    [int]$Port = 8501
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
$Dashboard = Join-Path $Repo "dashboard\app.py"

if (-not (Test-Path $Python)) {
    throw "Python environment not found: $Python"
}

Set-Location $Repo
$env:PYTHONIOENCODING = "utf-8"

if (-not $SkipPipeline) {
    Write-Host "Running the Energy Pipeline..." -ForegroundColor Cyan
    & $Python -m pipeline.run
    $PipelineExitCode = $LASTEXITCODE

    if ($PipelineExitCode -ne 0) {
        Write-Warning "The pipeline finished with exit code $PipelineExitCode. The dashboard will still be opened using the latest available results."
    }
    else {
        Write-Host "Pipeline completed successfully." -ForegroundColor Green
    }
}

$Url = "http://127.0.0.1:$Port"
Write-Host "Starting the dashboard at $Url ..." -ForegroundColor Cyan

$ArgumentList = @(
    "-m", "streamlit", "run", "`"$Dashboard`"",
    "--server.address", "127.0.0.1",
    "--server.port", "$Port",
    "--server.headless", "true"
)

$DashboardProcess = Start-Process -FilePath $Python `
    -ArgumentList $ArgumentList `
    -WorkingDirectory $Repo `
    -PassThru

$Ready = $false
$Deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $Deadline) {
    if ($DashboardProcess.HasExited) {
        break
    }

    try {
        $Response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
        if ($Response.StatusCode -eq 200) {
            $Ready = $true
            break
        }
    }
    catch {
        Start-Sleep -Milliseconds 500
    }
}

if (-not $Ready) {
    if ($DashboardProcess.HasExited) {
        throw "The dashboard stopped during startup (exit code $($DashboardProcess.ExitCode))."
    }
    throw "The dashboard did not become ready within 30 seconds at $Url"
}

Write-Host "Opening $Url in your browser..." -ForegroundColor Green
Start-Process $Url

Write-Host "Dashboard is running. Close this window or press Ctrl+C to stop the dashboard process." -ForegroundColor Yellow
Wait-Process -Id $DashboardProcess.Id
