-- Vinted wallet journal reconstructed without wallet history (22.12.2026).
--
-- Vinted shows wallet history only after the owner's strong authentication, so
-- HQ never reads it. Instead every change of the balance between two hourly
-- snapshots is explained with orders HQ already reads:
--   escrow + new sale orders       -> SALE_PENDING
--   escrow -> available            -> SALE_RELEASED (orders completed)
--   available - one/all purchases of the window, exact amount -> PURCHASE_FROM_BALANCE
--   available + cancelled purchase, exact amount            -> PURCHASE_REFUND
--   available - with no purchase in the window              -> WITHDRAWAL (to the bank)
--   anything else                                           -> UNEXPLAINED (Sprawy)
-- HQ never guesses: an ambiguous change is UNEXPLAINED. The journal is cash
-- information; it never writes the Ledger.

alter table public.hq_vinted_order_observations add column if not exists status_changed_at timestamptz;

create or replace function public.record_hq_vinted_order_observations(p jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare n integer;
begin
  insert into public.hq_vinted_order_observations as o
    (transaction_id, kind, order_date, user_status, title, amount, currency, item_ids, resolve_attempts, out_of_scope, status_changed_at)
  select r.transaction_id, r.kind, r.order_date, r.user_status, r.title, r.amount, r.currency,
         case when coalesce(array_length(r.item_ids, 1), 0) > 0 then r.item_ids end,
         coalesce(r.resolve_attempts, 0), r.out_of_scope, now()
  from jsonb_to_recordset(coalesce(p, '[]'::jsonb)) as r(transaction_id text, kind text, order_date timestamptz,
       user_status text, title text, amount numeric, currency text, item_ids text[], resolve_attempts integer, out_of_scope boolean)
  where nullif(r.transaction_id, '') is not null and r.kind in ('sold', 'purchased')
  on conflict (transaction_id) do update set
    order_date = excluded.order_date,
    status_changed_at = case when o.user_status is distinct from excluded.user_status then now() else o.status_changed_at end,
    user_status = excluded.user_status,
    title = coalesce(excluded.title, o.title),
    amount = coalesce(excluded.amount, o.amount),
    currency = coalesce(excluded.currency, o.currency),
    item_ids = coalesce(excluded.item_ids, o.item_ids),
    resolve_attempts = greatest(o.resolve_attempts, excluded.resolve_attempts),
    out_of_scope = coalesce(excluded.out_of_scope, o.out_of_scope),
    observed_at = now();
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.record_hq_vinted_order_observations(jsonb) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_order_observations(jsonb) to service_role;

create table if not exists public.hq_vinted_wallet_journal (
  id bigint generated always as identity primary key,
  window_start timestamptz not null,
  window_end timestamptz not null,
  kind text not null check (kind in ('SALE_PENDING', 'SALE_RELEASED', 'SALE_CANCELLED', 'PURCHASE_FROM_BALANCE',
                                     'PURCHASE_REFUND', 'WITHDRAWAL', 'UNEXPLAINED')),
  amount numeric not null,                 -- signed change of the balance it affects
  balance text not null check (balance in ('AVAILABLE', 'ESCROW')),
  transaction_ids text[],
  note text,
  created_at timestamptz not null default now(),
  unique (window_end, kind, balance)
);
alter table public.hq_vinted_wallet_journal enable row level security;
drop policy if exists "hq owner wallet journal" on public.hq_vinted_wallet_journal;
create policy "hq owner wallet journal" on public.hq_vinted_wallet_journal for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_wallet_journal from anon, authenticated;
grant select on public.hq_vinted_wallet_journal to authenticated;
grant all on public.hq_vinted_wallet_journal to service_role;

create or replace function public.explain_hq_vinted_wallet_window(p_start timestamptz, p_end timestamptz)
returns integer language plpgsql security definer set search_path = public as $$
declare
  prev record; cur record; d_esc numeric; d_av numeric;
  new_sales numeric; new_sale_ids text[]; cancelled numeric; cancelled_ids text[];
  completed numeric; completed_ids text[]; released numeric; residual numeric;
  buy_ids text[]; buy_sum numeric; one_id text; refund_id text; n integer := 0;
begin
  select * into prev from public.hq_vinted_wallet_snapshots where captured_at = p_start;
  select * into cur from public.hq_vinted_wallet_snapshots where captured_at = p_end;
  if prev.captured_at is null or cur.captured_at is null or prev.available is null or cur.available is null
     or prev.escrow is null or cur.escrow is null then
    return 0;
  end if;
  d_esc := cur.escrow - prev.escrow;
  d_av := cur.available - prev.available;

  select coalesce(sum(amount), 0), array_agg(transaction_id) into new_sales, new_sale_ids
    from public.hq_vinted_order_observations
   where kind = 'sold' and first_seen_at > p_start and first_seen_at <= p_end
     and coalesce(user_status, '') not in ('completed', 'failed', 'canceled', 'cancelled', 'refunded');
  select coalesce(sum(amount), 0), array_agg(transaction_id) into cancelled, cancelled_ids
    from public.hq_vinted_order_observations
   where kind = 'sold' and status_changed_at > p_start and status_changed_at <= p_end
     and first_seen_at <= p_start and user_status in ('failed', 'canceled', 'cancelled', 'refunded');
  select coalesce(sum(amount), 0), array_agg(transaction_id) into completed, completed_ids
    from public.hq_vinted_order_observations
   where kind = 'sold' and status_changed_at > p_start and status_changed_at <= p_end
     and first_seen_at <= p_start and user_status = 'completed';

  -- Escrow: new sales in, cancellations out, the rest moved to available.
  released := new_sales - cancelled - d_esc;
  if new_sales <> 0 then
    insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
    values (p_start, p_end, 'SALE_PENDING', new_sales, 'ESCROW', new_sale_ids, 'Nowe zamówienia sprzedaży: pieniądze w drodze')
    on conflict do nothing; n := n + 1;
  end if;
  if cancelled <> 0 then
    insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
    values (p_start, p_end, 'SALE_CANCELLED', -cancelled, 'ESCROW', cancelled_ids, 'Anulowane zamówienia sprzedaży')
    on conflict do nothing; n := n + 1;
  end if;
  if abs(released) > 0.005 then
    insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
    values (p_start, p_end, case when released > 0 then 'SALE_RELEASED' else 'UNEXPLAINED' end,
            case when released > 0 then released else -released end, case when released > 0 then 'AVAILABLE' else 'ESCROW' end,
            case when abs(completed - released) <= 0.02 then completed_ids end,
            case when released <= 0 then 'Saldo w drodze wzrosło bez nowego zamówienia sprzedaży'
                 when abs(completed - released) <= 0.02 then 'Zakończone zamówienia: pieniądze dostępne'
                 else format('Uwolnione %s zł; zakończone zamówienia w tym oknie: %s zł (status starszych zamówień uzupełni przegląd nocny)', released, completed) end)
    on conflict do nothing; n := n + 1;
  end if;

  -- Available: after releases, the rest is purchases from balance, refunds or withdrawals.
  residual := d_av - greatest(released, 0);
  if residual < -0.005 then
    select array_agg(transaction_id), coalesce(sum(amount), 0) into buy_ids, buy_sum
      from public.hq_vinted_order_observations
     where kind = 'purchased' and first_seen_at > p_start and first_seen_at <= p_end
       and coalesce(user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded');
    select transaction_id into one_id from public.hq_vinted_order_observations
     where kind = 'purchased' and first_seen_at > p_start and first_seen_at <= p_end
       and abs(amount + residual) <= 0.02
       and coalesce(user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')
     limit 1;
    if one_id is not null then
      insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
      values (p_start, p_end, 'PURCHASE_FROM_BALANCE', residual, 'AVAILABLE', array[one_id], 'Zakup opłacony z salda Vinted')
      on conflict do nothing;
    elsif buy_ids is not null and abs(buy_sum + residual) <= 0.02 then
      insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
      values (p_start, p_end, 'PURCHASE_FROM_BALANCE', residual, 'AVAILABLE', buy_ids, 'Zakupy opłacone z salda Vinted')
      on conflict do nothing;
    elsif buy_ids is null then
      insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, note)
      values (p_start, p_end, 'WITHDRAWAL', residual, 'AVAILABLE', 'Wypłata z portfela Vinted na konto bankowe')
      on conflict do nothing;
    else
      insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
      values (p_start, p_end, 'UNEXPLAINED', residual, 'AVAILABLE', buy_ids,
              format('Saldo dostępne spadło o %s zł; zakupy w tym oknie (%s zł) nie pasują kwotą — wypłata i zakup naraz albo coś innego', -residual, buy_sum))
      on conflict do nothing;
    end if;
    n := n + 1;
  elsif residual > 0.005 then
    select transaction_id into refund_id from public.hq_vinted_order_observations
     where kind = 'purchased' and status_changed_at > p_start and status_changed_at <= p_end
       and user_status in ('failed', 'canceled', 'cancelled', 'refunded') and abs(amount - residual) <= 0.02
     limit 1;
    insert into public.hq_vinted_wallet_journal (window_start, window_end, kind, amount, balance, transaction_ids, note)
    values (p_start, p_end, case when refund_id is not null then 'PURCHASE_REFUND' else 'UNEXPLAINED' end, residual, 'AVAILABLE',
            case when refund_id is not null then array[refund_id] end,
            case when refund_id is not null then 'Zwrot za anulowany zakup' else format('Saldo dostępne wzrosło o %s zł bez zakończonej sprzedaży ani zwrotu', residual) end)
    on conflict do nothing;
    n := n + 1;
  end if;
  return n;
end $$;
revoke all on function public.explain_hq_vinted_wallet_window(timestamptz, timestamptz) from public, anon, authenticated;
grant execute on function public.explain_hq_vinted_wallet_window(timestamptz, timestamptz) to service_role;

create or replace function public.record_hq_vinted_wallet_snapshot(p jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
declare exp numeric; open_n integer; prev_at timestamptz; new_at timestamptz; explained integer := 0;
begin
  select coalesce(sum(amount), 0), count(*) into exp, open_n
    from public.hq_vinted_order_observations
   where kind = 'sold' and coalesce(user_status, '') not in ('completed', 'failed', 'canceled', 'cancelled', 'refunded');
  select max(captured_at) into prev_at from public.hq_vinted_wallet_snapshots;
  insert into public.hq_vinted_wallet_snapshots (available, escrow, currency, expected_escrow, open_sale_orders)
  values (nullif(p->>'available', '')::numeric, nullif(p->>'escrow', '')::numeric, p->>'currency', exp, open_n)
  returning captured_at into new_at;
  if prev_at is not null then
    explained := public.explain_hq_vinted_wallet_window(prev_at, new_at);
  end if;
  delete from public.hq_vinted_wallet_snapshots where captured_at < now() - interval '90 days';
  return jsonb_build_object('expected_escrow', exp, 'open_sale_orders', open_n, 'journal_entries', explained);
end $$;
revoke all on function public.record_hq_vinted_wallet_snapshot(jsonb) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_wallet_snapshot(jsonb) to service_role;

-- Sprawy: unexplained wallet changes (closable with a note).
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
) cases
where not exists (select 1 from public.hq_vinted_case_decisions d where d.reference_id = cases.reference_id);
revoke all on public.hq_vinted_operations_exceptions from anon;
grant select on public.hq_vinted_operations_exceptions to authenticated, service_role;
