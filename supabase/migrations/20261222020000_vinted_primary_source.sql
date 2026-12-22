-- Vinted as the primary source of HQ transactions (owner decisions, 22.12.2026).
--
-- * Every hour the collector reads, through the owner's Gateway session, the
--   whole wardrobe (every listing with its state), sale and purchase orders,
--   transaction details and the wallet balance.
-- * Sales are booked when the Vinted order appears, by exact listing id.
-- * Purchases create a DEN only for Vinted jeans/trousers categories; capital is
--   what was paid: goods + buyer protection + shipping, split across a bundle in
--   proportion to listing prices. Everything else goes to Sprawy.
-- * HQ explains why a listing stopped being visible to buyers.
-- * Gmail is a failsafe: while the Vinted path is healthy it only keeps
--   evidence (state STANDBY) and never books or opens cases.
-- * Only orders from 22.12.2026 00:00 Warsaw are booked; the Ledger until the
--   end of 21.12.2026 is canon. Existing entries are never changed here.

-- ---------------------------------------------------------------- health
create table if not exists public.hq_vinted_primary_health (
  singleton boolean primary key default true check (singleton),
  orders_ok_at timestamptz,
  account_ok_at timestamptz,
  wallet_ok_at timestamptz,
  catalog_ok_at timestamptz,
  last_error text,
  last_error_at timestamptz,
  last_run jsonb,
  updated_at timestamptz not null default now()
);
insert into public.hq_vinted_primary_health (singleton) values (true) on conflict do nothing;
alter table public.hq_vinted_primary_health enable row level security;
drop policy if exists "hq owner primary health" on public.hq_vinted_primary_health;
create policy "hq owner primary health" on public.hq_vinted_primary_health for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_primary_health from anon, authenticated;
grant select on public.hq_vinted_primary_health to authenticated;
grant all on public.hq_vinted_primary_health to service_role;

create or replace function public.record_hq_vinted_primary_health(p jsonb)
returns void language plpgsql security definer set search_path = public as $$
begin
  update public.hq_vinted_primary_health set
    orders_ok_at  = case when (p->>'orders_ok')::boolean  then now() else orders_ok_at end,
    account_ok_at = case when (p->>'account_ok')::boolean then now() else account_ok_at end,
    wallet_ok_at  = case when (p->>'wallet_ok')::boolean  then now() else wallet_ok_at end,
    catalog_ok_at = case when (p->>'catalog_ok')::boolean then now() else catalog_ok_at end,
    last_error    = case when nullif(p->>'error', '') is not null then left(p->>'error', 500) else last_error end,
    last_error_at = case when nullif(p->>'error', '') is not null then now() else last_error_at end,
    last_run = p, updated_at = now()
  where singleton;
end $$;
revoke all on function public.record_hq_vinted_primary_health(jsonb) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_primary_health(jsonb) to service_role;

-- Healthy = sale/purchase orders were read in the last 3 hours (hourly cadence).
create or replace function public.hq_vinted_primary_healthy()
returns boolean language sql stable security definer set search_path = public as $$
  select coalesce((select orders_ok_at > now() - interval '3 hours' from public.hq_vinted_primary_health where singleton), false)
$$;
revoke all on function public.hq_vinted_primary_healthy() from public, anon;
grant execute on function public.hq_vinted_primary_healthy() to authenticated, service_role;

-- ---------------------------------------------------------------- catalog
create table if not exists public.hq_vinted_catalog (
  catalog_id bigint primary key,
  path text not null,
  garment_type text,           -- JEANS / TROUSERS / null
  refreshed_at timestamptz not null default now()
);
alter table public.hq_vinted_catalog enable row level security;
drop policy if exists "hq owner catalog" on public.hq_vinted_catalog;
create policy "hq owner catalog" on public.hq_vinted_catalog for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_catalog from anon, authenticated;
grant select on public.hq_vinted_catalog to authenticated;
grant all on public.hq_vinted_catalog to service_role;

-- ---------------------------------------------------------------- order details
alter table public.hq_vinted_order_observations add column if not exists detail jsonb;
alter table public.hq_vinted_order_observations add column if not exists detail_fetched_at timestamptz;

create or replace function public.record_hq_vinted_order_details(p jsonb)
returns integer language plpgsql security definer set search_path = public as $$
declare n integer;
begin
  update public.hq_vinted_order_observations o
     set detail = r.detail, detail_fetched_at = now(),
         item_ids = coalesce(o.item_ids, r.item_ids)
    from jsonb_to_recordset(coalesce(p, '[]'::jsonb)) as r(transaction_id text, detail jsonb, item_ids text[])
   where o.transaction_id = r.transaction_id and r.detail is not null;
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.record_hq_vinted_order_details(jsonb) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_order_details(jsonb) to service_role;

-- Split an amount in grosze across weights; the remainder goes to the largest shares first.
create or replace function public.hq_split_amount(p_total numeric, p_weights numeric[])
returns numeric[] language plpgsql immutable set search_path = public as $$
declare
  total_g bigint := round(p_total * 100); w_sum numeric := 0; n int := coalesce(array_length(p_weights, 1), 0);
  base bigint[] := '{}'; rest bigint; i int; order_idx int[];
begin
  if n = 0 then return '{}'; end if;
  for i in 1..n loop w_sum := w_sum + greatest(coalesce(p_weights[i], 0), 0); end loop;
  if w_sum <= 0 then
    for i in 1..n loop p_weights[i] := 1; end loop; w_sum := n;
  end if;
  for i in 1..n loop base := base || floor(total_g * greatest(coalesce(p_weights[i], 0), 0) / w_sum)::bigint; end loop;
  rest := total_g - (select sum(x) from unnest(base) x);
  select array_agg(idx order by w desc, idx) into order_idx
    from unnest(p_weights) with ordinality as t(w, idx);
  i := 1;
  while rest > 0 loop
    base[order_idx[((i - 1) % n) + 1]] := base[order_idx[((i - 1) % n) + 1]] + 1;
    rest := rest - 1; i := i + 1;
  end loop;
  return (select array_agg(x::numeric / 100 order by ord) from unnest(base) with ordinality as t(x, ord));
end $$;
grant execute on function public.hq_split_amount(numeric, numeric[]) to service_role, authenticated;

-- ---------------------------------------------------------------- listing states
create table if not exists public.hq_vinted_listing_states (
  vinted_item_id text primary key,
  state text not null check (state in ('ACTIVE', 'RESERVED', 'HIDDEN', 'DRAFT', 'UNDER_REVIEW', 'CLOSED', 'ABSENT')),
  title text,
  price_pln numeric,
  flags jsonb,
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz,
  state_since timestamptz not null default now(),
  absent_since timestamptz,
  updated_at timestamptz not null default now()
);
alter table public.hq_vinted_listing_states enable row level security;
drop policy if exists "hq owner listing states" on public.hq_vinted_listing_states;
create policy "hq owner listing states" on public.hq_vinted_listing_states for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_listing_states from anon, authenticated;
grant select on public.hq_vinted_listing_states to authenticated;
grant all on public.hq_vinted_listing_states to service_role;

-- One complete read of the owner's wardrobe. A listing missing from a complete
-- read is ABSENT (removed from the account); a partial read is never recorded.
create or replace function public.record_hq_vinted_listing_states(p jsonb, p_read_at timestamptz)
returns jsonb language plpgsql security definer set search_path = public as $$
declare seen integer; absent integer;
begin
  if jsonb_typeof(p) <> 'array' or jsonb_array_length(p) = 0 then
    raise exception 'A complete wardrobe read with at least one listing is required';
  end if;
  insert into public.hq_vinted_listing_states as s (vinted_item_id, state, title, price_pln, flags, last_seen_at, state_since, updated_at)
  select r.vinted_item_id, r.state, r.title, r.price_pln, r.flags, p_read_at, p_read_at, now()
    from jsonb_to_recordset(coalesce(p, '[]'::jsonb)) as r(vinted_item_id text, state text, title text, price_pln numeric, flags jsonb)
   where nullif(r.vinted_item_id, '') is not null
  on conflict (vinted_item_id) do update set
    state_since = case when s.state is distinct from excluded.state then p_read_at else s.state_since end,
    state = excluded.state, title = coalesce(excluded.title, s.title), price_pln = coalesce(excluded.price_pln, s.price_pln),
    flags = excluded.flags, last_seen_at = p_read_at, absent_since = null, updated_at = now();
  get diagnostics seen = row_count;
  update public.hq_vinted_listing_states s
     set state = 'ABSENT', state_since = p_read_at, absent_since = p_read_at, updated_at = now()
   where s.state <> 'ABSENT'
     and not exists (select 1 from jsonb_array_elements(coalesce(p, '[]'::jsonb)) e where e->>'vinted_item_id' = s.vinted_item_id);
  get diagnostics absent = row_count;
  return jsonb_build_object('seen', seen, 'newly_absent', absent);
end $$;
revoke all on function public.record_hq_vinted_listing_states(jsonb, timestamptz) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_listing_states(jsonb, timestamptz) to service_role;

-- ---------------------------------------------------------------- wallet
create table if not exists public.hq_vinted_wallet_snapshots (
  captured_at timestamptz primary key default now(),
  available numeric,
  escrow numeric,
  currency text,
  expected_escrow numeric,     -- open sale orders at capture time
  open_sale_orders integer
);
alter table public.hq_vinted_wallet_snapshots enable row level security;
drop policy if exists "hq owner wallet" on public.hq_vinted_wallet_snapshots;
create policy "hq owner wallet" on public.hq_vinted_wallet_snapshots for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_wallet_snapshots from anon, authenticated;
grant select on public.hq_vinted_wallet_snapshots to authenticated;
grant all on public.hq_vinted_wallet_snapshots to service_role;

create or replace function public.record_hq_vinted_wallet_snapshot(p jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
declare exp numeric; open_n integer;
begin
  select coalesce(sum(amount), 0), count(*) into exp, open_n
    from public.hq_vinted_order_observations
   where kind = 'sold' and coalesce(user_status, '') not in ('completed', 'failed', 'canceled', 'cancelled', 'refunded');
  insert into public.hq_vinted_wallet_snapshots (available, escrow, currency, expected_escrow, open_sale_orders)
  values (nullif(p->>'available', '')::numeric, nullif(p->>'escrow', '')::numeric, p->>'currency', exp, open_n);
  delete from public.hq_vinted_wallet_snapshots where captured_at < now() - interval '90 days';
  return jsonb_build_object('expected_escrow', exp, 'open_sale_orders', open_n);
end $$;
revoke all on function public.record_hq_vinted_wallet_snapshot(jsonb) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_wallet_snapshot(jsonb) to service_role;

-- A mismatch is a case only when it persisted for 26 hours (covers the nightly
-- full order refresh, which updates statuses of older orders).
create or replace view public.hq_vinted_wallet_check
with (security_invoker = true) as
with s as (
  select *, abs(coalesce(escrow, 0) - coalesce(expected_escrow, 0)) > 0.5 as mismatch
  from public.hq_vinted_wallet_snapshots
), latest as (select * from s order by captured_at desc limit 1),
streak as (
  select min(s.captured_at) as since from s
  where s.captured_at > coalesce((select max(captured_at) from s where not mismatch), '-infinity')
)
select l.captured_at, l.available, l.escrow, l.expected_escrow, l.open_sale_orders, l.mismatch,
  case when l.mismatch then (select since from streak) end as mismatch_since,
  (l.mismatch and (select since from streak) < now() - interval '26 hours') as is_case
from latest l;
revoke all on public.hq_vinted_wallet_check from anon, authenticated;
grant select on public.hq_vinted_wallet_check to authenticated, service_role;

-- ---------------------------------------------------------------- owner case decisions
create table if not exists public.hq_vinted_case_decisions (
  reference_id text primary key,
  exception_type text,
  note text not null,
  decided_at timestamptz not null default now(),
  decided_by uuid
);
alter table public.hq_vinted_case_decisions enable row level security;
drop policy if exists "hq owner case decisions" on public.hq_vinted_case_decisions;
create policy "hq owner case decisions" on public.hq_vinted_case_decisions for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_case_decisions from anon, authenticated;
grant select on public.hq_vinted_case_decisions to authenticated;
grant all on public.hq_vinted_case_decisions to service_role;

-- The owner closes a case with a written note. It never changes the Ledger;
-- a Ledger correction is a separate action in Akcje.
create or replace function public.resolve_hq_vinted_case_owner(p jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
declare ref text := nullif(btrim(p->>'reference_id'), ''); note text := nullif(btrim(p->>'note'), '');
begin
  if not public.is_hq_owner() then raise exception 'HQ owner access required'; end if;
  if ref is null or ref !~ '^(vinted-order|ledger-sale|listing|wallet):' then raise exception 'Unknown case reference'; end if;
  if note is null then raise exception 'Closing a case requires a written note'; end if;
  insert into public.hq_vinted_case_decisions (reference_id, exception_type, note, decided_by)
  values (ref, nullif(p->>'exception_type', ''), note, auth.uid())
  on conflict (reference_id) do update set note = excluded.note, decided_at = now(), decided_by = excluded.decided_by;
  return jsonb_build_object('reference_id', ref, 'closed', true);
end $$;
revoke all on function public.resolve_hq_vinted_case_owner(jsonb) from public, anon;
grant execute on function public.resolve_hq_vinted_case_owner(jsonb) to authenticated;

-- ---------------------------------------------------------------- bookings
create or replace function public.apply_hq_vinted_order_bookings(p_dry_run boolean default false)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  cutoff constant timestamptz := timestamptz '2026-12-22 00:00:00 Europe/Warsaw';
  r record; den record; x text; i int; n int;
  prices numeric[]; shares numeric[]; amt numeric; event_id bigint;
  items jsonb; denim jsonb; goods numeric; protection numeric; shipping numeric;
  g_sh numeric[]; p_sh numeric[]; s_sh numeric[]; all_known boolean; new_id text; den_ids jsonb; titles jsonb;
  planned jsonb := '[]'::jsonb; sales_booked int := 0; purchases_booked int := 0;
begin
  perform pg_advisory_xact_lock(hashtext('hq-gmail-intake'));

  -- Sales: when the order appears; exact listing id; one SALE per DEN.
  for r in select * from public.hq_vinted_order_observations o
            where o.kind = 'sold' and o.order_date >= cutoff and o.item_ids is not null
              and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')
            order by o.order_date loop
    n := array_length(r.item_ids, 1);
    prices := '{}';
    if n > 1 then
      select array_agg((select (e->'price'->>'amount')::numeric from jsonb_array_elements(coalesce(r.detail->'items', '[]')) e
                          where e->>'id' = it) order by ord)
        into prices from unnest(r.item_ids) with ordinality as t(it, ord);
      if exists (select 1 from unnest(prices) v where v is null) then continue; end if;  -- case: bundle split unknown
      shares := public.hq_split_amount(r.amount, prices);
    end if;
    for i in 1..n loop
      x := r.item_ids[i];
      select * into den from public.hq_ledger_items l where l.vinted_item_id = x and l.ledger_status <> 'VOIDED' limit 1;
      if not found or den.ledger_status <> 'LISTED-BACKLOG' then continue; end if;
      amt := case when n = 1 then r.amount else shares[i] end;
      if amt is null then continue; end if;
      planned := planned || jsonb_build_object('action', 'SALE', 'item_id', den.item_id, 'transaction_id', r.transaction_id, 'amount', amt);
      if not p_dry_run then
        event_id := public.apply_hq_ledger_action(jsonb_build_object(
          'action_type', 'SALE', 'item_id', den.item_id, 'amount', amt, 'source', 'VINTED',
          'occurred_on', (r.order_date at time zone 'Europe/Warsaw')::date,
          'external_key', 'vinted-sale-' || r.transaction_id || '-' || x,
          'note', format('Zamówienie Vinted %s (%s)%s', r.transaction_id, coalesce(r.user_status, '?'),
                         case when n > 1 then format(' · paczka %s szt., część proporcjonalna do ceny', n) else '' end)));
        sales_booked := sales_booked + 1;
      end if;
    end loop;
  end loop;

  -- Purchases: DEN only for jeans/trousers by Vinted category; capital = what was paid.
  for r in select * from public.hq_vinted_order_observations o
            where o.kind = 'purchased' and o.order_date >= cutoff and o.detail is not null
              and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')
              and not exists (select 1 from public.hq_ledger_events e where e.external_key like 'vinted-purchase-' || o.transaction_id || '-%')
              and not exists (select 1 from public.hq_external_events e where e.vinted_transaction_id = o.transaction_id and e.matched_item_id is not null)
              and not exists (select 1 from public.hq_vinted_case_decisions d where d.reference_id = 'vinted-order:' || o.transaction_id)
            order by o.order_date loop
    items := coalesce(r.detail->'items', '[]');
    n := jsonb_array_length(items);
    if n = 0 or r.amount is null then continue; end if;                          -- case: needs decision
    select bool_and(c.catalog_id is not null and (e->'price'->>'amount') is not null) into all_known
      from jsonb_array_elements(items) e left join public.hq_vinted_catalog c on c.catalog_id = (e->>'catalog_id')::bigint;
    if not all_known then continue; end if;                                       -- case: needs decision
    select coalesce(jsonb_agg(e order by ord), '[]') into denim
      from jsonb_array_elements(items) with ordinality as t(e, ord)
      join public.hq_vinted_catalog c on c.catalog_id = (e->>'catalog_id')::bigint
     where c.garment_type in ('JEANS', 'TROUSERS');
    if jsonb_array_length(denim) = 0 then continue; end if;                       -- case: not denim
    protection := coalesce((r.detail->>'service_fee')::numeric, 0);
    goods := coalesce((r.detail->>'total_without_tax')::numeric - protection, (r.detail->>'offer_price')::numeric);
    if goods is null then continue; end if;
    shipping := greatest(r.amount - goods - protection, 0);
    select array_agg((e->'price'->>'amount')::numeric order by ord) into prices from jsonb_array_elements(items) with ordinality as t(e, ord);
    g_sh := public.hq_split_amount(goods, prices);
    p_sh := public.hq_split_amount(protection, prices);
    s_sh := public.hq_split_amount(shipping, prices);
    den_ids := '[]'; titles := '[]';
    for i in 1..n loop
      if not exists (select 1 from jsonb_array_elements(denim) d where d->>'id' = items->(i - 1)->>'id') then continue; end if;
      select 'DEN-' || lpad((coalesce(max((substring(item_id from '^DEN-([0-9]+)$'))::integer), 0) + 1)::text, 3, '0') into new_id from public.hq_ledger_items;
      planned := planned || jsonb_build_object('action', 'PURCHASE', 'item_id', new_id, 'transaction_id', r.transaction_id,
                                               'title', items->(i - 1)->>'title', 'capital', g_sh[i] + p_sh[i] + s_sh[i]);
      if not p_dry_run then
        event_id := public.apply_hq_ledger_action(jsonb_build_object(
          'action_type', 'PURCHASE', 'item_id', new_id, 'name', items->(i - 1)->>'title',
          'sourcing_type', case when n > 1 then 'Vinted purchase bundle' else 'Vinted purchase' end,
          'purchase_cost', g_sh[i] + p_sh[i], 'delivery_cost', s_sh[i], 'total_capital', g_sh[i] + p_sh[i] + s_sh[i],
          'occurred_on', (r.order_date at time zone 'Europe/Warsaw')::date, 'source', 'VINTED',
          'external_key', 'vinted-purchase-' || r.transaction_id || '-' || (items->(i - 1)->>'id'),
          'note', format('Zamówienie Vinted %s: cena %s + ochrona kupującego %s + wysyłka %s zł%s', r.transaction_id,
                         g_sh[i], p_sh[i], s_sh[i], case when n > 1 then format(' (paczka %s szt., podział proporcjonalny do cen)', n) else '' end)));
        purchases_booked := purchases_booked + 1;
      end if;
      den_ids := den_ids || to_jsonb(new_id); titles := titles || to_jsonb(items->(i - 1)->>'title');
    end loop;
    if not p_dry_run and jsonb_array_length(denim) = n then
      insert into public.hq_purchase_photo_ingest_jobs (source_event_id, vinted_transaction_id, occurred_on, paid_amount, receipt_title, bundle_titles, den_item_ids)
      values ('vinted-' || r.transaction_id, r.transaction_id, (r.order_date at time zone 'Europe/Warsaw')::date, r.amount,
              coalesce(r.title, items->0->>'title'), case when n > 1 then titles else '[]'::jsonb end, den_ids)
      on conflict (source_event_id) do nothing;
    end if;
  end loop;

  return jsonb_build_object('dry_run', p_dry_run, 'sales_booked', sales_booked, 'purchases_booked', purchases_booked, 'planned', planned);
end $$;
revoke all on function public.apply_hq_vinted_order_bookings(boolean) from public, anon, authenticated;
grant execute on function public.apply_hq_vinted_order_bookings(boolean) to service_role;

-- ---------------------------------------------------------------- reconciliation (purchases linked both ways)
create or replace view public.hq_vinted_order_reconciliation
with (security_invoker = true) as
with links as (
  select o.*,
    case when o.kind = 'sold' then (
      select array_agg(distinct l.item_id) from public.hq_ledger_items l
      where l.vinted_item_id = any(o.item_ids)
         or l.item_id in (select c.item_id from public.hq_vinted_relist_candidates c
                          where c.old_vinted_item_id = any(o.item_ids) or c.new_vinted_item_id = any(o.item_ids))
    ) else (
      select array_agg(distinct d) from (
        select e.matched_item_id d from public.hq_external_events e
         where e.vinted_transaction_id = o.transaction_id and e.matched_item_id is not null
        union
        select le.item_id from public.hq_ledger_events le where le.external_key like 'vinted-purchase-' || o.transaction_id || '-%'
      ) q
    ) end as den_item_ids,
    exists (select 1 from public.hq_rec_vinted_items r where r.vinted_item_id = any(o.item_ids)) as is_rec,
    case when o.kind = 'purchased' and o.detail is not null then (
      select case
        when jsonb_array_length(coalesce(o.detail->'items', '[]')) = 0 then 'UNKNOWN'
        when bool_or(c.catalog_id is null) then 'UNKNOWN'
        when bool_or(c.garment_type in ('JEANS', 'TROUSERS')) then 'DENIM'
        else 'NOT_DENIM' end
      from jsonb_array_elements(coalesce(o.detail->'items', '[]')) e
      left join public.hq_vinted_catalog c on c.catalog_id = (e->>'catalog_id')::bigint
    ) end as purchase_category
  from public.hq_vinted_order_observations o
), joined as (
  select k.*,
    (select array_agg(distinct l.ledger_status) from public.hq_ledger_items l where l.item_id = any(k.den_item_ids)) as ledger_states,
    (select sum(coalesce(l.sale_price_arbitrage, l.sale_price_recycled)) from public.hq_ledger_items l
      where l.item_id = any(k.den_item_ids)) as ledger_sale_total
  from links k
)
select transaction_id, kind, order_date, user_status, title, amount, currency, item_ids, den_item_ids, ledger_states,
  ledger_sale_total, first_seen_at, observed_at,
  case
    when kind = 'sold' then case
      when user_status in ('failed', 'canceled', 'cancelled', 'refunded') then 'CANCELLED'
      when item_ids is null then 'UNRESOLVED'
      when den_item_ids is null and is_rec then 'REC'
      when den_item_ids is null and coalesce(out_of_scope, false) then 'OUT_OF_SCOPE'
      when den_item_ids is null then 'NO_DEN'
      when ledger_states <> array['SOLD'] and (user_status = 'completed' or order_date < now() - interval '3 days')
        then 'LEDGER_NOT_SOLD'
      when ledger_states = array['SOLD'] and ledger_sale_total is not null and amount is not null
        and abs(ledger_sale_total - amount) > 0.5 then 'PRICE_DIFF'
      else 'MATCHED' end
    else case
      when user_status in ('failed', 'canceled', 'cancelled', 'refunded') then
        case when den_item_ids is null or ledger_states = array['VOIDED'] then 'CANCELLED' else 'PURCHASE_CANCELLED_DEN_ACTIVE' end
      when den_item_ids is not null and ledger_states = array['VOIDED'] then 'VOIDED'
      when den_item_ids is not null then 'MATCHED'
      when purchase_category = 'NOT_DENIM' then 'PURCHASE_NOT_DENIM'
      when purchase_category = 'UNKNOWN' then 'PURCHASE_NEEDS_DECISION'
      when user_status = 'completed' or order_date < now() - interval '2 hours' then 'PURCHASE_NO_DEN'
      else 'PURCHASE_PENDING' end
  end as verdict,
  coalesce(order_date < timestamptz '2026-12-22 00:00:00 Europe/Warsaw', false) as canon_period,
  coalesce(out_of_scope, false) as out_of_scope,
  purchase_category
from joined;
revoke all on public.hq_vinted_order_reconciliation from anon, authenticated;
grant select on public.hq_vinted_order_reconciliation to authenticated, service_role;

-- ---------------------------------------------------------------- why a listing is not visible
create or replace view public.hq_vinted_listing_explanations
with (security_invoker = true) as
select l.item_id, l.name, l.ledger_status, l.vinted_item_id, s.state, s.state_since, s.absent_since, s.last_seen_at,
  (select array_agg(o.transaction_id) from public.hq_vinted_order_observations o
    where o.kind = 'sold' and l.vinted_item_id = any(o.item_ids)
      and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')) as sale_orders,
  case
    when s.vinted_item_id is null then 'NOT_YET_SEEN'
    when exists (select 1 from public.hq_vinted_order_observations o
                  where o.kind = 'sold' and l.vinted_item_id = any(o.item_ids)
                    and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')) then 'SOLD'
    when s.state in ('ACTIVE', 'RESERVED') then 'VISIBLE'
    when s.state = 'HIDDEN' then 'HIDDEN'
    when s.state = 'DRAFT' then 'DRAFT'
    when s.state = 'UNDER_REVIEW' then 'UNDER_REVIEW'
    when s.state = 'ABSENT' and exists (select 1 from public.hq_vinted_relist_candidates c
                                         where c.old_vinted_item_id = l.vinted_item_id) then 'RELISTED'
    when s.state = 'ABSENT' then 'DELETED'
    when s.state = 'CLOSED' then 'CLOSED_WITHOUT_ORDER'
  end as reason
from public.hq_ledger_items l
left join public.hq_vinted_listing_states s on s.vinted_item_id = l.vinted_item_id
where l.vinted_item_id is not null and l.ledger_status in ('LISTED-BACKLOG', 'UNLISTED-BACKLOG', 'SOLD');
revoke all on public.hq_vinted_listing_explanations from anon, authenticated;
grant select on public.hq_vinted_listing_explanations to authenticated, service_role;

-- ---------------------------------------------------------------- Gmail as failsafe
alter table public.hq_external_events drop constraint if exists hq_external_events_state_check;
alter table public.hq_external_events add constraint hq_external_events_state_check
  check (state = any (array['NEEDS_REVIEW', 'AUTO_APPLIED', 'AUTO_DISMISSED', 'MANUAL_RESOLVED', 'STANDBY']));

do $$
begin
  if not exists (select 1 from pg_proc where proname = 'apply_hq_gmail_intake_failover') then
    alter function public.apply_hq_gmail_intake(jsonb) rename to apply_hq_gmail_intake_failover;
  end if;
end $$;
revoke all on function public.apply_hq_gmail_intake_failover(jsonb) from public, anon, authenticated;
grant execute on function public.apply_hq_gmail_intake_failover(jsonb) to service_role;

create or replace function public.apply_hq_gmail_intake(p jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  source_id text := p->>'source_event_id'; tid text := nullif(p->>'vinted_transaction_id', '');
  existing text; reason text;
begin
  if coalesce(source_id, '') = '' then raise exception 'Gmail source_event_id is required'; end if;
  select state into existing from public.hq_external_events where source = 'GMAIL_VINTED' and source_event_id = source_id;
  if found then
    if existing = 'STANDBY' then
      return jsonb_build_object('duplicate', true, 'state', 'STANDBY');
    end if;
    return public.apply_hq_gmail_intake_failover(p);
  end if;
  if public.hq_vinted_primary_healthy() then
    reason := 'Vinted primary source healthy';
  elsif tid is not null and exists (select 1 from public.hq_ledger_events e
                                     where e.external_key like 'vinted-sale-' || tid || '-%' or e.external_key like 'vinted-purchase-' || tid || '-%') then
    reason := 'Already booked from the Vinted order';
  elsif (p->>'event_type') = 'SALE_PENDING' and (p->>'state') = 'AUTO_APPLIED'
        and exists (select 1 from public.hq_ledger_items where item_id = nullif(p->>'matched_item_id', '') and ledger_status = 'SOLD') then
    reason := 'DEN already SOLD';
  end if;
  if reason is not null then
    insert into public.hq_external_events (source, source_event_id, vinted_transaction_id, event_type, state, occurred_at, item_title, amount, evidence)
    values ('GMAIL_VINTED', source_id, tid, p->>'event_type', 'STANDBY', nullif(p->>'occurred_on', '')::date,
            nullif(p->>'item_title', ''), nullif(p->>'amount', '')::numeric,
            coalesce(p->'evidence', '{}'::jsonb) || jsonb_build_object('standby_reason', reason, 'parsed_state', p->>'state'));
    return jsonb_build_object('duplicate', false, 'state', 'STANDBY', 'reason', reason);
  end if;
  return public.apply_hq_gmail_intake_failover(p);
end $$;
revoke all on function public.apply_hq_gmail_intake(jsonb) from public, anon, authenticated;
grant execute on function public.apply_hq_gmail_intake(jsonb) to service_role;

-- ---------------------------------------------------------------- Sprawy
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
  WHERE x.ledger_status = 'LISTED-BACKLOG' AND x.reason in ('DELETED', 'CLOSED_WITHOUT_ORDER')
    AND x.state_since < now() - interval '3 hours'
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
) cases
where not exists (select 1 from public.hq_vinted_case_decisions d where d.reference_id = cases.reference_id);
revoke all on public.hq_vinted_operations_exceptions from anon;
grant select on public.hq_vinted_operations_exceptions to authenticated, service_role;
