# Registers ClaudeAuto-CloudCollectorDispatch: every 30 minutes runs scripts/dispatch_workflows.ps1, which
# starts the cloud collector and, once a day after their slot, Shipping collect and fdp cloud-collect.
# Why: GitHub drops most scheduled runs (the 7,37 schedule fired ~2x/day on 2026-12-09..11), which leaves
# the cloud heartbeat stale and every GitHub/Databricks/HF job Unknown. workflow_dispatch starts at once.
# The run still happens on GitHub with the repo's secrets; this PC only asks for it (uses gh's login).
# Covers the hours the PC is on; Supabase pg_cron (sql/dispatch_cron.sql) is meant to cover the rest.
# Uses the hidden-window wrapper and never gates on battery, like the other ClaudeAuto tasks.
$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'dispatch_workflows.ps1'
$pythonw = 'C:\ProgramData\anaconda3\pythonw.exe'
$wrapper = Join-Path $env:USERPROFILE 'Scripts\run_hidden.pyw'
$args = "`"$wrapper`" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $args
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 30)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName 'ClaudeAuto-CloudCollectorDispatch' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'Pipeline dashboard: start GitHub workflows GitHub runs late (every 30 min)' `
    -Force | Out-Null
Get-ScheduledTask 'ClaudeAuto-CloudCollectorDispatch' | Get-ScheduledTaskInfo
