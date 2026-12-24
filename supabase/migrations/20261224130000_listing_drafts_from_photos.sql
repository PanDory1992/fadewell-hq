-- Listing drafts from photos (FALKA CURE). 24.12.2026.
-- Miki sends photos and facts in chat; Claude writes the CURE analysis and listing,
-- proposes Vinted fields and a price from HQ's own sales, reads everything back,
-- and after Miki's "tak" queues one draft. The worker uploads the photos and
-- creates a Vinted DRAFT (never publishes). Miki publishes; HQ then links the DEN
-- and records the published text next to Claude's draft (what Miki changed).

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('hq-listing-photos', 'hq-listing-photos', false, 20971520, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do nothing;

drop policy if exists "hq owner listing photo read" on storage.objects;
create policy "hq owner listing photo read" on storage.objects
  for select to authenticated using (bucket_id = 'hq-listing-photos' and public.is_hq_owner());

create table if not exists public.hq_listing_drafts (
  id uuid primary key default gen_random_uuid(),
  item_id text references public.hq_ledger_items(item_id),
  state text not null default 'PREPARING'
    check (state in ('PREPARING', 'QUEUED', 'RUNNING', 'DRAFT_READY', 'DONE', 'FAILED', 'NEEDS_CHECK', 'CANCELLED')),
  fields jsonb not null default '{}'::jsonb,
  photo_keys jsonb not null default '[]'::jsonb,
  owner_notes text,
  analysis text,
  listing_text text,
  price_basis jsonb,
  summary text,
  confirmed_words text,
  confirmed_at timestamptz,
  requested_via text not null default 'CHAT',
  draft_vinted_item_id text,
  new_vinted_item_id text,
  event_id bigint,
  published jsonb,
  check_requested_at timestamptz,
  steps jsonb not null default '[]'::jsonb,
  error text,
  run_id text,
  attempts integer not null default 0,
  created_at timestamptz not null default now(),
  queued_at timestamptz,
  started_at timestamptz,
  finished_at timestamptz,
  updated_at timestamptz not null default now()
);
create index if not exists hq_listing_drafts_state on public.hq_listing_drafts(state);
create index if not exists hq_listing_drafts_item on public.hq_listing_drafts(item_id);
create unique index if not exists hq_listing_drafts_draft_id on public.hq_listing_drafts(draft_vinted_item_id)
  where draft_vinted_item_id is not null;

alter table public.hq_listing_drafts enable row level security;
drop policy if exists "hq owner listing drafts read" on public.hq_listing_drafts;
create policy "hq owner listing drafts read" on public.hq_listing_drafts
  for select to authenticated using (public.is_hq_owner());

create or replace function public.touch_hq_listing_draft() returns trigger
language plpgsql as $$ begin new.updated_at := now(); return new; end; $$;
drop trigger if exists touch_hq_listing_draft on public.hq_listing_drafts;
create trigger touch_hq_listing_draft before update on public.hq_listing_drafts
  for each row execute function public.touch_hq_listing_draft();

-- One-time photo intake: Claude opens it, the Edge function hq-listing-intake
-- accepts up to 20 photos for that one draft for 20 minutes. Only a hash is stored.
create table if not exists public.hq_listing_photo_intake (
  token_hash text primary key,
  draft_id uuid not null references public.hq_listing_drafts(id) on delete cascade,
  expires_at timestamptz not null,
  used integer not null default 0,
  created_at timestamptz not null default now()
);
alter table public.hq_listing_photo_intake enable row level security;

create or replace function public.start_hq_listing_draft(p_item_id text, p_owner_notes text)
returns jsonb
language plpgsql security definer set search_path = public, extensions
as $$
declare d uuid; token text;
begin
  if p_item_id is not null and not exists (select 1 from public.hq_ledger_items where item_id = p_item_id) then
    raise exception 'Nieznany DEN %', p_item_id;
  end if;
  insert into public.hq_listing_drafts(item_id, owner_notes) values (p_item_id, p_owner_notes) returning id into d;
  token := encode(gen_random_bytes(24), 'hex');
  insert into public.hq_listing_photo_intake(token_hash, draft_id, expires_at)
  values (encode(digest(token, 'sha256'), 'hex'), d, now() + interval '20 minutes');
  return jsonb_build_object('draft_id', d, 'intake_token', token, 'expires_in_min', 20);
end;
$$;

create or replace function public.reopen_hq_listing_photo_intake(p_draft_id uuid)
returns jsonb
language plpgsql security definer set search_path = public, extensions
as $$
declare token text;
begin
  if not exists (select 1 from public.hq_listing_drafts where id = p_draft_id and state = 'PREPARING') then
    raise exception 'Szkic nie jest w przygotowaniu';
  end if;
  delete from public.hq_listing_photo_intake where draft_id = p_draft_id;
  token := encode(gen_random_bytes(24), 'hex');
  insert into public.hq_listing_photo_intake(token_hash, draft_id, expires_at)
  values (encode(digest(token, 'sha256'), 'hex'), p_draft_id, now() + interval '20 minutes');
  return jsonb_build_object('draft_id', p_draft_id, 'intake_token', token, 'expires_in_min', 20);
end;
$$;

-- Used by the Edge function only (service role): checks the token and counts a photo.
create or replace function public.use_hq_listing_photo_intake(p_token_hash text)
returns uuid
language plpgsql security definer set search_path = public
as $$
declare d uuid;
begin
  update public.hq_listing_photo_intake i set used = used + 1
   where i.token_hash = p_token_hash and i.expires_at > now() and i.used < 20
     and exists (select 1 from public.hq_listing_drafts x where x.id = i.draft_id and x.state = 'PREPARING')
  returning i.draft_id into d;
  return d;
end;
$$;

create or replace function public.peek_hq_listing_photo_intake(p_token_hash text)
returns uuid
language sql security definer set search_path = public
as $$
  select i.draft_id from public.hq_listing_photo_intake i
   where i.token_hash = p_token_hash and i.expires_at > now();
$$;

create or replace function public.listing_fields_problem(f jsonb)
returns text
language plpgsql immutable as $$
declare k text;
begin
  for k in select jsonb_object_keys(f) loop
    if k not in ('title', 'description', 'price', 'currency', 'catalog_id', 'condition', 'brand_id', 'brand', 'size_id',
                 'color_ids', 'package_size_id', 'attributes', 'measurement_width', 'measurement_length', 'isbn') then
      return 'Niedozwolone pole: ' || k;
    end if;
  end loop;
  if coalesce(btrim(f->>'title'), '') = '' then return 'Brak tytułu'; end if;
  if coalesce(btrim(f->>'description'), '') = '' then return 'Brak opisu'; end if;
  if coalesce((f->>'price')::numeric, 0) <= 0 then return 'Brak ceny'; end if;
  if coalesce((f->>'catalog_id')::bigint, 0) <= 0 then return 'Brak kategorii'; end if;
  if coalesce((f->>'condition')::bigint, 0) <= 0 then return 'Brak stanu'; end if;
  if coalesce((f->>'brand_id')::bigint, 0) <= 0 and coalesce(btrim(f->>'brand'), '') = '' then return 'Brak marki'; end if;
  if coalesce((f->>'package_size_id')::bigint, 0) <= 0 then return 'Brak rozmiaru paczki'; end if;
  return null;
end;
$$;

-- Claude saves the CURE output, fields and price basis while the draft is PREPARING.
create or replace function public.save_hq_listing_draft(p_draft_id uuid, p_fields jsonb, p_photo_keys jsonb,
                                                        p_analysis text, p_listing_text text, p_price_basis jsonb)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare problem text; missing integer;
begin
  if not exists (select 1 from public.hq_listing_drafts where id = p_draft_id and state = 'PREPARING') then
    raise exception 'Szkic nie jest w przygotowaniu';
  end if;
  problem := public.listing_fields_problem(coalesce(p_fields, '{}'::jsonb));
  if problem is not null then raise exception '%', problem; end if;
  if jsonb_typeof(p_photo_keys) <> 'array' or jsonb_array_length(p_photo_keys) not between 1 and 20 then
    raise exception 'Szkic potrzebuje od 1 do 20 zdjęć';
  end if;
  select count(*) into missing from jsonb_array_elements_text(p_photo_keys) k
   where k not like p_draft_id::text || '/%'
      or not exists (select 1 from storage.objects o where o.bucket_id = 'hq-listing-photos' and o.name = k);
  if missing > 0 then raise exception 'Brakuje % zdjęć w magazynie HQ', missing; end if;
  update public.hq_listing_drafts
     set fields = p_fields, photo_keys = p_photo_keys, analysis = p_analysis, listing_text = p_listing_text,
         price_basis = p_price_basis
   where id = p_draft_id;
  return jsonb_build_object('ok', true, 'draft_id', p_draft_id);
end;
$$;

-- After Miki's "tak" to the read-back: queue the draft and wake the worker.
create or replace function public.queue_hq_listing_draft(p_draft_id uuid, p_summary text, p_confirmed_words text)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare d public.hq_listing_drafts; problem text;
begin
  select * into d from public.hq_listing_drafts where id = p_draft_id for update;
  if d.id is null or d.state <> 'PREPARING' then raise exception 'Szkic nie jest w przygotowaniu'; end if;
  if coalesce(btrim(p_confirmed_words), '') = '' or coalesce(btrim(p_summary), '') = '' then
    raise exception 'Szkic wymaga odczytanej zmiany i potwierdzenia Mikiego';
  end if;
  problem := public.listing_fields_problem(d.fields);
  if problem is not null then raise exception '%', problem; end if;
  if jsonb_array_length(d.photo_keys) = 0 then raise exception 'Brak zdjęć'; end if;
  update public.hq_listing_drafts
     set state = 'QUEUED', summary = p_summary, confirmed_words = p_confirmed_words, confirmed_at = now(), queued_at = now()
   where id = p_draft_id;
  delete from public.hq_listing_photo_intake where draft_id = p_draft_id;
  perform public.wake_hq_vinted_worker();
  return jsonb_build_object('ok', true, 'draft_id', p_draft_id, 'state', 'QUEUED');
end;
$$;

create or replace function public.cancel_hq_listing_draft(p_draft_id uuid)
returns jsonb
language plpgsql security definer set search_path = public
as $$
begin
  if auth.uid() is not null and not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  update public.hq_listing_drafts set state = 'CANCELLED', finished_at = now(), check_requested_at = null
   where id = p_draft_id and state in ('PREPARING', 'QUEUED', 'DRAFT_READY', 'FAILED', 'NEEDS_CHECK');
  if not found then raise exception 'Tego szkicu nie da się już anulować'; end if;
  delete from public.hq_listing_photo_intake where draft_id = p_draft_id;
  return jsonb_build_object('ok', true);
end;
$$;

-- Worker: one draft at a time.
create or replace function public.claim_hq_listing_draft(p_run_id text)
returns public.hq_listing_drafts
language plpgsql security definer set search_path = public
as $$
declare d public.hq_listing_drafts;
begin
  update public.hq_listing_drafts
     set state = 'NEEDS_CHECK', finished_at = now(),
         error = 'Tworzenie szkicu przerwało się w trakcie (ponad 30 minut). Sprawdź szkice w Vinted, zanim zlecisz ponownie.'
   where state = 'RUNNING' and started_at < now() - interval '30 minutes';
  if exists (select 1 from public.hq_listing_drafts where state = 'RUNNING') then return null; end if;
  select * into d from public.hq_listing_drafts where state = 'QUEUED' order by queued_at limit 1 for update skip locked;
  if d.id is null then return null; end if;
  update public.hq_listing_drafts set state = 'RUNNING', started_at = now(), run_id = p_run_id, attempts = attempts + 1
   where id = d.id returning * into d;
  return d;
end;
$$;

create or replace function public.claim_hq_listing_draft_check(p_run_id text)
returns public.hq_listing_drafts
language plpgsql security definer set search_path = public
as $$
declare d public.hq_listing_drafts;
begin
  update public.hq_listing_drafts set check_requested_at = null
   where check_requested_at < now() - interval '30 minutes' or (check_requested_at is not null and state <> 'DRAFT_READY');
  select * into d from public.hq_listing_drafts
   where state = 'DRAFT_READY' and check_requested_at is not null
   order by check_requested_at limit 1 for update skip locked;
  if d.id is null then return null; end if;
  update public.hq_listing_drafts set check_requested_at = null, run_id = p_run_id where id = d.id returning * into d;
  return d;
end;
$$;

-- The draft is live on Vinted: link the DEN (new listing), record what was published.
create or replace function public.link_hq_listing_draft(p_draft_id uuid, p_new_id text, p_title text, p_price numeric,
                                                        p_photo_url text, p_published jsonb)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare d record; current_id text; status text; conflicting text; ev bigint; evid jsonb;
begin
  select * into d from public.hq_listing_drafts where id = p_draft_id for update;
  if d.id is null or d.state <> 'DRAFT_READY' then raise exception 'Szkic nie czeka na publikację'; end if;
  if nullif(p_new_id, '') is null then raise exception 'Brak ID ogłoszenia'; end if;
  update public.hq_listing_drafts set published = p_published, new_vinted_item_id = p_new_id where id = d.id;
  if d.item_id is null then
    raise exception 'Ogłoszenie % opublikowane, ale szkic nie ma DEN — przypnij je do DEN w Akcjach', p_new_id;
  end if;
  select vinted_item_id, ledger_status into current_id, status from public.hq_ledger_items where item_id = d.item_id for update;
  if status = 'LISTED-BACKLOG' and current_id = p_new_id then
    update public.hq_listing_drafts
       set state = 'DONE', finished_at = now(), error = null,
           steps = steps || jsonb_build_array(jsonb_build_object('at', now(), 'step', 'link', 'ok', true,
                                                                 'note', 'DEN już przypięty przez odczyt konta'))
     where id = d.id;
    return jsonb_build_object('ok', true, 'already_linked', true, 'item_id', d.item_id);
  end if;
  if status <> 'UNLISTED-BACKLOG' then
    raise exception 'DEN % ma status % (ogłoszenie %), a nie czeka na wystawienie', d.item_id, status, coalesce(current_id, '—');
  end if;
  select item_id into conflicting from public.hq_ledger_items
   where vinted_item_id = p_new_id and item_id <> d.item_id and ledger_status <> 'SOLD' limit 1;
  if conflicting is not null then raise exception 'Ogłoszenie % należy już do %', p_new_id, conflicting; end if;

  evid := jsonb_build_object('actor', 'OWNER_HQ', 'listing_draft_id', d.id, 'confirmed_at', d.confirmed_at, 'linked_at', now());
  update public.hq_ledger_items
     set listed = true, ledger_status = 'LISTED-BACKLOG', vinted_item_id = p_new_id,
         listing_url = 'https://www.vinted.pl/items/' || p_new_id,
         listed_on = coalesce(listed_on, (now() at time zone 'Europe/Warsaw')::date),
         live_title = coalesce(nullif(p_title, ''), live_title),
         live_list_price = coalesce(p_price, live_list_price),
         last_live_check_on = (now() at time zone 'Europe/Warsaw')::date,
         last_photo_url = coalesce(nullif(p_photo_url, ''), last_photo_url),
         version = version + 1
   where item_id = d.item_id;
  insert into public.hq_vinted_listing_lineage(vinted_item_id, item_id, state, last_seen_at, replaced_by_vinted_item_id, evidence, resolved_at, resolved_by)
  values (p_new_id, d.item_id, 'ACTIVE', now(), null, evid, now(), 'OWNER_HQ')
  on conflict (vinted_item_id) do update
     set item_id = excluded.item_id, state = 'ACTIVE', last_seen_at = excluded.last_seen_at, replaced_by_vinted_item_id = null,
         evidence = public.hq_vinted_listing_lineage.evidence || excluded.evidence,
         resolved_at = excluded.resolved_at, resolved_by = excluded.resolved_by;
  insert into public.hq_ledger_events(item_id, event_type, occurred_on, amount, detail, source, external_key)
  values (d.item_id, 'LISTED', (now() at time zone 'Europe/Warsaw')::date, p_price,
          format('HQ: wystawienie %s — szkic ze zdjęć przygotowany w HQ na Twoje polecenie, opublikowany przez Ciebie w Vinted.', p_new_id),
          'MANUAL', 'hq-listing-draft:' || d.id)
  on conflict do nothing
  returning id into ev;
  update public.hq_listing_drafts set state = 'DONE', event_id = ev, finished_at = now(), error = null where id = d.id;
  return jsonb_build_object('ok', true, 'item_id', d.item_id, 'vinted_item_id', p_new_id, 'event_id', ev);
end;
$$;

-- Every 10 minutes: a draft the account read sees as live gets one check read
-- (links the DEN and records the published text). Gone for 3 hours -> Sprawy.
create or replace function public.finalize_hq_listing_drafts()
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare n_check integer; n_gone integer;
begin
  update public.hq_listing_drafts d set check_requested_at = now()
    from public.hq_vinted_listing_states s
   where d.state = 'DRAFT_READY' and d.check_requested_at is null and s.vinted_item_id = d.draft_vinted_item_id
     and s.state in ('ACTIVE', 'RESERVED');
  get diagnostics n_check = row_count;
  update public.hq_listing_drafts d
     set state = 'NEEDS_CHECK', finished_at = now(),
         error = 'Szkic zniknął z konta i HQ nie widzi go jako aktywnego ogłoszenia. Jeśli go opublikowałeś, przypnij ogłoszenie do DEN w Akcjach.'
    from public.hq_vinted_listing_states s
   where d.state = 'DRAFT_READY' and s.vinted_item_id = d.draft_vinted_item_id
     and s.state = 'ABSENT' and s.absent_since < now() - interval '3 hours';
  get diagnostics n_gone = row_count;
  if n_check > 0 then perform public.wake_hq_vinted_worker(); end if;
  return jsonb_build_object('check', n_check, 'needs_check', n_gone);
end;
$$;

-- Owner button "Opublikowałem — sprawdź teraz" covers relist drafts and listing drafts.
create or replace function public.request_hq_draft_check()
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare n integer; m integer;
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  update public.hq_vinted_relist_jobs set check_requested_at = now()
   where state = 'DRAFT_READY' and draft_vinted_item_id is not null;
  get diagnostics n = row_count;
  update public.hq_listing_drafts set check_requested_at = now()
   where state = 'DRAFT_READY' and draft_vinted_item_id is not null;
  get diagnostics m = row_count;
  return jsonb_build_object('drafts', n + m);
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

-- A new pair without a DEN: Claude creates the PURCHASE only with Miki's figures and "tak".
create or replace function public.create_hq_den_from_chat(p jsonb, p_confirmed_words text)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare payload jsonb := coalesce(p, '{}'::jsonb); next_item text; ev bigint;
begin
  if coalesce(btrim(p_confirmed_words), '') = '' then raise exception 'Nowy DEN wymaga potwierdzenia Mikiego'; end if;
  if nullif(payload->>'total_capital', '') is null or nullif(btrim(payload->>'name'), '') is null then
    raise exception 'Nowy DEN wymaga nazwy i kapitału (koszt zakupu + dostawa)';
  end if;
  perform pg_advisory_xact_lock(hashtext('fadewell-hq-den-id'));
  select format('DEN-%s', lpad((coalesce(max(substring(item_id from '[0-9]+$')::integer), 0) + 1)::text, 3, '0'))
    into next_item from public.hq_ledger_items where item_id ~ '^DEN-[0-9]+$';
  payload := payload || jsonb_build_object('action_type', 'PURCHASE', 'item_id', next_item, 'source', 'MANUAL',
                                           'external_key', 'chat-den:' || md5(payload::text || p_confirmed_words));
  ev := public.apply_hq_ledger_action(payload);
  return jsonb_build_object('ok', true, 'item_id', next_item, 'event_id', ev);
end;
$$;

revoke all on function public.start_hq_listing_draft(text, text), public.reopen_hq_listing_photo_intake(uuid),
  public.use_hq_listing_photo_intake(text), public.peek_hq_listing_photo_intake(text), public.save_hq_listing_draft(uuid, jsonb, jsonb, text, text, jsonb),
  public.queue_hq_listing_draft(uuid, text, text), public.claim_hq_listing_draft(text),
  public.claim_hq_listing_draft_check(text), public.link_hq_listing_draft(uuid, text, text, numeric, text, jsonb),
  public.finalize_hq_listing_drafts(), public.create_hq_den_from_chat(jsonb, text)
  from public, anon, authenticated;
grant execute on function public.start_hq_listing_draft(text, text), public.reopen_hq_listing_photo_intake(uuid),
  public.use_hq_listing_photo_intake(text), public.peek_hq_listing_photo_intake(text), public.save_hq_listing_draft(uuid, jsonb, jsonb, text, text, jsonb),
  public.queue_hq_listing_draft(uuid, text, text), public.claim_hq_listing_draft(text),
  public.claim_hq_listing_draft_check(text), public.link_hq_listing_draft(uuid, text, text, numeric, text, jsonb),
  public.finalize_hq_listing_drafts(), public.create_hq_den_from_chat(jsonb, text)
  to service_role;
revoke all on function public.cancel_hq_listing_draft(uuid) from public, anon;
grant execute on function public.cancel_hq_listing_draft(uuid) to authenticated, service_role;
revoke all on function public.request_hq_draft_check() from public, anon;
grant execute on function public.request_hq_draft_check() to authenticated, service_role;

select cron.schedule('hq-listing-draft-follow-up', '*/10 * * * *', $$select public.finalize_hq_listing_drafts()$$);
