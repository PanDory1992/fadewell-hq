-- "Gorący guzik" and "Odpalaj maszynę" (26.12.2026).
-- One switch for all HQ traffic on Miki's Vinted account. Pausing turns off the
-- scheduled account reads and every wake-up of the worker, cancels Vinted runs in
-- progress on GitHub and switches off the nightly order reconcile; the worker and
-- every script that opens the account session refuse to start while paused.
-- Resuming turns all of it back on. The public storefront read (no account) and
-- Gmail are not affected. Nothing queued is deleted: relists, drafts and chat
-- calls simply wait.

create table if not exists public.hq_vinted_safety (
  id boolean primary key default true check (id),
  paused boolean not null default false,
  reason text,
  changed_at timestamptz not null default now(),
  changed_by uuid,
  changed_via text not null default 'HQ'
);
alter table public.hq_vinted_safety enable row level security;
drop policy if exists "hq owner safety read" on public.hq_vinted_safety;
create policy "hq owner safety read" on public.hq_vinted_safety for select to authenticated using (public.is_hq_owner());

-- Today's state: traffic was paused by hand during Vinted's account review.
insert into public.hq_vinted_safety (id, paused, reason, changed_via)
values (true, true, 'Weryfikacja konta przez Vinted 26.12.2026 — wstrzymane na polecenie Mikiego.', 'CHAT')
on conflict (id) do nothing;

create or replace function public.hq_vinted_paused()
returns boolean language sql stable security definer set search_path = public
as $$ select coalesce((select paused from public.hq_vinted_safety where id), false) $$;

-- Every dispatch of a Vinted account workflow goes through here; paused -> nothing starts.
create or replace function public.dispatch_hq_scheduler(p_name text)
returns text
language plpgsql security definer set search_path = public
as $$
begin
  if public.hq_vinted_paused() and p_name not in ('storefront-sync.yml', 'gmail-sync-watchdog.yml') then
    return 'paused (gorący guzik) ' || p_name;
  end if;
  perform net.http_post(
    url := 'https://qgjkxtolyhbwpvncwtkn.supabase.co/functions/v1/hq-github-scheduler',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'vinted_collector_cron_secret' limit 1)
    ),
    body := jsonb_build_object('workflow', p_name),
    timeout_milliseconds := 20000
  );
  return 'dispatched ' || p_name;
end;
$$;

create or replace function public.apply_hq_vinted_safety(p_paused boolean, p_reason text, p_by uuid, p_via text)
returns jsonb
language plpgsql security definer set search_path = public, cron
as $$
declare jobs text[] := array['hq-vinted-primary-hourly', 'hq-vinted-primary-retry', 'hq-vinted-worker-safety-wake',
                             'hq-purchase-photos-pending', 'hq-relist-draft-follow-up', 'hq-listing-draft-follow-up'];
        n integer := 0; j record;
begin
  insert into public.hq_vinted_safety (id, paused, reason, changed_at, changed_by, changed_via)
  values (true, p_paused, nullif(btrim(coalesce(p_reason, '')), ''), now(), p_by, p_via)
  on conflict (id) do update
     set paused = excluded.paused, reason = excluded.reason, changed_at = now(),
         changed_by = excluded.changed_by, changed_via = excluded.changed_via;
  for j in select jobid from cron.job where jobname = any(jobs) loop
    perform cron.alter_job(j.jobid, active := not p_paused);
    n := n + 1;
  end loop;
  -- GitHub side: cancel Vinted runs (pause) and switch the nightly reconcile off/on.
  perform net.http_post(
    url := 'https://qgjkxtolyhbwpvncwtkn.supabase.co/functions/v1/hq-github-scheduler',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'vinted_collector_cron_secret' limit 1)
    ),
    body := jsonb_build_object('action', 'safety', 'paused', p_paused),
    timeout_milliseconds := 60000
  );
  return jsonb_build_object('paused', p_paused, 'cron_jobs', n, 'changed_at', now());
end;
$$;

-- The buttons in HQ (owner only).
create or replace function public.set_hq_vinted_pause(p_paused boolean, p_reason text default null)
returns jsonb
language plpgsql security definer set search_path = public
as $$
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  return public.apply_hq_vinted_safety(p_paused, p_reason, auth.uid(), 'HQ');
end;
$$;

-- The same from chat ("wstrzymaj Vinted" / "odpalaj maszynę"), with Miki's words.
create or replace function public.set_hq_vinted_pause_from_chat(p_paused boolean, p_reason text, p_confirmed_words text)
returns jsonb
language plpgsql security definer set search_path = public
as $$
begin
  if coalesce(btrim(p_confirmed_words), '') = '' then raise exception 'Wymaga słów Mikiego'; end if;
  return public.apply_hq_vinted_safety(p_paused, coalesce(p_reason, '') || ' [czat: ' || left(p_confirmed_words, 200) || ']', null, 'CHAT');
end;
$$;

revoke all on function public.apply_hq_vinted_safety(boolean, text, uuid, text), public.set_hq_vinted_pause_from_chat(boolean, text, text)
  from public, anon, authenticated;
grant execute on function public.apply_hq_vinted_safety(boolean, text, uuid, text), public.set_hq_vinted_pause_from_chat(boolean, text, text)
  to service_role;
revoke all on function public.set_hq_vinted_pause(boolean, text) from public, anon;
grant execute on function public.set_hq_vinted_pause(boolean, text) to authenticated, service_role;
grant execute on function public.hq_vinted_paused() to authenticated, service_role;
