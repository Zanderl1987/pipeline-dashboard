# Registers ClaudeAuto-DashboardCollector: runs the PC collector every 5 minutes.
# Uses the hidden-window wrapper (no console window to close by accident) and never gates on battery.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$uv = (Get-Command uv).Source
$pythonw = 'C:\ProgramData\anaconda3\pythonw.exe'
$wrapper = Join-Path $env:USERPROFILE 'Scripts\run_hidden.pyw'
$args = "`"$wrapper`" `"$uv`" run --project `"$repo`" python -m pipedash.collect.pc"
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $args -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName 'ClaudeAuto-DashboardCollector' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'Pipeline dashboard: PC collector (every 5 min)' -Force | Out-Null
Get-ScheduledTask 'ClaudeAuto-DashboardCollector' | Get-ScheduledTaskInfo
