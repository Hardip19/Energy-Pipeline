# Daily pipeline run for Windows Task Scheduler (see docs/scheduling.md).
# Runs the full pipeline with the project's virtual environment and writes a
# dated log file to logs/. Log files older than $KeepDays days are deleted.

$ErrorActionPreference = "Stop"
$KeepDays = 30

$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
$LogDir = Join-Path $Repo "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir ("run_{0:yyyy-MM-dd_HHmm}.log" -f (Get-Date))

Set-Location $Repo
$env:PYTHONIOENCODING = "utf-8"
# Python logs to stderr. Windows PowerShell 5 would turn each stderr line into
# an error record, so the output is redirected by Start-Process instead; this
# also captures a traceback if Python crashes before logging starts.
$Proc = Start-Process -FilePath $Python -ArgumentList "-m", "pipeline.run" -WorkingDirectory $Repo `
    -RedirectStandardError $Log -RedirectStandardOutput "$Log.stdout" -NoNewWindow -Wait -PassThru
$Code = $Proc.ExitCode
if ((Test-Path "$Log.stdout") -and ((Get-Item "$Log.stdout").Length -eq 0)) { Remove-Item "$Log.stdout" }

Get-ChildItem $LogDir -Filter "run_*.log" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
    Remove-Item -Force

exit $Code
