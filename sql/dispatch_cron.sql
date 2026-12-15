-- Start the cloud collector from Supabase every 30 minutes.
--
-- Why: GitHub's own scheduler delays and drops scheduled runs under load. On 2026-12-09/10 the
-- "7,37 * * * *" schedule fired about twice a day instead of 48 times, so the cloud heartbeat went stale
-- and its jobs showed Unknown. A workflow_dispatch call starts a run right away.
-- The GitHub schedule stays in collect.yml as a backstop; collector writes are upserts, so an extra
-- run is harmless, and the workflow's concurrency group stops two runs overlapping.
--
-- Setup (once, in the Supabase SQL editor):
--   1. Create a GitHub fine-grained token: only the pipeline-dashboard repo, permission
--      "Actions: Read and write", nothing else.
--   2. Store it in Vault (replace the placeholder, run this line alone, and do not save it anywhere):
--        select vault.create_secret('<token>', 'github_dispatch_token');
--   3. Check it went in whole (a fine-grained token is 93 characters and starts github_pat_):
--        select name, length(decrypted_secret), substr(decrypted_secret, 1, 11) from vault.decrypted_secrets;
--      On 2026-12-10 the value was saved as just "github_pat_" with the rest of the token in the
--      name column, and every call got 401 "Requires authentication" for four days.
--   4. Run the rest of this file.
-- To rotate the token: select vault.update_secret(id, '<new token>') using the id from vault.secrets.
-- To stop: select cron.unschedule('dispatch-cloud-collector');

create extension if not exists pg_cron;
create extension if not exists pg_net;

select cron.schedule(
  'dispatch-cloud-collector',
  '7,37 * * * *',
  $$
  select net.http_post(
    url := 'https://api.github.com/repos/Zanderl1987/pipeline-dashboard/actions/workflows/collect.yml/dispatches',
    body := '{"ref": "main"}'::jsonb,
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets
                                     where name = 'github_dispatch_token'),
      'Accept', 'application/vnd.github+json',
      'X-GitHub-Api-Version', '2022-11-28',
      'User-Agent', 'pipeline-dashboard-cron'),
    timeout_milliseconds := 10000);
  $$
);

-- The two daily collects GitHub also starts hours late. Their workflows have a gate job that lets
-- only the first run of a UTC day collect, so the late GitHub schedule firing afterwards is
-- harmless. The token must also cover these two repos (Actions: Read and write).
select cron.schedule(
  'dispatch-shipping-collect',
  '5 6 * * *',
  $$
  select net.http_post(
    url := 'https://api.github.com/repos/Zanderl1987/ShippingDataPipeline/actions/workflows/collect.yml/dispatches',
    body := '{"ref": "main"}'::jsonb,
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets
                                     where name = 'github_dispatch_token'),
      'Accept', 'application/vnd.github+json',
      'X-GitHub-Api-Version', '2022-11-28',
      'User-Agent', 'pipeline-dashboard-cron'),
    timeout_milliseconds := 10000);
  $$
);

select cron.schedule(
  'dispatch-fdp-cloud-collect',
  '5 11 * * *',
  $$
  select net.http_post(
    url := 'https://api.github.com/repos/Zanderl1987/financial-data-pipeline/actions/workflows/cloud-collect.yml/dispatches',
    body := '{"ref": "master", "inputs": {"prefix": "raw"}}'::jsonb,
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets
                                     where name = 'github_dispatch_token'),
      'Accept', 'application/vnd.github+json',
      'X-GitHub-Api-Version', '2022-11-28',
      'User-Agent', 'pipeline-dashboard-cron'),
    timeout_milliseconds := 10000);
  $$
);

-- The fdp universe price catch-up (moved off the PC 2026-12-14). Weekdays, 22:35 UTC.
select cron.schedule(
  'dispatch-fdp-universe-prices',
  '35 22 * * 1-5',
  $$
  select net.http_post(
    url := 'https://api.github.com/repos/Zanderl1987/financial-data-pipeline/actions/workflows/universe-prices.yml/dispatches',
    body := '{"ref": "master", "inputs": {"prefix": "raw"}}'::jsonb,
    headers := jsonb_build_object(
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets
                                     where name = 'github_dispatch_token'),
      'Accept', 'application/vnd.github+json',
      'X-GitHub-Api-Version', '2022-11-28',
      'User-Agent', 'pipeline-dashboard-cron'),
    timeout_milliseconds := 10000);
  $$
);

-- Check (GitHub answers 204 on success):
--   select status_code, content, created from net._http_response order by created desc limit 5;
--   (401 = the stored token is wrong or missing; see setup step 3.)
--   select status, return_message, start_time from cron.job_run_details order by start_time desc limit 5;
