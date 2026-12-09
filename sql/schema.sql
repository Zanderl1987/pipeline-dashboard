-- Pipeline dashboard schema (Supabase Postgres). Run once in the Supabase SQL editor.
-- Collectors write with the service key (RLS bypassed); the public app reads with the anon key,
-- which may only SELECT. No table holds free text: causes are categories, never messages.

create table if not exists job_runs (
  job_id text not null,
  started_at timestamptz not null,
  finished_at timestamptz,
  status text not null check (status in ('ok', 'partial', 'failed', 'missed')),
  n_pass int,
  n_fail int,
  n_skip int,
  n_warn int,
  n_no_data int,
  cause text check (cause in ('SCHWAB_AUTH', 'QUOTA', 'NETWORK', 'TIMEOUT', 'PC_OFF', 'OTHER')),
  source text not null,
  primary key (job_id, started_at, source)
);

create table if not exists heartbeats (
  collector text not null,
  last_seen timestamptz not null,
  primary key (collector)
);

create table if not exists collector_gaps (
  collector text not null,
  started timestamptz not null,
  ended timestamptz not null,
  primary key (collector, started)
);

create table if not exists credentials (
  name text not null,
  issued timestamptz not null,
  expires timestamptz not null,
  primary key (name)
);

create table if not exists quotas (
  name text not null,
  day date not null,
  used int not null,
  budget int not null,
  primary key (name, day)
);

create table if not exists table_snapshots (
  dataset text not null,
  table_path text not null,
  scanned_at timestamptz not null,
  rows bigint,
  data_through timestamptz,
  last_changed timestamptz,
  schema_hash text,
  size_mb double precision,
  status text,
  changes int,
  median_gap_days double precision,
  rows_lo bigint,
  rows_hi bigint,
  rows_n int,
  schema_changed boolean,
  primary key (dataset, table_path, scanned_at)
);

-- One row per content change of a table: its change rhythm, without re-reading every scan.
create table if not exists table_changes (
  dataset text not null,
  table_path text not null,
  changed_at timestamptz not null,
  primary key (dataset, table_path, changed_at)
);

create table if not exists scan_state (
  dataset text not null,
  last_commit text not null,
  scanned_at timestamptz not null,
  primary key (dataset)
);

create table if not exists model_metrics (
  model text not null,
  run_id text not null,
  run_at timestamptz not null,
  metric text not null,
  value double precision,
  baseline double precision,
  primary key (model, run_id, metric)
);

create table if not exists resources (
  name text not null,
  measured_at timestamptz not null,
  value double precision not null,
  unit text not null,
  primary key (name, measured_at)
);

alter table job_runs enable row level security;
alter table heartbeats enable row level security;
alter table collector_gaps enable row level security;
alter table credentials enable row level security;
alter table quotas enable row level security;
alter table table_snapshots enable row level security;
alter table table_changes enable row level security;
alter table scan_state enable row level security;
alter table model_metrics enable row level security;
alter table resources enable row level security;

create policy read_job_runs on job_runs for select to anon using (true);
create policy read_heartbeats on heartbeats for select to anon using (true);
create policy read_collector_gaps on collector_gaps for select to anon using (true);
create policy read_credentials on credentials for select to anon using (true);
create policy read_quotas on quotas for select to anon using (true);
create policy read_table_snapshots on table_snapshots for select to anon using (true);
create policy read_table_changes on table_changes for select to anon using (true);
create policy read_scan_state on scan_state for select to anon using (true);
create policy read_model_metrics on model_metrics for select to anon using (true);
create policy read_resources on resources for select to anon using (true);

create index if not exists job_runs_started on job_runs (started_at);
create index if not exists table_snapshots_scanned on table_snapshots (scanned_at);

-- Newer Supabase projects do not grant the API roles access to tables made in the SQL editor.
-- Collectors (secret key = service_role) read and upsert; the public app (publishable key = anon) only reads.
grant usage on schema public to anon, service_role;
grant select, insert, update on all tables in schema public to service_role;
grant select on all tables in schema public to anon;
