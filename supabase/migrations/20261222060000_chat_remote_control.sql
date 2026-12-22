-- Remote control from a Claude chat (owner decision 22.12.2026).
--
-- Miki dictates in any Claude chat with the Supabase connector. Claude queues
-- Vinted Center calls with queue_hq_vinted_chat_call(); reads (search, inbox,
-- conversations, offers, items) run at once. Four writes are allowed from the
-- chat only, each only after Claude read the exact change back and Miki
-- confirmed it; the confirmation is stored with the call:
--   edit_item      price, title, description, measurements of one listed DEN
--   send_message   reply in one existing conversation
--   respond_offer  accept or decline one buyer offer
--   counter_offer  propose one price to the buyer of one transaction
-- Every other write, automation and checkout stays blocked, and calls queued
-- from the HQ page stay read-only. The queue wakes the worker immediately and
-- every 2 minutes as a safety net.
--
-- Also: relist limits removed (owner decision 22.12.2026). Relists stay owner
-- confirmed and one at a time; the 30-day and 3-per-day limits are gone.

alter table public.hq_vinted_gateway_calls
  add column if not exists requested_via text not null default 'HQ' check (requested_via in ('HQ', 'CHAT')),
  add column if not exists approval jsonb,
  add column if not exists approved_at timestamptz,
  add column if not exists summary text;

create or replace function public.hq_vinted_chat_write_capabilities()
returns text[] language sql immutable as $$
  select array['edit_item', 'send_message', 'respond_offer', 'counter_offer']
$$;

-- Starts the Vinted Center worker through the GitHub scheduler.
create or replace function public.wake_hq_vinted_worker()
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
    body := '{"workflow":"vinted-gateway-tool.yml"}'::jsonb,
    timeout_milliseconds := 20000
  );
  return 'dispatched';
end;
$$;

-- Safety net: wake the worker when something waits longer than a minute.
create or replace function public.wake_hq_vinted_worker_if_pending()
returns text
language plpgsql security definer set search_path = public
as $$
begin
  if exists (select 1 from public.hq_vinted_gateway_calls where state = 'QUEUED' and requested_at < now() - interval '1 minute')
     or exists (select 1 from public.hq_vinted_relist_jobs
                 where (state = 'QUEUED' and confirmed_at < now() - interval '1 minute')
                    or (state = 'PREVIEW_QUEUED' and requested_at < now() - interval '1 minute')) then
    return public.wake_hq_vinted_worker();
  end if;
  return 'idle';
end;
$$;

-- Claude's entry point (service role only). p_confirmed_words: Miki's own
-- words that confirmed the change Claude read back (required for writes).
create or replace function public.queue_hq_vinted_chat_call(p_capability text, p_arguments jsonb default '{}'::jsonb,
                                                            p_summary text default null, p_confirmed_words text default null)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
  args jsonb := coalesce(p_arguments, '{}'::jsonb);
  is_write boolean := p_capability = any(public.hq_vinted_chat_write_capabilities());
  den record;
  bad text;
  call_id uuid;
begin
  if jsonb_typeof(args) <> 'object' then raise exception 'arguments must be a JSON object'; end if;
  if is_write then
    if nullif(btrim(coalesce(p_confirmed_words, '')), '') is null or nullif(btrim(coalesce(p_summary, '')), '') is null then
      raise exception 'A write needs the read-back summary and the owner''s confirming words';
    end if;
    if p_capability = 'edit_item' then
      select string_agg(k, ', ') into bad from jsonb_object_keys(args) k
       where k not in ('item', 'price', 'title', 'description', 'measurement_width', 'measurement_length');
      if bad is not null then raise exception 'edit_item may change only price, title, description, measurements (got %)', bad; end if;
      if (args->>'item') !~ '^[0-9]+$' then raise exception 'edit_item needs the numeric Vinted listing id'; end if;
      if (select count(*) from jsonb_object_keys(args)) < 2 then raise exception 'edit_item needs at least one change'; end if;
      if args ? 'price' and (jsonb_typeof(args->'price') <> 'number' or (args->>'price')::numeric <= 0) then
        raise exception 'price must be a positive number';
      end if;
      select item_id, ledger_status into den from public.hq_ledger_items where vinted_item_id = args->>'item' limit 1;
      if den.item_id is null or den.ledger_status <> 'LISTED-BACKLOG' then
        raise exception 'Listing % is not a listed DEN in HQ', args->>'item';
      end if;
    elsif p_capability = 'send_message' then
      if (select array_agg(k order by k) from jsonb_object_keys(args) k) <> array['conversation_id', 'text'] then
        raise exception 'send_message needs exactly conversation_id and text (replies only)';
      end if;
      if (args->>'conversation_id') !~ '^[0-9]+$' or length(btrim(args->>'text')) = 0 or length(args->>'text') > 2000 then
        raise exception 'send_message needs a numeric conversation_id and 1-2000 characters of text';
      end if;
    elsif p_capability = 'respond_offer' then
      if (select array_agg(k order by k) from jsonb_object_keys(args) k) <> array['accept', 'offer_request_id', 'transaction_id']
         or jsonb_typeof(args->'accept') <> 'boolean' then
        raise exception 'respond_offer needs transaction_id, offer_request_id and accept (true/false)';
      end if;
    elsif p_capability = 'counter_offer' then
      if (select array_agg(k order by k) from jsonb_object_keys(args) k) <> array['price', 'transaction_id']
         or jsonb_typeof(args->'price') <> 'number' or (args->>'price')::numeric <= 0 then
        raise exception 'counter_offer needs transaction_id and a positive price';
      end if;
    end if;
  end if;
  insert into public.hq_vinted_gateway_calls(capability, arguments, requested_via, summary, approval, approved_at)
  values (p_capability, args, 'CHAT', nullif(p_summary, ''),
          case when is_write then jsonb_build_object('confirmed_words', p_confirmed_words, 'summary', p_summary, 'via', 'claude_chat') end,
          case when is_write then now() end)
  returning id into call_id;
  perform public.wake_hq_vinted_worker();
  return jsonb_build_object('call_id', call_id, 'capability', p_capability, 'write', is_write);
end;
$$;

revoke all on function public.hq_vinted_chat_write_capabilities() from public, anon;
revoke all on function public.wake_hq_vinted_worker() from public, anon, authenticated;
revoke all on function public.wake_hq_vinted_worker_if_pending() from public, anon, authenticated;
revoke all on function public.queue_hq_vinted_chat_call(text, jsonb, text, text) from public, anon, authenticated;
grant execute on function public.queue_hq_vinted_chat_call(text, jsonb, text, text), public.wake_hq_vinted_worker(),
  public.wake_hq_vinted_worker_if_pending() to service_role;

select cron.schedule('hq-vinted-worker-safety-wake', '*/2 * * * *', $$select public.wake_hq_vinted_worker_if_pending()$$);

-- Relist without the 30-day and 3-per-day limits (owner decision 22.12.2026).
create or replace function public.hq_relist_limits(p_item_id text)
returns jsonb
language plpgsql stable security definer set search_path = public
as $$
declare
  it record;
  st record;
  last_relist timestamptz;
  today_count integer;
  busy boolean;
  open_order boolean := false;
  reason text;
begin
  if not public.is_hq_owner() and coalesce(auth.role(), '') <> 'service_role' then
    raise exception 'HQ owner access is required';
  end if;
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
