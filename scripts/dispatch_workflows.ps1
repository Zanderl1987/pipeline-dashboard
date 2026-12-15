# Starts GitHub workflows whose schedules GitHub runs late or drops. Run every 30 minutes by the
# ClaudeAuto-CloudCollectorDispatch task (scripts/register_cloud_dispatch.ps1); uses gh's login.
#   - the dashboard's cloud collector: every time (its writes are upserts, so extra runs are harmless)
#   - each daily collect below: once its UTC start time has passed, if no run of it exists yet today.
#     The workflows' own gate jobs stop a second collect on the same day, so a late GitHub schedule
#     firing after this is harmless too.
# Supabase pg_cron (sql/dispatch_cron.sql) is meant to do the same while the PC is off.
$ErrorActionPreference = 'Continue'
$log = Join-Path $env:LOCALAPPDATA 'pipedash\dispatch.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
function Write-Log($msg) { "$((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm'))Z $msg" | Add-Content $log }

gh workflow run collect.yml -R Zanderl1987/pipeline-dashboard --ref main 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Log "dashboard collector: dispatch failed ($LASTEXITCODE)" }

$daily = @(
    @{ repo = 'Zanderl1987/ShippingDataPipeline'; workflow = 'collect.yml'; hour = 6; ref = 'main'
       args = @(); title = $null },
    @{ repo = 'Zanderl1987/financial-data-pipeline'; workflow = 'cloud-collect.yml'; hour = 11; ref = 'master'
       args = @('-f', 'prefix=raw'); title = '(raw)' },
    # Weekdays only: on a weekend there are no new bars, and a run takes ~7 h of Schwab calls.
    @{ repo = 'Zanderl1987/financial-data-pipeline'; workflow = 'universe-prices.yml'; hour = 22; ref = 'master'
       args = @('-f', 'prefix=raw'); title = '(raw)'; weekdays = $true }
)
$now = (Get-Date).ToUniversalTime()
$today = $now.ToString('yyyy-MM-dd')
foreach ($w in $daily) {
    if ($now.Hour -lt $w.hour) { continue }
    if ($w.weekdays -and $now.DayOfWeek -in 'Saturday', 'Sunday') { continue }
    $titles = gh api -X GET "repos/$($w.repo)/actions/workflows/$($w.workflow)/runs" -f "created=>=$today" `
        -f per_page=50 --jq '.workflow_runs[].display_title' 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Log "$($w.repo) $($w.workflow): could not list runs"; continue }
    $runs = @($titles | Where-Object { $_ -and (-not $w.title -or $_.EndsWith($w.title)) })
    if ($runs.Count -gt 0) { continue }
    gh workflow run $w.workflow -R $w.repo --ref $w.ref @($w.args) 2>&1 | Out-Null
    Write-Log "$($w.repo) $($w.workflow): dispatched (exit $LASTEXITCODE)"
}
