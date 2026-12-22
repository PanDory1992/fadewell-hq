-- One scheduler for the Vinted work (owner decision 22.12.2026).
-- pg_cron is the only clock:
--   :07 dispatch_hq_vinted_primary        hourly account read + orders (night: 01, 04, 07 Warsaw)
--   :32 retry_hq_vinted_primary_if_missed re-runs only what the :07 read missed (same slots)
--   :37 dispatch_hq_storefront            Storefront (same slots)
--   :47 wake_hq_purchase_photos_if_pending purchase photos only when a job waits (same slots)
-- The external Google Apps Script watchdog and its Edge endpoint are retired
-- (the endpoint answers "retired" and dispatches nothing); its claim function
-- is dropped. Gmail stays a standby source with its own watchdog.

create or replace function public.dispatch_hq_scheduler(p_name text)
returns text
language plpgsql security definer set search_path = public
as $$
begin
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
revoke all on function public.dispatch_hq_scheduler(text) from public, anon, authenticated;

create or replace function public.retry_hq_vinted_primary_if_missed()
returns text
language plpgsql security definer set search_path = public
as $$
declare
  snap timestamptz;
  orders timestamptz;
begin
  if not public.hq_vinted_primary_due(now()) then
    return 'skipped: night slot';
  end if;
  select last_complete_captured_at into snap from public.hq_collector_control where collector_key = 'vinted_live';
  select orders_ok_at into orders from public.hq_vinted_primary_health where singleton;
  if coalesce(snap, 'epoch') > now() - interval '40 minutes' and coalesce(orders, 'epoch') > now() - interval '40 minutes' then
    return 'fresh';
  end if;
  return public.dispatch_hq_scheduler('vinted-cloud-sync-retry');
end;
$$;
revoke all on function public.retry_hq_vinted_primary_if_missed() from public, anon, authenticated;

create or replace function public.wake_hq_purchase_photos_if_pending()
returns text
language plpgsql security definer set search_path = public
as $$
begin
  if not public.hq_vinted_primary_due(now()) then
    return 'skipped: night slot';
  end if;
  if not exists (select 1 from public.hq_purchase_photo_ingest_jobs
                  where state = 'PENDING' and created_at < now() - interval '30 minutes'
                    and (last_attempt_at is null or last_attempt_at < now() - interval '50 minutes')) then
    return 'idle';
  end if;
  return public.dispatch_hq_scheduler('purchase-photo-capture.yml');
end;
$$;
revoke all on function public.wake_hq_purchase_photos_if_pending() from public, anon, authenticated;

select cron.schedule('hq-vinted-primary-retry', '32 * * * *', $$select public.retry_hq_vinted_primary_if_missed()$$);
select cron.schedule('hq-purchase-photos-pending', '47 * * * *', $$select public.wake_hq_purchase_photos_if_pending()$$);

drop function if exists public.claim_hq_vinted_watchdog_dispatch(integer, integer);

-- The existing dispatchers use the same single helper.
create or replace function public.dispatch_hq_vinted_primary()
returns text language plpgsql security definer set search_path = public as $$
begin
  if not public.hq_vinted_primary_due(now()) then return 'skipped: night slot'; end if;
  return public.dispatch_hq_scheduler('vinted-cloud-sync.yml');
end;
$$;
create or replace function public.dispatch_hq_storefront()
returns text language plpgsql security definer set search_path = public as $$
begin
  if not public.hq_vinted_primary_due(now()) then return 'skipped: night slot'; end if;
  return public.dispatch_hq_scheduler('storefront-sync.yml');
end;
$$;
create or replace function public.wake_hq_vinted_worker()
returns text language plpgsql security definer set search_path = public as $$
begin
  return public.dispatch_hq_scheduler('vinted-gateway-tool.yml');
end;
$$;
