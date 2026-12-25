-- Relist from chat (DRAFT mode only). 25.12.2026.
-- Miki names DENs in chat ("zrelistuj do szkicu DEN-223, DEN-337"); Claude calls
-- request_hq_relist_from_chat with his exact words. Each DEN gets the same read-only
-- preview as on the relist page; when a preview is ready (no blockers) and no other
-- relist is running, the worker confirms the next one itself — DRAFT mode, current
-- photos — so the relists run one at a time. Publishing stays with Miki.

alter table public.hq_vinted_relist_jobs
  add column if not exists chat_mode text check (chat_mode in ('DRAFT')),
  add column if not exists chat_confirmed_words text;

-- The eligibility check without the caller check, for server-side use only.
create or replace function public.hq_relist_limits_internal(p_item_id text)
returns jsonb
language plpgsql stable security definer set search_path = public
as $$
declare
  it record; st record; last_relist timestamptz; today_count integer; busy boolean;
  open_order boolean := false; reason text;
begin
  select item_id, ledger_status, vinted_item_id into it from public.hq_ledger_items where item_id = p_item_id;
  select state, last_seen_at into st from public.hq_vinted_listing_states where vinted_item_id = it.vinted_item_id;
  select greatest(
      (select max(coalesce(deleted_at, started_at)) from public.hq_vinted_relist_jobs
        where item_id = p_item_id and (deleted_at is not null or state in ('DONE', 'NEEDS_CHECK'))),
      (select max(resolved_at) from public.hq_vinted_relist_candidates where item_id = p_item_id and state = 'CONFIRMED'))
    into last_relist;
  select count(*) into today_count from public.hq_vinted_relist_jobs
   where confirmed_at is not null
     and (confirmed_at at time zone 'Europe/Warsaw')::date = (now() at time zone 'Europe/Warsaw')::date;
  select exists (select 1 from public.hq_vinted_relist_jobs where state in ('QUEUED', 'RUNNING')) into busy;
  if it.vinted_item_id is not null then
    select exists (select 1 from public.hq_vinted_order_observations o
                    where o.kind = 'sold' and it.vinted_item_id = any(o.item_ids)
                      and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded'))
      into open_order;
  end if;
  reason := case
    when it.item_id is null then 'Nie ma takiego DEN.'
    when it.ledger_status <> 'LISTED-BACKLOG' or it.vinted_item_id is null then 'Relist jest możliwy tylko dla wystawionego DEN z ogłoszeniem.'
    when open_order then 'To ogłoszenie ma zamówienie na Vinted — relist niedozwolony.'
    when st.state is null then 'HQ jeszcze nie widziało tego ogłoszenia w odczycie konta.'
    when st.state <> 'ACTIVE' then format('Ogłoszenie nie jest aktywne na koncie (stan: %s).', st.state)
    when st.last_seen_at < now() - interval '4 hours' then 'Odczyt konta jest starszy niż 4 godziny — poczekaj na kolektor.'
    else null end;
  return jsonb_build_object(
    'item_id', p_item_id, 'vinted_item_id', it.vinted_item_id, 'listing_state', st.state,
    'last_relist_at', last_relist, 'today_count', today_count, 'busy', busy,
    'eligible', reason is null, 'reason', reason);
end;
$$;

create or replace function public.hq_relist_limits(p_item_id text)
returns jsonb
language plpgsql stable security definer set search_path = public
as $$
begin
  if not public.is_hq_owner() and coalesce(auth.role(), '') <> 'service_role' then
    raise exception 'HQ owner access is required';
  end if;
  return public.hq_relist_limits_internal(p_item_id);
end;
$$;

create or replace function public.request_hq_relist_from_chat(p_item_ids text[], p_confirmed_words text)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare item text; lim jsonb; out jsonb := '[]'::jsonb; job uuid; queued integer := 0;
begin
  if coalesce(btrim(p_confirmed_words), '') = '' then raise exception 'Relist z czatu wymaga słów Mikiego'; end if;
  if coalesce(array_length(p_item_ids, 1), 0) not between 1 and 10 then raise exception 'Od 1 do 10 DEN naraz'; end if;
  foreach item in array p_item_ids loop
    if exists (select 1 from public.hq_vinted_relist_jobs where item_id = item
                and state in ('PREVIEW_QUEUED', 'PREVIEW_READY', 'QUEUED', 'RUNNING', 'DRAFT_READY')) then
      out := out || jsonb_build_object('item_id', item, 'queued', false, 'reason', 'Ten DEN ma już otwarte zlecenie relistu.');
      continue;
    end if;
    lim := public.hq_relist_limits_internal(item);
    if not (lim->>'eligible')::boolean then
      out := out || jsonb_build_object('item_id', item, 'queued', false, 'reason', lim->>'reason');
      continue;
    end if;
    insert into public.hq_vinted_relist_jobs(item_id, old_vinted_item_id, chat_mode, chat_confirmed_words)
    values (item, lim->>'vinted_item_id', 'DRAFT', p_confirmed_words) returning id into job;
    out := out || jsonb_build_object('item_id', item, 'queued', true, 'job_id', job, 'vinted_item_id', lim->>'vinted_item_id');
    queued := queued + 1;
  end loop;
  if queued > 0 then perform public.wake_hq_vinted_worker(); end if;
  return jsonb_build_object('queued', queued, 'items', out);
end;
$$;

create or replace function public.claim_hq_relist_job(p_run_id text)
returns public.hq_vinted_relist_jobs
language plpgsql security definer set search_path = public
as $$
declare j public.hq_vinted_relist_jobs; c public.hq_vinted_relist_jobs; lim jsonb;
begin
  update public.hq_vinted_relist_jobs
     set state = 'NEEDS_CHECK', finished_at = now(),
         error = 'Przebieg relistu przerwał się w trakcie (ponad 30 minut). Sprawdź ogłoszenie na Vinted przed ponowieniem.'
   where state = 'RUNNING' and started_at < now() - interval '30 minutes';
  update public.hq_vinted_relist_jobs
     set state = 'PREVIEW_FAILED', finished_at = now(), error = 'Podgląd nie powstał w ciągu godziny.'
   where state = 'PREVIEW_QUEUED' and requested_at < now() - interval '60 minutes';
  -- Relists ordered from chat: confirm the next ready preview when nothing else runs.
  if not exists (select 1 from public.hq_vinted_relist_jobs where state in ('QUEUED', 'RUNNING')) then
    for c in select * from public.hq_vinted_relist_jobs
              where state = 'PREVIEW_READY' and chat_mode = 'DRAFT' order by requested_at for update skip locked loop
      if c.preview_at < now() - interval '60 minutes' then
        update public.hq_vinted_relist_jobs set state = 'PREVIEW_QUEUED', requested_at = now(), preview_at = null
         where id = c.id;
        continue;
      end if;
      lim := public.hq_relist_limits_internal(c.item_id);
      if (lim->>'eligible')::boolean and (lim->>'vinted_item_id') = c.old_vinted_item_id then
        update public.hq_vinted_relist_jobs
           set state = 'QUEUED', mode = 'DRAFT', photo_source = 'CURRENT', photo_paths = '[]'::jsonb,
               confirmed_at = now(), error = null
         where id = c.id;
        exit;
      end if;
      update public.hq_vinted_relist_jobs
         set state = 'PREVIEW_FAILED', finished_at = now(),
             error = coalesce(lim->>'reason', 'DEN wskazuje już inne ogłoszenie.') || ' Relist z czatu nie wykonany.'
       where id = c.id;
    end loop;
  end if;
  if exists (select 1 from public.hq_vinted_relist_jobs where state = 'RUNNING') then
    select * into j from public.hq_vinted_relist_jobs where state = 'PREVIEW_QUEUED'
     order by requested_at limit 1 for update skip locked;
  else
    select * into j from public.hq_vinted_relist_jobs where state in ('QUEUED', 'PREVIEW_QUEUED')
     order by (state = 'QUEUED') desc, coalesce(confirmed_at, requested_at) limit 1 for update skip locked;
  end if;
  if j.id is null then return null; end if;
  if j.state = 'QUEUED' then
    update public.hq_vinted_relist_jobs
       set state = 'RUNNING', started_at = now(), run_id = p_run_id, attempts = attempts + 1
     where id = j.id returning * into j;
  else
    update public.hq_vinted_relist_jobs set run_id = p_run_id where id = j.id returning * into j;
  end if;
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
                    or (state = 'PREVIEW_READY' and chat_mode is not null and preview_at < now() - interval '1 minute')
                    or (state = 'DRAFT_READY' and check_requested_at < now() - interval '1 minute'
                        and check_requested_at > now() - interval '30 minutes'))
     or exists (select 1 from public.hq_listing_drafts
                 where (state = 'QUEUED' and queued_at < now() - interval '1 minute')
                    or (state = 'DRAFT_READY' and check_requested_at < now() - interval '1 minute'
                        and check_requested_at > now() - interval '30 minutes')) then
    return public.wake_hq_vinted_worker();
  end if;
  return 'idle';
end;
$$;

revoke all on function public.hq_relist_limits_internal(text), public.request_hq_relist_from_chat(text[], text)
  from public, anon, authenticated;
grant execute on function public.hq_relist_limits_internal(text), public.request_hq_relist_from_chat(text[], text)
  to service_role;
