-- Hot button self-check (27.12.2026). After "Odpalaj maszynę" (or the hot button)
-- HQ checks on its own that everything really started (or really stopped) and
-- shows the result on every HQ page. The check reads only HQ's own database and
-- GitHub's state; the one Vinted request is the account read that "Odpalaj
-- maszynę" starts at once, which is the proof that the session works.

alter table public.hq_vinted_safety
  add column if not exists check_state text check (check_state in ('CHECKING', 'OK', 'PROBLEM')),
  add column if not exists check_started_at timestamptz,
  add column if not exists check_finished_at timestamptz,
  add column if not exists check_result jsonb,
  add column if not exists github_result jsonb,
  add column if not exists github_reported_at timestamptz,
  add column if not exists github_requested_at timestamptz;

-- GitHub side, reported by hq-github-scheduler (service role only).
create or replace function public.report_hq_vinted_safety_github(p_result jsonb)
returns void language sql security definer set search_path = public
as $$ update public.hq_vinted_safety set github_result = p_result, github_reported_at = now() where id $$;

create or replace function public.request_hq_vinted_safety_github()
returns void language plpgsql security definer set search_path = public
as $$
begin
  update public.hq_vinted_safety set github_requested_at = now() where id;
  perform net.http_post(
    url := 'https://qgjkxtolyhbwpvncwtkn.supabase.co/functions/v1/hq-github-scheduler',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'vinted_collector_cron_secret' limit 1)
    ),
    body := jsonb_build_object('action', 'safety_report'),
    timeout_milliseconds := 30000
  );
end;
$$;

-- The checks, as a list HQ shows: state ok / wait / fail.
create or replace function public.hq_vinted_safety_checks()
returns jsonb
language plpgsql stable security definer set search_path = public, cron
as $$
declare s public.hq_vinted_safety; jobs text[] := array['hq-vinted-primary-hourly', 'hq-vinted-primary-retry',
          'hq-vinted-worker-safety-wake', 'hq-purchase-photos-pending', 'hq-relist-draft-follow-up', 'hq-listing-draft-follow-up'];
        n_active integer; n_jobs integer; recon text; running integer; r record; waiting integer; stuck integer;
        out jsonb := '[]'::jsonb;
begin
  select * into s from public.hq_vinted_safety where id;
  if s is null or s.check_started_at is null then return out; end if;
  select count(*) filter (where active), count(*) into n_active, n_jobs from cron.job where jobname = any(jobs);
  recon := s.github_result->>'reconcile_state';
  running := nullif(s.github_result->>'running', '')::integer;

  if not s.paused then
    out := out || jsonb_build_object('key', 'jobs', 'label', 'Automaty HQ',
      'state', case when n_active = n_jobs and n_jobs = 6 then 'ok' else 'fail' end,
      'detail', format('%s z 6 włączonych', n_active));
    out := out || jsonb_build_object('key', 'reconcile', 'label', 'Nocne uzgadnianie zamówień',
      'state', case when recon is null then 'wait' when recon = 'active' then 'ok' else 'fail' end,
      'detail', case when recon is null then 'czekam na GitHub' when recon = 'active' then 'włączone' else 'GitHub: ' || recon end);

    select status, started_at, item_count, error into r from public.hq_collector_runs
     where collector_key = 'vinted_live' and started_at >= s.check_started_at
     order by (status = 'SUCCESS') desc, started_at desc limit 1;
    out := out || jsonb_build_object('key', 'read', 'label', 'Odczyt konta Vinted',
      'state', case when r.status = 'SUCCESS' then 'ok' when r.status = 'FAILED' then 'fail' else 'wait' end,
      'detail', case when r.status = 'SUCCESS' then format('%s ogłoszeń, sesja ważna (%s)', r.item_count, to_char(r.started_at at time zone 'Europe/Warsaw', 'HH24:MI'))
                     when r.status = 'FAILED' then 'błąd: ' || left(coalesce(r.error, 'brak opisu'), 160)
                     when r.status = 'STARTED' then 'trwa'
                     else 'czekam na pierwszy odczyt' end);

    select count(*), count(*) filter (where now() - greatest(t, s.check_started_at) > interval '15 minutes') into waiting, stuck from (
      select requested_at t from public.hq_vinted_gateway_calls where state = 'QUEUED'
      union all select coalesce(confirmed_at, requested_at) from public.hq_vinted_relist_jobs where state in ('PREVIEW_QUEUED', 'QUEUED')
      union all select coalesce(queued_at, created_at) from public.hq_listing_drafts where state = 'QUEUED') q;
    out := out || jsonb_build_object('key', 'queue', 'label', 'Czekające zlecenia (relisty, szkice, czat)',
      'state', case when stuck > 0 then 'fail' when waiting > 0 then 'wait' else 'ok' end,
      'detail', case when stuck > 0 then format('%s stoi ponad 15 minut', stuck) when waiting > 0 then format('%s w kolejce, ruszają', waiting) else 'nic nie stoi' end);
  else
    out := out || jsonb_build_object('key', 'jobs', 'label', 'Automaty HQ',
      'state', case when n_active = 0 then 'ok' else 'fail' end,
      'detail', format('%s z 6 wyłączonych', n_jobs - n_active));
    out := out || jsonb_build_object('key', 'reconcile', 'label', 'Nocne uzgadnianie zamówień',
      'state', case when recon is null then 'wait' when recon like 'disabled%' then 'ok' else 'fail' end,
      'detail', case when recon is null then 'czekam na GitHub' when recon like 'disabled%' then 'wyłączone' else 'GitHub: ' || recon end);
    out := out || jsonb_build_object('key', 'runs', 'label', 'Przebiegi na koncie',
      'state', case when running is null then 'wait' when running = 0 then 'ok' else 'wait' end,
      'detail', case when running is null then 'czekam na GitHub' when running = 0 then 'żaden nie trwa' else format('%s jeszcze się kończy', running) end);
    select count(*) into waiting from public.hq_collector_runs
     where collector_key = 'vinted_live' and started_at > s.check_started_at + interval '30 seconds';
    out := out || jsonb_build_object('key', 'read', 'label', 'Odczyty konta po wstrzymaniu',
      'state', case when waiting = 0 then 'ok' else 'fail' end,
      'detail', case when waiting = 0 then 'żadnego' else format('%s mimo wstrzymania', waiting) end);
  end if;
  return out;
end;
$$;

-- Runs every minute while a check is open; decides OK / PROBLEM and asks GitHub
-- again when its answer is missing or a run is still finishing.
create or replace function public.finalize_hq_vinted_safety_check()
returns text
language plpgsql security definer set search_path = public
as $$
declare s public.hq_vinted_safety; checks jsonb; n_fail integer; n_wait integer; limit_after interval;
begin
  select * into s from public.hq_vinted_safety where id for update;
  if s is null or s.check_state is distinct from 'CHECKING' then return 'idle'; end if;
  checks := public.hq_vinted_safety_checks();
  select count(*) filter (where c->>'state' = 'fail'), count(*) filter (where c->>'state' = 'wait')
    into n_fail, n_wait from jsonb_array_elements(checks) c;
  limit_after := case when s.paused then interval '5 minutes' else interval '25 minutes' end;
  if n_wait > 0 and now() - s.check_started_at > limit_after then
    checks := (select jsonb_agg(case when c->>'state' = 'wait'
                 then c || jsonb_build_object('state', 'fail', 'detail', (c->>'detail') || ' — za długo') else c end)
               from jsonb_array_elements(checks) c);
    n_fail := n_fail + n_wait; n_wait := 0;
  end if;
  update public.hq_vinted_safety
     set check_result = checks,
         check_state = case when n_fail > 0 then 'PROBLEM' when n_wait = 0 then 'OK' else 'CHECKING' end,
         check_finished_at = case when n_fail > 0 or n_wait = 0 then now() end
   where id;
  if n_fail = 0 and n_wait > 0
     and exists (select 1 from jsonb_array_elements(checks) c where c->>'key' in ('reconcile', 'runs') and c->>'state' = 'wait')
     and coalesce(s.github_requested_at, s.check_started_at) < now() - interval '50 seconds' then
    perform public.request_hq_vinted_safety_github();
  end if;
  return case when n_fail > 0 then 'PROBLEM' when n_wait = 0 then 'OK' else 'CHECKING' end;
end;
$$;

-- The switch now opens a check and, on resume, starts one account read at once.
create or replace function public.apply_hq_vinted_safety(p_paused boolean, p_reason text, p_by uuid, p_via text)
returns jsonb
language plpgsql security definer set search_path = public, cron
as $$
declare jobs text[] := array['hq-vinted-primary-hourly', 'hq-vinted-primary-retry', 'hq-vinted-worker-safety-wake',
                             'hq-purchase-photos-pending', 'hq-relist-draft-follow-up', 'hq-listing-draft-follow-up'];
        n integer := 0; j record;
begin
  insert into public.hq_vinted_safety (id, paused, reason, changed_at, changed_by, changed_via,
                                       check_state, check_started_at, check_finished_at, check_result, github_result, github_reported_at, github_requested_at)
  values (true, p_paused, nullif(btrim(coalesce(p_reason, '')), ''), now(), p_by, p_via, 'CHECKING', now(), null, null, null, null, now())
  on conflict (id) do update
     set paused = excluded.paused, reason = excluded.reason, changed_at = now(),
         changed_by = excluded.changed_by, changed_via = excluded.changed_via,
         check_state = 'CHECKING', check_started_at = now(), check_finished_at = null, check_result = null,
         github_result = null, github_reported_at = null, github_requested_at = now();
  for j in select jobid from cron.job where jobname = any(jobs) loop
    perform cron.alter_job(j.jobid, active := not p_paused);
    n := n + 1;
  end loop;
  -- GitHub side: cancel Vinted runs (pause) and switch the nightly reconcile off/on;
  -- the scheduler reports the resulting state back for the check.
  perform net.http_post(
    url := 'https://qgjkxtolyhbwpvncwtkn.supabase.co/functions/v1/hq-github-scheduler',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'vinted_collector_cron_secret' limit 1)
    ),
    body := jsonb_build_object('action', 'safety', 'paused', p_paused),
    timeout_milliseconds := 60000
  );
  if not p_paused then perform public.dispatch_hq_scheduler('vinted-cloud-sync.yml'); end if;
  return jsonb_build_object('paused', p_paused, 'cron_jobs', n, 'changed_at', now(), 'check', 'CHECKING');
end;
$$;

revoke all on function public.report_hq_vinted_safety_github(jsonb), public.request_hq_vinted_safety_github(),
  public.hq_vinted_safety_checks(), public.finalize_hq_vinted_safety_check(),
  public.apply_hq_vinted_safety(boolean, text, uuid, text) from public, anon, authenticated;
grant execute on function public.report_hq_vinted_safety_github(jsonb), public.request_hq_vinted_safety_github(),
  public.hq_vinted_safety_checks(), public.finalize_hq_vinted_safety_check(),
  public.apply_hq_vinted_safety(boolean, text, uuid, text) to service_role;

-- Every minute; only database and GitHub, never Vinted, so it is not paused by the hot button.
select cron.schedule('hq-vinted-safety-check', '* * * * *', 'select public.finalize_hq_vinted_safety_check()');
