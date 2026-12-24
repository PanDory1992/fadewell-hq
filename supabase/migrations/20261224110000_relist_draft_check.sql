-- Relist drafts: HQ notices a published draft right away when the owner asks.
-- The owner clicks "Opublikowałem — sprawdź teraz" on the relist page; the worker
-- reads each draft waiting for publication once (read-only) and links the DEN
-- when the listing is live. Without the click, the hourly account read still
-- does the same (finalize_hq_draft_relists). 24.12.2026.

alter table public.hq_vinted_relist_jobs add column if not exists check_requested_at timestamptz;

create or replace function public.request_hq_draft_check()
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare n integer;
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  update public.hq_vinted_relist_jobs set check_requested_at = now()
   where state = 'DRAFT_READY' and draft_vinted_item_id is not null;
  get diagnostics n = row_count;
  return jsonb_build_object('drafts', n);
end;
$$;

create or replace function public.claim_hq_draft_check(p_run_id text)
returns public.hq_vinted_relist_jobs
language plpgsql security definer set search_path = public
as $$
declare j public.hq_vinted_relist_jobs;
begin
  update public.hq_vinted_relist_jobs set check_requested_at = null
   where check_requested_at < now() - interval '30 minutes' or (check_requested_at is not null and state <> 'DRAFT_READY');
  select * into j from public.hq_vinted_relist_jobs
   where state = 'DRAFT_READY' and check_requested_at is not null
   order by check_requested_at limit 1 for update skip locked;
  if j.id is null then return null; end if;
  update public.hq_vinted_relist_jobs set check_requested_at = null, run_id = p_run_id
   where id = j.id returning * into j;
  return j;
end;
$$;

create or replace function public.wake_hq_vinted_worker_if_pending()
returns text
language plpgsql security definer set search_path = public
as $$
begin
  if exists (select 1 from public.hq_vinted_gateway_calls where state = 'QUEUED' and requested_at < now() - interval '1 minute')
     or exists (select 1 from public.hq_vinted_relist_jobs
                 where (state = 'QUEUED' and confirmed_at < now() - interval '1 minute')
                    or (state = 'PREVIEW_QUEUED' and requested_at < now() - interval '1 minute')
                    or (state = 'DRAFT_READY' and check_requested_at < now() - interval '1 minute'
                        and check_requested_at > now() - interval '30 minutes')) then
    return public.wake_hq_vinted_worker();
  end if;
  return 'idle';
end;
$$;

revoke all on function public.request_hq_draft_check() from public, anon;
grant execute on function public.request_hq_draft_check() to authenticated, service_role;
revoke all on function public.claim_hq_draft_check(text) from public, anon, authenticated;
grant execute on function public.claim_hq_draft_check(text) to service_role;
