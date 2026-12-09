# Pipeline dashboard: design (2026-12-08)

Status: builder-checked, awaiting Zander's approval. The research behind it is in
`work-notes/cross-pipeline/DASHBOARD_RESEARCH_2026-12-08.md`, which covers the industry practice, the per-pipeline
signal inventory and the sources.

## 1. Intent

Zander runs about a dozen scheduled data pipelines across three places:
- his Windows PC (Task Scheduler);
- GitHub Actions;
- Databricks Free Edition.

Their health is scattered across log files, Task Scheduler, GitHub, Databricks, MLflow and Hugging Face, so problems go
unnoticed. On 2026-12-08, one expired Schwab login had been failing three jobs for about 10 days, each failure showing up
only in its own log file.

He wants **one public web page** that shows, at a glance:
- whether every pipeline is healthy;
- whether the data is fresh and right;
- whether the models still beat their baselines;
- what is about to break.

It should also work as a **portfolio piece**: a live, public example of data observability done properly, linked from his
resume site.

**Why now:** the PC can't stay on all the time, so jobs get missed silently. The next project moves the jobs to the
cloud, and this dashboard is how he'll see what that move fixes.

## 2. Goals, non-goals, anti-goals

**Goals**
- A public Streamlit app with five pages: Health (home), Data, Models, Reliability history, Limits.
- The page refreshes every few minutes (about 5) while open. Zander agreed "real-time" means this.
- It keeps working with the PC off:
  - cloud pipelines stay current;
  - the PC's jobs show their last known state, plus how long the PC has been offline.
- One problem card per root cause, not one per failing job.
- Every number shown with context: its target, normal range or history.
- A README good enough for a hiring manager: what it does, an architecture diagram, screenshots, and the design reasoning.

**Non-goals (v1)**
- Moving jobs off the PC. That is the next project. The collector must not assume it runs on Windows forever (see 5.2).
- Push alerts (email or phone). Databricks already emails on job failure. Can be added later.
- Replacing the Databricks `pipeline_monitor` notebook. It keeps running; its logic is reused (see 5.3).
- Fixing the pipelines' own problems, such as Schwab re-auth or the recurring validation warnings. The dashboard shows them; it doesn't fix them.
- Adding run logging to consumer-goods-price-pipeline. It is run by hand; the dashboard tracks it through its HF dataset.

**Anti-goals (failures even if it works)**
- **A page that's always red.** Known, accepted conditions must be acknowledgeable in config with a reason, so they show gray instead of red. Examples: 37 NO DATA tables in weekly validation, 22 recurring validation warnings.
- **Green when blind.** If a collector hasn't reported, the affected rows must say "unknown since X", never keep showing the last green.
- **Leaking anything sensitive in public:**
  - no raw error text (an Alpha Vantage error once printed both API keys into a log);
  - no local file paths;
  - no keys;
  - nothing personal (never the home address).
- **Burning free quotas.** It must not use Databricks serverless compute (daily cap, and idle-block risk) and must not hammer the HF or GitHub APIs.

## 3. Constraints

- **Free tier only:** Streamlit Community Cloud (public app), Supabase Free (500 MB Postgres, pauses after a week without database activity), GitHub Actions (free on public repos).
- **The PC is on part-time.** When it's off, Windows jobs don't run and the local collector doesn't report.
- **The hosted app is public.** It must hold only low-risk secrets. A Databricks personal access token has full user scope, so it must **not** be given to the hosted app.
- **Windows Task Scheduler rules:**
  - every new task runs through the hidden wrapper `C:\ProgramData\anaconda3\pythonw.exe ~\Scripts\run_hidden.pyw <exe> <args>`;
  - battery gating must be off (`-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries`).
- **Python on the PC:** `C:\ProgramData\anaconda3\python.exe`. Pass `encoding="utf-8"` on every file write.
- **CI:** run the same lint, type-check and test commands locally before pushing.

## 4. Approaches considered

| Approach | Trade-off | Outcome |
|---|---|---|
| Local web app on the PC | simplest, sees everything | rejected: PC isn't always on and can't be viewed away from home |
| Push status to Databricks + Databricks dashboard | already in use | rejected: every update spends Free Edition's daily compute; workspace was idle-blocked once; less customizable |
| Grafana Cloud free | standard ops tool, built-in alerts | rejected: short history retention; Models and Data pages fit poorly |
| Render free web service | any framework | rejected: sleeps after 15 min idle (~1 min cold start each visit) |
| **Streamlit Community Cloud + Supabase + collectors** | free, public, redeploys on git push, sleeps only after ~12 h idle; needs collectors because it can't see the PC | **chosen by Zander** |

Hugging Face Spaces was also considered and set aside: free CPU Spaces became unreliable in mid-2026.

## 5. The design

### 5.1 Architecture

```
  PC collector (every 5 min, when PC is on) ──┐
    Task Scheduler + local logs + creds        │ write
                                               ▼
  Cloud collector (GitHub Actions, ~30 min) ─▶ Supabase Postgres ◀── read ── Streamlit app (public)
    Databricks runs + MLflow + HF table scan       status + history        + live GitHub/HF calls on view
```

- **Who holds which key:**
  - The **app** holds a Supabase **read-only** key, a fine-grained GitHub token with read-only access to public repos, and optionally an HF read token.
  - Collectors hold the **write** keys.
  - Databricks tokens live only in the cloud collector's GitHub secrets and on the PC.
- **Fetched live by the app** (when a page is viewed, cached about 5 min): GitHub Actions runs for ShippingDataPipeline, plus HF dataset last-commit times. Both are cheap and need no sensitive key.
- **Fetched by the cloud collector:** Databricks job runs, MLflow metrics, and the HF table scan (Parquet footers, about 45 s). These are too slow, or need keys too powerful, to run on page view.
- **Fetched by the PC collector:** Task Scheduler results, the local summary logs, credential ages, the Alpha Vantage budget, disk use, and a heartbeat.
  - When the PC wakes up, the collector catches up from the logs, which are kept on disk, so nothing is lost except live timing.

### 5.2 Collectors

**PC collector**
- A new `ClaudeAuto-DashboardCollector` task runs every 5 minutes, through the hidden wrapper and with battery gating off.
- **What it reads:**
  - every enabled `ClaudeAuto-*` task, plus `SchwabUniverseIncrementalPrices`: last run, last result, next run;
  - the fdp `storage/quality_reports/*_summary_log.txt` files (formats are `date | OK/FAIL | message` and `date | FAIL (...) | N PASS | N FAIL | N SKIP | N validation warning(s)`);
  - `earnings_sentiment_tool/storage/pull_log.txt`;
  - the Schwab refresh-token issue date (the same data the preflight uses to print "expired N days ago"). Expiry is issue date + 7 days;
  - the Alpha Vantage calls used / budget (from `av_earnings_pacing_summary_log.txt`);
  - drive free space every run, and folder sizes once a day (a full `du` of `storage/` takes over 2 minutes).
- **Portability:** the collector code lives in the public repo. Machine-specific paths go in a local, uncommitted config file. Reading Task Scheduler sits behind one interface, so a Linux/cron source can replace it when jobs move.

**Cloud collector**
- A GitHub Actions workflow in the dashboard repo, on a schedule of about every 30 minutes. GitHub schedules can start late; that's acceptable, because these sources change daily or weekly.
- **What it reads:**
  - Databricks `jobs/runs/list` for the 7 scheduled jobs;
  - MLflow `runs/search` for the model metrics;
  - the HF table scan: rows, latest date, schema per table. It reuses `pipeline_monitor.py`'s footer reader and its "judge each table against its own update rhythm" logic.

### 5.3 Data model (Supabase)

The builder owns the exact schema; it needs to hold:

| Table | Holds |
|---|---|
| `jobs` | registry, loaded from a YAML file in the repo: id, display name, pipeline, where it runs, schedule, expected duration, status source, acknowledged conditions |
| `job_runs` | one row per run: job, start, end, status, pass/fail/skip counts, warning count, **cause category** (never raw text) |
| `heartbeats` | collector name, last seen |
| `credentials` | name, issued, expires |
| `quotas` | name, date, used, budget |
| `table_snapshots` | per HF table per scan: rows, latest date, last change, schema hash |
| `table_changes` | per HF table per content change: when it changed (its rhythm, without re-reading every scan) |
| `model_metrics` | model, run time, metric, value, baseline value |
| `resources` | disk free, storage folder sizes, HF dataset sizes |

**Cause categories** come from pattern rules in the collector, for example `SCHWAB_AUTH`, `QUOTA`, `NETWORK`, `TIMEOUT`, `PC_OFF`, `OTHER`. This is what lets three Schwab failures collapse into one problem card. Raw messages never leave the PC or GitHub Actions.

### 5.4 Jobs in scope (v1)

| Source | Jobs |
|---|---|
| Windows (fdp) | DailyPipelines, DailyAccumulators, SchwabUniverseIncrementalPrices, AVEarningsPacing, FundamentalsHFRefresh, PipelineQuality, TaskWatchdog |
| Windows (other) | TranscriptPull (earnings_sentiment_tool), PipelineExplorerScan |
| GitHub Actions | ShippingDataPipeline `collect.yml`, `warning.yml` |
| Databricks | pipeline monitor (weekly, Sundays), shipping / consumer goods / fdp tour / STR / CT.gov lakehouse notebooks |
| Manual | consumer-goods-price-pipeline and freight-rail-data-pipeline (each tracked through its HF dataset's last publish) |

**HF datasets on the Data page:**
- financial-data-pipeline
- financial-fundamentals
- shipping-data-pipeline
- consumer-goods-price-pipeline
- port-disruption-warnings
- freight-rail-data-pipeline (last updated 2026-08-26)

### 5.5 Pages

General rules on every page:
- status top-left;
- about 7 elements per view;
- gray when normal, color only for problems, using a colorblind-safe palette (no red/green pairs);
- every number shown beside its target, normal range or history;
- click from summary to pipeline to table.

1. **Health (home)**
   - Open problem cards: cause, jobs affected, days open, the fix where known (e.g. "run `scripts\schwab_reauth.py`").
   - A strip of expiring credentials and quotas.
   - One row per job: last run, result, duration vs its normal, next run.
   - A PC heartbeat line: "PC last reported X ago", with the jobs missed while it was off.
2. **Data:** per dataset, then per table:
   - freshness against the table's own rhythm;
   - row count against its normal range ("learning" until there's enough history);
   - schema changes since the last scan;
   - validation results (fdp weekly validate, coverage and depth audits).
3. **Models:** per model, the latest score against its baseline over time, plus when it was last trained. Starting set, all from MLflow:
   - Shipping chokepoint early flag: 3 of 4 drops caught, 3% false flags;
   - Shipping weekly forecast: MAE 0.109 vs 0.100 for "same as last week" (currently losing to the baseline);
   - CT.gov trial stopping: average precision 0.28 vs 0.17 base rate;
   - fdp SPY volatility forecast: RMSE 7.66 vs 9.62 persistence.
4. **Reliability history:**
   - success rate per job per week;
   - an incident list (start = first failure, end = next success);
   - downtime per month.
   - This is the Monte Carlo "data downtime" idea, simplified: incident duration replaces detect + fix time, because we can't measure when Zander noticed.
5. **Limits:**
   - API quotas (Alpha Vantage 25/day per internet address);
   - credential expiry dates;
   - disk free and the `storage/` breakdown (raw, Iceberg, curated);
   - HF dataset sizes.

### 5.6 Public-safety rules

- **The app only shows allowlisted fields.** A test fails the build if any table the app reads has a free-text message column.
- **Cause categories and fixed fix-text only.** Fix-text lives in the repo, not in collected data.
- **No local paths and no usernames from paths.** The repo YAML uses logical names, and the paths live in the uncommitted local config.
- **After the first deploy, check the page from a signed-out browser:** no secrets in page source, and no error tracebacks shown (Streamlit's `client.showErrorDetails = false`).

### 5.7 Repo and portfolio

- **Repo:** a new public GitHub repo, `pipeline-dashboard` under Zanderl1987.
  - app, both collectors, the job registry YAML, tests and CI (ruff + pytest);
  - this design moves into `docs/` once the repo exists.
- **README:** what it monitors and why, the architecture diagram, screenshots, the metric choices with the research behind them, and the free-tier trade-offs.
- **Later step:** a resume-site card, published by the usual copy-changed-files flow.

## 6. Calls made without asking (check these)

1. **Databricks data comes from the cloud collector every ~30 min, not live.** A Databricks token can't be safely put in a public app, and those jobs run daily or weekly anyway.
2. **HF table scans run in the cloud collector, not on page view.** About 45 s per scan is too slow for a page load.
3. **Repo name `pipeline-dashboard`, public.**
4. **Raw error text never shown.** Only cause categories plus fixed fix-text.
5. **Downtime = incident duration.** Time-to-notice isn't measurable.
6. **Collector frequencies:** every 5 min on the PC, about every 30 min in the cloud.
7. **Known accepted conditions can be acknowledged in YAML and show gray.** Each needs a reason and, ideally, a review date.
8. **pipeline-explorer (private repo) appears by name only.**
9. ~~freight-rail retired?~~ Answered: it's active (see 14).

## 6b. Settled after the builder check

10. **Model metrics are all in MLflow** (checked 2026-12-08, `runs/search`):
    - `shipping_chokepoint_flags`: `test_model_mae_all` vs `test_last_week_mae_all`, `real_drops_flagged`/`real_drops`, `false_flag_rate`;
    - `ctgov_trial_stopping`: `test_average_precision` vs `test_base_rate`;
    - `fdp_spy_vol_forecast`: one run per model, compared on `oos_rmse` against the `persistence` run;
    - `consumer_goods_passthrough` holds estimates, not forecasts. It **stays on the Models page** (Zander, 2026-12-08; he may remove it later). It gets an "Estimates" panel showing per-area fit (`r2`, `n`, `alpha`, `phi`) and the change since the previous run, with no baseline column.

    No notebook changes are needed. The notebooks rerun on their Databricks schedules, but scores stay the same unless the input data changes. CT.gov also always tests on the same fixed years. So the Models page is a **scorecard**: latest score vs baseline, change since the previous run, last run date and a small history sparkline. It is not a large time-series chart.
11. **Load past history at launch.** The fdp summary logs, the transcript pull log, GitHub Actions run history and Databricks run history all go back months. Loading them makes Reliability, duration-vs-normal and row-count ranges useful on day one, and the README screenshots real. Table scans start at launch (no history exists for those). Retention: keep everything; it's tiny next to 500 MB. Revisit if the database passes 250 MB.
12. **Acknowledged conditions are by count in v1.** Example: "NO DATA ≤ 37, reason X". The row turns red if the count goes up. Known limitation: one table failing while another recovers goes unnoticed. Naming specific tables waits until the collector reads per-table validate output.

13. **Job status rules (agreed with Zander 2026-12-08):**
    - **Gray (OK):** every part passed, or only acknowledged conditions failed.
    - **Amber (partial):** the job finished and published, but some sources failed.
    - **Red (failed):** the job crashed, didn't publish, or didn't run when scheduled.
    - **An incident opens** when a job goes red, or when the same source fails 3 runs in a row. It closes at the next clean run of that job or source.
    - **Downtime per month** counts only incidents. Amber time that never became an incident doesn't count.
14. **freight-rail-data-pipeline is active, not retired** (Zander, 2026-12-08). It is run by hand "when possible"; its repo is `~\freight-rail-data-pipeline` and it has no schedule anywhere.
    - **Treatment:** the same as consumer goods, a manual pipeline tracked through its HF dataset's last publish.
    - **Freshness:** judged against each table's own rhythm. Its sources are mostly monthly or quarterly, such as BTS TransBorder and FMC.
    - **Current state:** it should show red on the Data page until it's run again; the last publish was 2026-08-26.
    - **Next step:** giving it a schedule belongs to the cloud-jobs project.

15. **Refresh strategy (researched 2026-12-08). Databricks credits are not affected.**
    - **Databricks:** the cloud collector only calls Databricks' REST API (`jobs/runs/list`, MLflow `runs/search`). Those calls are handled by Databricks' control plane, not by compute. On 2026-11-29 the workspace's compute was fully blocked, and these same calls still worked. The rate limit is 30 requests per second per workspace.
      - Each poll is one `jobs/runs/list` call with no `job_id` and a `start_time_from` filter (paged at 25), not one call per job.
      - MLflow is queried only when a Databricks run has finished since the last poll.
    - **Hugging Face:** each poll reads the 6 datasets' latest commit IDs, which is 6 Hub API calls. The Parquet-footer scan runs only for datasets whose commit changed. The free limit is 1,000 API and 5,000 file requests per 5 minutes. A full scan reads about 323 footers and has caused 429 errors before, so scanning every 30 minutes regardless of change would waste the quota.
    - **Cadence:**
      - cloud collector every 30 minutes, at minutes 7 and 37. The top of the hour is GitHub's busiest time for scheduled runs, and runs can start late or be dropped;
      - PC collector every 5 minutes;
      - app auto-refresh every 5 minutes, reading only Supabase.
      - Daily and weekly jobs don't need faster detection. The cloud collector's own heartbeat on the Health page catches dropped runs.
    - **GitHub's 60-day rule:** scheduled workflows in a public repo are disabled after 60 days with no repo activity. The PC collector re-enables the workflow through the GitHub API once a week. The cloud-collector heartbeat makes a disabled workflow visible either way.
    - **Possible later upgrade, not in v1:** Databricks job notifications sent to a webhook (for example a Supabase Edge Function) would give instant status with no polling.
    - **Credit saving to offer after launch:** the daily Databricks `pipeline_monitor` job (about 6 min of serverless each day) is the only daily Databricks job. Once the dashboard's HF scan is live, its work is duplicated. Cutting it to weekly, or retiring its HF sections, is the biggest recurring Databricks saving. **Decided 2026-12-09: weekly, Sundays 16:00 UTC.**

## 7. Left to the builder

- exact Supabase schema, indexes and retention;
- how the app reads Supabase (PostgREST vs a Postgres pooler);
- Streamlit layout details and the auto-refresh mechanism;
- the cause-category regex set;
- how the Schwab token issue date is read;
- how GitHub Actions run history is paged;
- the chart choices on each page, within the design rules in 5.5.
