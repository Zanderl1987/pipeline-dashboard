# Pipeline dashboard

**Live app:** https://pipeline-dashboard-kds8qzzie4mnvtqkrsbvuv.streamlit.app

A public, read-only health page for 19 jobs (17 scheduled, 2 run by hand) across seven personal data pipelines
and two monitoring tools. The pipelines cover financial market data, earnings-call transcripts, shipping traffic,
consumer prices, clinical trials, short-term housing and freight rail. The jobs run
on three platforms: Windows Task Scheduler on a home PC, Databricks jobs and GitHub Actions. Their output is
published to Hugging Face.

The question it answers first: **is anything broken right now, and what do I do about it?**

![Health page](docs/screenshots/health.jpg)

## Pages

| Page | Answers |
|---|---|
| **Health** | Open problems grouped by cause, each with its fix. Logins about to expire and API quotas used up. One row per job: status, last run, duration against its usual length, next run. |
| **Data** | For every published table: is it still changing on its usual rhythm? Row counts against their normal range, and column changes. |
| **Models** | Does each model still beat the simple rule it has to beat (last week's value, the base rate, last month's level)? |
| **Reliability** | Share of runs that finished OK, per job per week. Every incident with how long it stayed open, and downtime per month. |
| **Limits** | Login expiry, API quotas, disk space, and storage size over time. |

| | |
|---|---|
| ![Data](docs/screenshots/data.jpg) | ![Models](docs/screenshots/models.jpg) |
| ![Reliability](docs/screenshots/reliability.jpg) | ![Limits](docs/screenshots/limits.jpg) |

## Architecture

```mermaid
flowchart LR
    subgraph PC["Home PC (every 5 min, Task Scheduler)"]
        L[job logs + reports] --> PCC[PC collector]
        T[Task Scheduler results] --> PCC
    end
    subgraph GH["GitHub Actions (every 30 min)"]
        CC[Cloud collector]
    end
    DBX[Databricks REST API<br/>job runs + MLflow] --> CC
    GHA[GitHub Actions API] --> CC
    HF[Hugging Face datasets] --> CC
    PCC -->|service key, write| SB[(Supabase Postgres)]
    CC -->|service key, write| SB
    SB -->|anon key, read only| APP[Streamlit app<br/>refreshes every 5 min]
    GHA -.->|latest runs, live| APP
```

- **Two collectors.** Only the PC can read the Windows logs, and the PC is not always on. Everything in the cloud
  is collected from GitHub Actions instead, so a sleeping PC only turns its own jobs **Unknown**, never the rest.
- **Read-only public app.** The app holds only Supabase's anonymous key, which row-level security limits to
  `SELECT`. Write keys live only in the collectors.
- **Nothing sensitive is stored.** Each failure is reduced to one of six causes (Schwab login, quota, network,
  timeout, PC off, other). Raw error text, local paths and account names never leave the machine that produced them.

## Metric choices

The metrics come from a short review of current practice. The full design is in [docs/design.md](docs/design.md).

- **Freshness first.** The SRE workbook treats data freshness as the main service-level indicator for batch
  pipelines. Each table is judged against **its own** past rhythm: late after 2× its usual gap, stale after 4×.
  One fixed threshold would be wrong for tables that change daily, weekly and monthly.
- **The five pillars of data observability** (freshness, volume, schema, distribution, lineage) map to:
  - table freshness;
  - row counts against a learned normal range;
  - a column-change flag;
  - model scores against baselines;
  - per-pipeline grouping.
- **Data downtime** (Monte Carlo) is counted as hours with an open problem per month.
- **Models are always shown next to a baseline.** A score alone says nothing. The AWS, IBM and Datadog guidance
  all compare against a reference.
- **Dashboard design** follows Stephen Few's rules:
  - the status goes top-left;
  - every number has context next to it;
  - color appears only where something needs attention (gray means fine);
  - the palette is safe for colorblind readers, with no red/green pair, and arrows and words carry meaning too;
  - a problem that affects several jobs is shown once, with its fix, not once per job.

Sources:
[TechTarget, 5 pillars of data observability](https://www.techtarget.com/data-technologies/tip/The-5-pillars-of-data-observability) ·
[Google SRE Workbook, Data processing pipelines](https://sre.google/workbook/data-processing/) ·
[Google Cloud, SLIs for data processing](https://docs.cloud.google.com/stackdriver/docs/solutions/slo-monitoring/sli-metrics/data-proc-metrics) ·
[Datadog, Data pipeline monitoring 101](https://www.datadoghq.com/blog/data-pipeline-monitoring/) ·
[Atlan, Data pipeline monitoring](https://atlan.com/data-pipeline-monitoring/) ·
[Monte Carlo, The rise of data downtime](https://montecarlodata.com/the-rise-of-data-downtime) ·
[dbt, freshness](https://docs.getdbt.com/reference/resource-properties/freshness) ·
[Dagster, freshness checks](https://docs.dagster.io/guides/test/data-freshness-testing) ·
[ArcGIS, Author effective dashboards](https://enterprise.arcgis.com/en/portal/10.6/use/author-effective-dashboards.htm) ·
[AWS ML Lens, model monitoring](https://docs.aws.amazon.com/wellarchitected/latest/machine-learning-lens/mlperf06-bp03.html) ·
[IBM, Monitoring machine learning](https://www.ibm.com/think/insights/monitoring-machine-learning) ·
[Datadog, ML model monitoring](https://datadoghq.com/blog/ml-model-monitoring-in-production-best-practices/)

## Free-tier trade-offs

Everything runs on free tiers.

- **Refresh cadence.**
  - The PC collector runs every 5 minutes.
  - The cloud collector runs every 30 minutes, at :07 and :37, off GitHub's busy top of the hour.
  - The app re-reads the store every 5 minutes. GitHub runs are fetched live, because they're the one source that
    changes several times a day.
  - The fastest-moving jobs only run daily, so faster polling would show nothing new.
- **No Databricks compute.** Run status and MLflow scores come from Databricks' REST API, which doesn't start a
  cluster and costs no credits. MLflow is only polled after a Databricks run has finished.
- **Hugging Face rate limits.** Each dataset's latest commit is checked first. Its tables' Parquet footers are read
  only when it changed.
- **GitHub's 60-day rule.** GitHub turns off scheduled workflows in repos with no activity for 60 days. The PC
  collector re-enables the cloud collector's workflow once a week through the API.

## Running it

```bash
uv sync
uv run pytest -q
uv run streamlit run streamlit_app.py   # needs .streamlit/secrets.toml with SUPABASE_URL and SUPABASE_ANON_KEY
```

Setup for the collectors (Supabase schema, secrets, scheduled task) is in [docs/design.md](docs/design.md).
