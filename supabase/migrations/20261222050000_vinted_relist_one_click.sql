-- One-click relist from HQ (owner decision 22.12.2026).
--
-- The only write on the Vinted account HQ may perform. It runs only when the
-- owner asks for it: one listing at a time, preview first, then confirmation.
-- Two modes:
-- * DRAFT (default): HQ creates a draft with the same fields and the current
--   photos, and only then deletes the old listing. The owner replaces the
--   photos in Vinted and publishes the draft himself; when the account read
--   sees it active, HQ moves the DEN to it.
-- * PUBLISH: HQ deletes the old listing and publishes the new one (new photos
--   from the owner's phone by default, or the current ones).
-- * Limits: the same DEN at most once per 30 days (HQ relists and relists
--   confirmed from the account both count); at most 3 confirmed relists per
--   Warsaw calendar day; one relist in progress at a time.
-- * Only an ACTIVE listing of a listed DEN, without an open sale order.
-- * Before deleting, the worker keeps a full copy (fields + photos in the
--   private bucket hq-relist-photos), so a failed publication can be retried.
-- * The Ledger is never edited: the successful relist adds a LISTED event
--   (source MANUAL, the owner's action) and moves the DEN to the new listing,
--   exactly like an account-confirmed relist.
-- * A relist that removed the listing but did not finish goes to Sprawy, and
--   so does a draft with a warning or one still unpublished after 24 hours.

create table if not exists public.hq_vinted_relist_jobs (
  id uuid primary key default gen_random_uuid(),
  item_id text not null references public.hq_ledger_items(item_id),
  old_vinted_item_id text not null,
  state text not null default 'PREVIEW_QUEUED' check (state in (
    'PREVIEW_QUEUED', 'PREVIEW_READY', 'PREVIEW_FAILED', 'QUEUED', 'RUNNING', 'DRAFT_READY', 'DONE', 'FAILED',
    'NEEDS_CHECK', 'CANCELLED')),
  mode text not null default 'DRAFT' check (mode in ('DRAFT', 'PUBLISH')),
  draft_vinted_item_id text,
  photo_source text check (photo_source in ('NEW', 'CURRENT')),
  photo_paths jsonb not null default '[]'::jsonb check (jsonb_typeof(photo_paths) = 'array'),
  preview jsonb,
  backup jsonb,
  publish_only boolean not null default false,
  attempts integer not null default 0,
  new_vinted_item_id text,
  event_id bigint,
  error text,
  steps jsonb not null default '[]'::jsonb,
  requested_by uuid,
  requested_at timestamptz not null default now(),
  preview_at timestamptz,
  confirmed_at timestamptz,
  started_at timestamptz,
  deleted_at timestamptz,
  finished_at timestamptz,
  run_id text
);
create index if not exists hq_vinted_relist_jobs_item on public.hq_vinted_relist_jobs (item_id, requested_at desc);
create index if not exists hq_vinted_relist_jobs_state on public.hq_vinted_relist_jobs (state, requested_at);
create unique index if not exists hq_vinted_relist_jobs_one_open_per_item on public.hq_vinted_relist_jobs (item_id)
  where state in ('PREVIEW_QUEUED', 'PREVIEW_READY', 'QUEUED', 'RUNNING');

alter table public.hq_vinted_relist_jobs enable row level security;
drop policy if exists "hq owner relist jobs" on public.hq_vinted_relist_jobs;
create policy "hq owner relist jobs" on public.hq_vinted_relist_jobs for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_relist_jobs from public, anon, authenticated;
grant select on public.hq_vinted_relist_jobs to authenticated;
grant all on public.hq_vinted_relist_jobs to service_role;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('hq-relist-photos', 'hq-relist-photos', false, 10485760, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do nothing;
drop policy if exists "hq owner relist photo read" on storage.objects;
create policy "hq owner relist photo read" on storage.objects for select to authenticated
  using (bucket_id = 'hq-relist-photos' and public.is_hq_owner());
drop policy if exists "hq owner relist photo upload" on storage.objects;
create policy "hq owner relist photo upload" on storage.objects for insert to authenticated
  with check (bucket_id = 'hq-relist-photos' and public.is_hq_owner());
drop policy if exists "hq owner relist photo delete" on storage.objects;
create policy "hq owner relist photo delete" on storage.objects for delete to authenticated
  using (bucket_id = 'hq-relist-photos' and public.is_hq_owner());

-- Limits and eligibility for one DEN, as the HQ page shows them.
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
    when last_relist is not null and last_relist > now() - interval '30 days'
      then format('Ten DEN był relistowany %s — kolejny relist możliwy od %s.',
                  to_char(last_relist at time zone 'Europe/Warsaw', 'DD.MM.YYYY'),
                  to_char((last_relist + interval '30 days') at time zone 'Europe/Warsaw', 'DD.MM.YYYY'))
    when today_count >= 3 then 'Dzisiejszy limit 3 relistów jest wykorzystany.'
    else null end;
  return jsonb_build_object(
    'item_id', p_item_id, 'vinted_item_id', it.vinted_item_id, 'listing_state', st.state,
    'last_relist_at', last_relist, 'next_allowed_at', last_relist + interval '30 days',
    'today_count', today_count, 'today_limit', 3, 'busy', busy,
    'eligible', reason is null, 'reason', reason);
end;
$$;

create or replace function public.request_hq_relist_preview(p_item_id text)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
  lim jsonb;
  existing record;
  job_id uuid;
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  select id, state into existing from public.hq_vinted_relist_jobs
   where item_id = p_item_id and state in ('PREVIEW_QUEUED', 'PREVIEW_READY', 'QUEUED', 'RUNNING');
  if existing.id is not null then
    return jsonb_build_object('job_id', existing.id, 'state', existing.state, 'existing', true);
  end if;
  lim := public.hq_relist_limits(p_item_id);
  if not (lim->>'eligible')::boolean then
    raise exception '%', lim->>'reason';
  end if;
  insert into public.hq_vinted_relist_jobs(item_id, old_vinted_item_id, requested_by)
  values (p_item_id, lim->>'vinted_item_id', auth.uid())
  returning id into job_id;
  return jsonb_build_object('job_id', job_id, 'state', 'PREVIEW_QUEUED');
end;
$$;

create or replace function public.confirm_hq_relist(p_job_id uuid, p_mode text, p_photo_source text, p_photo_paths jsonb default '[]'::jsonb)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
  j record;
  lim jsonb;
  paths jsonb := coalesce(p_photo_paths, '[]'::jsonb);
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  select * into j from public.hq_vinted_relist_jobs where id = p_job_id for update;
  if j.id is null then raise exception 'Nie ma takiego zlecenia relistu.'; end if;
  if j.state <> 'PREVIEW_READY' then raise exception 'Zlecenie nie czeka na potwierdzenie (stan: %).', j.state; end if;
  if j.preview_at < now() - interval '60 minutes' then
    raise exception 'Podgląd jest starszy niż godzina — odśwież go przed relistem.';
  end if;
  if p_mode not in ('DRAFT', 'PUBLISH') then raise exception 'Wybierz tryb relistu.'; end if;
  if p_mode = 'DRAFT' then p_photo_source := 'CURRENT'; end if;
  if p_photo_source not in ('NEW', 'CURRENT') then raise exception 'Wybierz źródło zdjęć.'; end if;
  if p_photo_source = 'NEW' then
    if jsonb_typeof(paths) <> 'array' or jsonb_array_length(paths) not between 1 and 20 then
      raise exception 'Dodaj od 1 do 20 nowych zdjęć.';
    end if;
    if exists (select 1 from jsonb_array_elements_text(paths) p where p not like p_job_id::text || '/%') then
      raise exception 'Zdjęcia muszą należeć do tego zlecenia.';
    end if;
  else
    paths := '[]'::jsonb;
  end if;
  lim := public.hq_relist_limits(j.item_id);
  if not (lim->>'eligible')::boolean then raise exception '%', lim->>'reason'; end if;
  if (lim->>'vinted_item_id') is distinct from j.old_vinted_item_id then
    raise exception 'DEN wskazuje już inne ogłoszenie — odśwież podgląd.';
  end if;
  if (lim->>'busy')::boolean then raise exception 'Inny relist jest w toku — poczekaj na jego koniec.'; end if;
  update public.hq_vinted_relist_jobs
     set state = 'QUEUED', mode = p_mode, photo_source = p_photo_source, photo_paths = paths, confirmed_at = now(), error = null
   where id = p_job_id;
  return jsonb_build_object('job_id', p_job_id, 'state', 'QUEUED', 'mode', p_mode);
end;
$$;

create or replace function public.cancel_hq_relist(p_job_id uuid)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare j record;
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  select * into j from public.hq_vinted_relist_jobs where id = p_job_id for update;
  if j.id is null then raise exception 'Nie ma takiego zlecenia relistu.'; end if;
  if j.state not in ('PREVIEW_QUEUED', 'PREVIEW_READY', 'PREVIEW_FAILED', 'QUEUED', 'DRAFT_READY')
     and not (j.state in ('FAILED', 'NEEDS_CHECK') and j.new_vinted_item_id is null) then
    raise exception 'Tego zlecenia nie można już anulować (stan: %).', j.state;
  end if;
  update public.hq_vinted_relist_jobs set state = 'CANCELLED', finished_at = now() where id = p_job_id;
  return jsonb_build_object('job_id', p_job_id, 'state', 'CANCELLED');
end;
$$;

-- Owner retry of the publication after the old listing was (or may have been)
-- removed. The worker first checks that the old listing is gone and that no
-- copy was published already; it never deletes anything in this mode.
create or replace function public.retry_hq_relist_publish(p_job_id uuid)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare j record;
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access is required'; end if;
  select * into j from public.hq_vinted_relist_jobs where id = p_job_id for update;
  if j.id is null then raise exception 'Nie ma takiego zlecenia relistu.'; end if;
  if j.state not in ('FAILED', 'NEEDS_CHECK') or j.new_vinted_item_id is not null or j.backup is null
     or j.draft_vinted_item_id is not null or j.mode <> 'PUBLISH' then
    raise exception 'To zlecenie nie wymaga ponownej publikacji.';
  end if;
  if exists (select 1 from public.hq_vinted_relist_jobs where state in ('QUEUED', 'RUNNING') and id <> p_job_id) then
    raise exception 'Inny relist jest w toku — poczekaj na jego koniec.';
  end if;
  update public.hq_vinted_relist_jobs
     set state = 'QUEUED', publish_only = true, error = null, finished_at = null
   where id = p_job_id;
  return jsonb_build_object('job_id', p_job_id, 'state', 'QUEUED', 'publish_only', true);
end;
$$;

-- Worker: claim the next job. A confirmed relist goes first; previews after.
create or replace function public.claim_hq_relist_job(p_run_id text)
returns public.hq_vinted_relist_jobs
language plpgsql security definer set search_path = public
as $$
declare j public.hq_vinted_relist_jobs;
begin
  update public.hq_vinted_relist_jobs
     set state = 'NEEDS_CHECK', finished_at = now(),
         error = 'Przebieg relistu przerwał się w trakcie (ponad 30 minut). Sprawdź ogłoszenie na Vinted przed ponowieniem.'
   where state = 'RUNNING' and started_at < now() - interval '30 minutes';
  update public.hq_vinted_relist_jobs
     set state = 'PREVIEW_FAILED', finished_at = now(), error = 'Podgląd nie powstał w ciągu godziny.'
   where state = 'PREVIEW_QUEUED' and requested_at < now() - interval '60 minutes';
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

-- Moves the DEN to the new listing and adds the LISTED event; Ledger history
-- is not edited. Used by the worker (PUBLISH) and by the draft follow-up.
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

-- Draft follow-up (every 10 minutes): the owner published the draft -> link.
-- The draft vanished from the account without becoming active -> NEEDS_CHECK
-- (HQ never guesses which listing it became).
create or replace function public.finalize_hq_draft_relists()
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
  j record;
  st record;
  linked integer := 0;
  checks integer := 0;
begin
  for j in select * from public.hq_vinted_relist_jobs where state = 'DRAFT_READY' and draft_vinted_item_id is not null loop
    select state, title, price_pln, absent_since, last_seen_at into st
      from public.hq_vinted_listing_states where vinted_item_id = j.draft_vinted_item_id;
    if st.state in ('ACTIVE', 'RESERVED') then
      begin
        perform public.link_hq_owner_relist(j.id, j.draft_vinted_item_id, st.title, st.price_pln, null);
        linked := linked + 1;
      exception when others then
        update public.hq_vinted_relist_jobs
           set state = 'NEEDS_CHECK', finished_at = now(),
               error = 'Szkic opublikowany jako ' || j.draft_vinted_item_id || ', ale HQ nie mogło przenieść DEN: ' || sqlerrm
         where id = j.id;
        checks := checks + 1;
      end;
    elsif st.state = 'ABSENT' and st.absent_since < now() - interval '3 hours' then
      update public.hq_vinted_relist_jobs
         set state = 'NEEDS_CHECK', finished_at = now(),
             error = 'Szkic zniknął z konta i HQ nie widzi go jako aktywnego ogłoszenia. Jeśli go opublikowałeś, potwierdź relist w Operacjach; jeśli usunąłeś — zdecyduj, co z DEN.'
       where id = j.id;
      checks := checks + 1;
    end if;
  end loop;
  return jsonb_build_object('linked', linked, 'needs_check', checks);
end;
$$;

revoke all on function public.hq_relist_limits(text) from public, anon;
revoke all on function public.request_hq_relist_preview(text) from public, anon;
revoke all on function public.confirm_hq_relist(uuid, text, text, jsonb) from public, anon;
revoke all on function public.cancel_hq_relist(uuid) from public, anon;
revoke all on function public.retry_hq_relist_publish(uuid) from public, anon;
grant execute on function public.hq_relist_limits(text), public.request_hq_relist_preview(text),
  public.confirm_hq_relist(uuid, text, text, jsonb), public.cancel_hq_relist(uuid), public.retry_hq_relist_publish(uuid)
  to authenticated, service_role;
revoke all on function public.claim_hq_relist_job(text) from public, anon, authenticated;
revoke all on function public.link_hq_owner_relist(uuid, text, text, numeric, text) from public, anon, authenticated;
revoke all on function public.finalize_hq_draft_relists() from public, anon, authenticated;
grant execute on function public.claim_hq_relist_job(text), public.link_hq_owner_relist(uuid, text, text, numeric, text),
  public.finalize_hq_draft_relists() to service_role;

select cron.schedule('hq-relist-draft-follow-up', '*/10 * * * *', $$select public.finalize_hq_draft_relists()$$);

-- Sprawy: a relist that removed (or may have removed) the listing but did not
-- finish. The removed old listing is not reported a second time as DELETED.
create or replace view public.hq_vinted_operations_exceptions
with (security_invoker = true) as
select * from (
 SELECT e.source_event_id AS reference_id, 'GMAIL_REVIEW'::text AS exception_type, e.created_at, e.event_type,
    e.item_title, e.amount, e.vinted_transaction_id
   FROM hq_external_events e
  WHERE e.source = 'GMAIL_VINTED' AND e.state = 'NEEDS_REVIEW'
UNION ALL
 SELECT t.canonical_key, 'RECORDED_SALE_WITHOUT_CASH', t.state_updated_at, 'SALE_PENDING',
    pending_mail.item_title, pending_mail.amount::numeric, t.vinted_transaction_id
   FROM hq_vinted_transaction_current t
   LEFT JOIN hq_external_events pending_mail ON pending_mail.source = 'GMAIL_VINTED' AND pending_mail.source_event_id = substring(t.canonical_key FROM 7)
  WHERE t.current_state = 'SALE_RECORDED' AND t.state_updated_at < now() - interval '21 days'
    AND NOT EXISTS (SELECT 1 FROM hq_vinted_order_observations o WHERE o.transaction_id = t.vinted_transaction_id AND o.user_status = 'completed')
UNION ALL
 SELECT 'vinted-order:' || r.transaction_id, 'VINTED_' || r.verdict, r.first_seen_at, upper(r.kind),
    r.title, r.amount, r.transaction_id
   FROM hq_vinted_order_reconciliation r
  WHERE NOT r.canon_period
    AND r.verdict in ('NO_DEN', 'LEDGER_NOT_SOLD', 'PRICE_DIFF', 'PURCHASE_CANCELLED_DEN_ACTIVE', 'PURCHASE_NO_DEN',
                      'PURCHASE_NOT_DENIM', 'PURCHASE_NEEDS_DECISION')
UNION ALL
 SELECT 'vinted-order:' || o.transaction_id, 'VINTED_SALE_NOT_COMPLETED', o.order_date, 'SALE', o.title, o.amount, o.transaction_id
   FROM hq_vinted_order_observations o
  WHERE o.kind = 'sold' AND o.order_date >= timestamptz '2026-12-22 00:00:00 Europe/Warsaw'
    AND o.order_date < now() - interval '21 days'
    AND coalesce(o.user_status, '') not in ('completed', 'failed', 'canceled', 'cancelled', 'refunded')
UNION ALL
 SELECT 'ledger-sale:' || b.event_id::text, 'SOLD_WITHOUT_VINTED_ORDER', b.created_at, 'SALE',
    b.item_id || ' · ' || coalesce(b.name, ''), b.amount, NULL::text
   FROM hq_ledger_sold_backing b
  WHERE b.backing = 'NO_VINTED_ORDER'
UNION ALL
 SELECT 'listing:' || x.vinted_item_id || ':' || x.reason, 'LISTING_' || x.reason, x.state_since, 'LISTING',
    x.item_id || ' · ' || coalesce(x.name, ''), NULL::numeric, NULL::text
   FROM hq_vinted_listing_explanations x
  WHERE x.ledger_status = 'LISTED-BACKLOG' AND x.reason in ('DELETED', 'CLOSED_WITHOUT_ORDER', 'MARKED_SOLD_NO_ORDER')
    AND x.state_since < now() - interval '3 hours'
    AND NOT (x.reason = 'DELETED' AND EXISTS (
      SELECT 1 FROM hq_vinted_relist_jobs rj
       WHERE rj.old_vinted_item_id = x.vinted_item_id AND rj.state in ('RUNNING', 'DRAFT_READY', 'DONE', 'FAILED', 'NEEDS_CHECK', 'QUEUED')
         AND (rj.deleted_at IS NOT NULL OR rj.state = 'NEEDS_CHECK')))
UNION ALL
 SELECT 'listing:' || x.vinted_item_id || ':SOLD_BUT_VISIBLE', 'LISTING_SOLD_BUT_VISIBLE', s.created_at, 'LISTING',
    x.item_id || ' · ' || coalesce(x.name, ''), NULL::numeric, NULL::text
   FROM hq_vinted_listing_explanations x
   JOIN hq_ledger_sold_backing s ON s.item_id = x.item_id
  WHERE x.ledger_status = 'SOLD' AND x.reason = 'VISIBLE' AND s.created_at < now() - interval '3 hours'
UNION ALL
 SELECT 'wallet:' || to_char(w.mismatch_since at time zone 'UTC', 'YYYYMMDDHH24'), 'WALLET_ESCROW_MISMATCH', w.mismatch_since, 'WALLET',
    format('Saldo w drodze na Vinted %s zł, otwarte sprzedaże w HQ %s zł (%s zamówień)', w.escrow, w.expected_escrow, w.open_sale_orders),
    w.escrow - w.expected_escrow, NULL::text
   FROM hq_vinted_wallet_check w
  WHERE w.is_case
UNION ALL
 SELECT 'wallet:journal-' || j.id::text, 'WALLET_UNEXPLAINED', j.window_end, 'WALLET', j.note, j.amount, NULL::text
   FROM hq_vinted_wallet_journal j
  WHERE j.kind = 'UNEXPLAINED'
UNION ALL
 SELECT 'relist:' || rj.id::text || ':' || rj.attempts::text, 'RELIST_' || rj.state, coalesce(rj.finished_at, rj.started_at), 'LISTING',
    rj.item_id || ' · ' || coalesce(rj.preview->>'title', '') || coalesce(' · ' || rj.error, ''), NULL::numeric, rj.id::text
   FROM hq_vinted_relist_jobs rj
  WHERE (rj.state in ('FAILED', 'NEEDS_CHECK') AND (rj.deleted_at IS NOT NULL OR rj.state = 'NEEDS_CHECK'))
     OR (rj.state = 'DRAFT_READY' AND (rj.error IS NOT NULL OR rj.finished_at < now() - interval '24 hours'))
) cases
where not exists (select 1 from public.hq_vinted_case_decisions d where d.reference_id = cases.reference_id);
revoke all on public.hq_vinted_operations_exceptions from anon;
grant select on public.hq_vinted_operations_exceptions to authenticated, service_role;
