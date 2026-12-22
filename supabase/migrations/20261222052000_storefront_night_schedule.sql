-- Less Vinted traffic (owner decision 22.12.2026): the public Storefront
-- refresh runs hourly (at :37, half an hour after the account read) instead of
-- every 15 minutes, and at night (01:00-09:00 Warsaw) only in the same three
-- slots as the account read (01, 04, 07).
create or replace function public.dispatch_hq_storefront()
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
    body := '{"workflow":"storefront-sync.yml"}'::jsonb,
    timeout_milliseconds := 20000
  );
  return 'dispatched';
end;
$$;
revoke all on function public.dispatch_hq_storefront() from public, anon, authenticated;

select cron.unschedule('hq-storefront-workflow-every-15-minutes');
select cron.schedule('hq-storefront-workflow-hourly', '37 * * * *', $$select public.dispatch_hq_storefront()$$);
