-- P1-5 (audit 21.12.2026): operational logs grew without limit
-- (hq_browser_sync_changes ~940k rows / 113 MB, cron.job_run_details ~42k,
-- hq_email_sync_runs ~44k). Retention:
--  * browser change feed: 7 days. Browser caches expire after 2 hours
--    (web/hq.js cacheMaxAgeMs), so no client can hold an older cursor.
--  * pg_cron run details: 14 days (diagnostics only).
--  * Gmail sync runs: 30 days (freshness uses the newest run only).
-- Business tables (ledger, events, snapshots, external events) are untouched.
create or replace function public.prune_hq_operational_logs()
returns jsonb
language plpgsql
security definer
set search_path = public, cron
as $$
declare
  v_changes bigint; v_cron bigint; v_mail bigint;
begin
  delete from public.hq_browser_sync_changes where changed_at < now() - interval '7 days';
  get diagnostics v_changes = row_count;
  delete from cron.job_run_details where end_time < now() - interval '14 days';
  get diagnostics v_cron = row_count;
  delete from public.hq_email_sync_runs where started_at < now() - interval '30 days';
  get diagnostics v_mail = row_count;
  return jsonb_build_object('browser_sync_changes', v_changes, 'cron_run_details', v_cron, 'email_sync_runs', v_mail);
end $$;
revoke all on function public.prune_hq_operational_logs() from public, anon, authenticated;
grant execute on function public.prune_hq_operational_logs() to service_role;

select cron.unschedule(jobid) from cron.job where jobname = 'hq-operational-log-retention-daily';
select cron.schedule('hq-operational-log-retention-daily', '29 3 * * *', 'select public.prune_hq_operational_logs()');
