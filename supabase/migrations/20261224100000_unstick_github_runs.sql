-- Every 5 minutes: cancel Vinted workflow runs that GitHub never gave a
-- machine to (no step after 8 minutes). They block the shared queue; nothing
-- ran on Vinted. The 2-minute safety wake then restarts what was waiting.
create or replace function public.unstick_hq_github_runs()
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
    body := '{"action":"unstick"}'::jsonb,
    timeout_milliseconds := 60000
  );
  return 'requested';
end;
$$;
revoke all on function public.unstick_hq_github_runs() from public, anon, authenticated;

select cron.schedule('hq-github-unstick', '*/5 * * * *', $$select public.unstick_hq_github_runs()$$);
