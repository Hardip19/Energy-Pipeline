# Register the daily pipeline run in Windows Task Scheduler (run once).
#
#   powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
#
# 14:30 Berlin time: the next day's day-ahead prices are published around
# 13:00, and DWD has published yesterday's weather by then.
# -StartWhenAvailable runs a missed run as soon as the PC is on again.
# Remove with:  Unregister-ScheduledTask -TaskName energy-pipeline-daily

param([string]$At = "14:30")

$Repo = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $Repo "scripts\run_daily.ps1"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$Script`"" -WorkingDirectory $Repo
$Trigger = New-ScheduledTaskTrigger -Daily -At $At
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName "energy-pipeline-daily" -Action $Action -Trigger $Trigger `
    -Settings $Settings -Description "Daily load, clean, check and analysis of German power market data" -Force
Write-Host "Registered 'energy-pipeline-daily' at $At every day. Logs go to $Repo\logs\"
