-- Fix (24.12.2026): a published relist draft is often linked first by the
-- hourly account read (account-confirmed relist: old listing gone, new one
-- active) — before the 10-minute draft follow-up. The follow-up then saw the
-- DEN already on the new listing and marked the job NEEDS_CHECK (6 false
-- Sprawy). Now "the DEN already points to the new listing" closes the job as
-- DONE without a second LISTED event; the six jobs are closed the same way.

create or replace function public.link_hq_owner_relist(p_job_id uuid, p_new_id text, p_title text,
                                                       p_price numeric, p_photo_url text)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
  j record;
  current_id text;
  status text;
  evid jsonb;
  ev bigint;
  conflicting text;
begin
  select * into j from public.hq_vinted_relist_jobs where id = p_job_id for update;
  if j.id is null or j.state not in ('RUNNING', 'DRAFT_READY') then raise exception 'Relist job is not waiting for a link'; end if;
  if nullif(p_new_id, '') is null or p_new_id = j.old_vinted_item_id then raise exception 'A different new listing ID is required'; end if;
  select vinted_item_id, ledger_status into current_id, status from public.hq_ledger_items where item_id = j.item_id for update;
  if status = 'LISTED-BACKLOG' and current_id = p_new_id then
    update public.hq_vinted_relist_jobs
       set state = 'DONE', new_vinted_item_id = p_new_id, finished_at = now(), error = null,
           steps = steps || jsonb_build_array(jsonb_build_object('at', now(), 'step', 'link', 'ok', true,
                                                                 'note', 'DEN już przeniesiony przez odczyt konta'))
     where id = j.id;
    return jsonb_build_object('ok', true, 'job_id', j.id, 'item_id', j.item_id, 'vinted_item_id', p_new_id, 'already_linked', true);
  end if;
  if status <> 'LISTED-BACKLOG' or current_id is distinct from j.old_vinted_item_id then
    raise exception 'DEN % no longer points to listing %', j.item_id, j.old_vinted_item_id;
  end if;
  select item_id into conflicting from public.hq_ledger_items
   where vinted_item_id = p_new_id and item_id <> j.item_id and ledger_status <> 'SOLD' limit 1;
  if conflicting is not null then raise exception 'New listing already belongs to %', conflicting; end if;

  evid := jsonb_build_object('actor', 'OWNER_HQ', 'relist_job_id', j.id, 'mode', j.mode, 'confirmed_at', j.confirmed_at,
                             'photo_source', j.photo_source, 'deleted_at', j.deleted_at, 'linked_at', now());
  update public.hq_ledger_items
     set listed = true, ledger_status = 'LISTED-BACKLOG', vinted_item_id = p_new_id,
         listing_url = 'https://www.vinted.pl/items/' || p_new_id,
         live_title = coalesce(nullif(p_title, ''), live_title),
         live_list_price = coalesce(p_price, live_list_price),
         last_live_check_on = (now() at time zone 'Europe/Warsaw')::date,
         last_photo_url = coalesce(nullif(p_photo_url, ''), last_photo_url),
         version = version + 1
   where item_id = j.item_id;

  insert into public.hq_vinted_listing_lineage(vinted_item_id, item_id, state, last_seen_at, replaced_by_vinted_item_id, evidence, resolved_at, resolved_by)
  values (j.old_vinted_item_id, j.item_id, 'REPLACED', now(), p_new_id, evid, now(), 'OWNER_HQ')
  on conflict (vinted_item_id) do update
     set item_id = excluded.item_id, state = 'REPLACED', last_seen_at = excluded.last_seen_at,
         replaced_by_vinted_item_id = excluded.replaced_by_vinted_item_id,
         evidence = public.hq_vinted_listing_lineage.evidence || excluded.evidence,
         resolved_at = excluded.resolved_at, resolved_by = excluded.resolved_by;
  insert into public.hq_vinted_listing_lineage(vinted_item_id, item_id, state, last_seen_at, replaced_by_vinted_item_id, evidence, resolved_at, resolved_by)
  values (p_new_id, j.item_id, 'ACTIVE', now(), null, evid, now(), 'OWNER_HQ')
  on conflict (vinted_item_id) do update
     set item_id = excluded.item_id, state = 'ACTIVE', last_seen_at = excluded.last_seen_at, replaced_by_vinted_item_id = null,
         evidence = public.hq_vinted_listing_lineage.evidence || excluded.evidence,
         resolved_at = excluded.resolved_at, resolved_by = excluded.resolved_by;

  insert into public.hq_vinted_relist_candidates(item_id, old_vinted_item_id, new_vinted_item_id, state, first_seen_at, last_seen_at,
    last_reason, new_title, new_price_pln, new_photo_url, evidence, resolved_at, resolved_by, updated_at)
  values (j.item_id, j.old_vinted_item_id, p_new_id, 'CONFIRMED', now(), now(), 'owner_hq_relist',
          nullif(p_title, ''), p_price, nullif(p_photo_url, ''), evid, now(), 'OWNER_HQ', now())
  on conflict (item_id, old_vinted_item_id, new_vinted_item_id) do update
     set state = 'CONFIRMED', last_seen_at = now(), last_reason = 'owner_hq_relist',
         evidence = public.hq_vinted_relist_candidates.evidence || excluded.evidence,
         resolved_at = now(), resolved_by = 'OWNER_HQ', updated_at = now();

  insert into public.hq_ledger_events(item_id, event_type, occurred_on, amount, detail, source, external_key)
  values (j.item_id, 'LISTED', (now() at time zone 'Europe/Warsaw')::date, p_price,
          case j.mode
            when 'DRAFT' then format(U&'HQ: relist przez szkic %s \2192 %s — szkic utworzony w HQ na Twoje polecenie, opublikowany przez Ciebie w Vinted.', j.old_vinted_item_id, p_new_id)
            else format(U&'HQ: relist wykonany na Twoje polecenie %s \2192 %s (zdjęcia: %s).', j.old_vinted_item_id, p_new_id,
                        case j.photo_source when 'NEW' then 'nowe' else 'obecne' end)
          end,
          'MANUAL', 'hq-relist:' || j.id)
  on conflict do nothing
  returning id into ev;

  update public.hq_vinted_relist_jobs
     set state = 'DONE', new_vinted_item_id = p_new_id, event_id = ev, finished_at = now(), error = null
   where id = j.id;
  return jsonb_build_object('ok', true, 'job_id', j.id, 'item_id', j.item_id, 'old_vinted_item_id', j.old_vinted_item_id,
                            'vinted_item_id', p_new_id, 'event_id', ev);
end;
$$;

-- Close the six jobs whose DEN the account read already moved to the draft.
update public.hq_vinted_relist_jobs j
   set state = 'DONE', new_vinted_item_id = j.draft_vinted_item_id, error = null,
       steps = j.steps || jsonb_build_array(jsonb_build_object('at', now(), 'step', 'link', 'ok', true,
                                                               'note', 'DEN już przeniesiony przez odczyt konta (naprawa 24.12)'))
  from public.hq_ledger_items i
 where i.item_id = j.item_id and j.state = 'NEEDS_CHECK' and j.draft_vinted_item_id is not null
   and i.ledger_status = 'LISTED-BACKLOG' and i.vinted_item_id = j.draft_vinted_item_id
   and j.error like 'Szkic opublikowany jako %, ale HQ nie mogło przenieść DEN: DEN % no longer points to listing %';
