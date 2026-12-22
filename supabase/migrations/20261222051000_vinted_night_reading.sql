-- Night reading (owner decision 22.12.2026): the Vinted account and orders are
-- read every hour, except between 01:00 and 09:00 Warsaw time, when they are
-- read every 3 hours (01:07, 04:07, 07:07). The cron job still fires hourly at
-- minute 7; the night slots are skipped here, by Warsaw local time, so the
-- schedule follows summer and winter time.

create or replace function public.hq_vinted_primary_due(p_at timestamptz default now())
returns boolean
language sql immutable
as $$
  select extract(hour from p_at at time zone 'Europe/Warsaw')::int not in (2, 3, 5, 6, 8)
$$;

create or replace function public.dispatch_hq_vinted_primary()
returns text
language plpgsql security definer set search_path = public
as $$
begin
  if not public.hq_vinted_primary_due(now()) then
    return 'skipped: night slot';
  end if;
  perform net.http_post(
    url := 'https://qgjkxtolyhbwpvncwtkn.supabase.co/functions/v1/hq-github-scheduler',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'vinted_collector_cron_secret' limit 1)
    ),
    body := '{"workflow":"vinted-cloud-sync.yml"}'::jsonb,
    timeout_milliseconds := 20000
  );
  return 'dispatched';
end;
$$;
revoke all on function public.dispatch_hq_vinted_primary() from public, anon, authenticated;

select cron.schedule('hq-vinted-primary-hourly', '7 * * * *', $$select public.dispatch_hq_vinted_primary()$$);

-- The Vinted path counts as healthy for 4 hours after a successful orders
-- read (the longest planned gap is now 3 hours at night), so Gmail does not
-- take over during the night.
create or replace function public.hq_vinted_primary_healthy()
returns boolean
language sql stable security definer set search_path = public
as $$
  select coalesce((select orders_ok_at > now() - interval '4 hours' from public.hq_vinted_primary_health where singleton), false)
$$;
