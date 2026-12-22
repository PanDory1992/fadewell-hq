-- P1-7/P1-8 (audit 21.12.2026): nightly reconciliation of Vinted orders
-- (sales and purchases, read through the owner's Gateway session) against the
-- Ledger. Facts only: the nightly job never changes the Ledger. Discrepancies
-- appear in Sprawy (hq_vinted_operations_exceptions) for the owner to decide.
--
-- Observations: one row per Vinted transaction. item_ids come from the
-- transaction detail (sales) and stay null until resolved; purchases link to
-- their DEN through the Gmail intake event carrying the same transaction id.

create table if not exists public.hq_vinted_order_observations (
  transaction_id text primary key,
  kind text not null check (kind in ('sold', 'purchased')),
  order_date timestamptz,
  user_status text,
  title text,
  amount numeric,
  currency text,
  item_ids text[],
  resolve_attempts integer not null default 0,
  first_seen_at timestamptz not null default now(),
  observed_at timestamptz not null default now()
);
alter table public.hq_vinted_order_observations enable row level security;
drop policy if exists "hq owner order observations" on public.hq_vinted_order_observations;
create policy "hq owner order observations" on public.hq_vinted_order_observations
  for select to authenticated using (public.is_hq_owner());
revoke all on public.hq_vinted_order_observations from anon, authenticated;
grant select on public.hq_vinted_order_observations to authenticated;
grant all on public.hq_vinted_order_observations to service_role;

create or replace function public.record_hq_vinted_order_observations(p jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare n integer;
begin
  insert into public.hq_vinted_order_observations as o
    (transaction_id, kind, order_date, user_status, title, amount, currency, item_ids, resolve_attempts)
  select r.transaction_id, r.kind, r.order_date, r.user_status, r.title, r.amount, r.currency,
         case when coalesce(array_length(r.item_ids, 1), 0) > 0 then r.item_ids end,
         coalesce(r.resolve_attempts, 0)
  from jsonb_to_recordset(coalesce(p, '[]'::jsonb)) as r(transaction_id text, kind text, order_date timestamptz,
       user_status text, title text, amount numeric, currency text, item_ids text[], resolve_attempts integer)
  where nullif(r.transaction_id, '') is not null and r.kind in ('sold', 'purchased')
  on conflict (transaction_id) do update set
    order_date = excluded.order_date,
    user_status = excluded.user_status,
    title = coalesce(excluded.title, o.title),
    amount = coalesce(excluded.amount, o.amount),
    currency = coalesce(excluded.currency, o.currency),
    item_ids = coalesce(excluded.item_ids, o.item_ids),
    resolve_attempts = greatest(o.resolve_attempts, excluded.resolve_attempts),
    observed_at = now();
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.record_hq_vinted_order_observations(jsonb) from public, anon, authenticated;
grant execute on function public.record_hq_vinted_order_observations(jsonb) to service_role;

-- Verdicts are computed on read, so they follow the Ledger as the owner acts.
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
      select array_agg(distinct e.matched_item_id) from public.hq_external_events e
      where e.vinted_transaction_id = o.transaction_id and e.matched_item_id is not null
    ) end as den_item_ids,
    exists (select 1 from public.hq_rec_vinted_items r where r.vinted_item_id = any(o.item_ids)) as is_rec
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
      when den_item_ids is null then 'NO_DEN'
      when ledger_states <> array['SOLD'] and (user_status = 'completed' or order_date < now() - interval '3 days')
        then 'LEDGER_NOT_SOLD'
      when ledger_states = array['SOLD'] and ledger_sale_total is not null and amount is not null
        and abs(ledger_sale_total - amount) > 0.5 then 'PRICE_DIFF'
      else 'MATCHED' end
    else case
      when user_status in ('failed', 'canceled', 'cancelled', 'refunded') then
        case when den_item_ids is null or ledger_states = array['VOIDED'] then 'CANCELLED' else 'PURCHASE_CANCELLED_DEN_ACTIVE' end
      when den_item_ids is null and user_status = 'completed' then 'PURCHASE_NO_DEN'
      when den_item_ids is null then 'PURCHASE_PENDING'
      when ledger_states = array['VOIDED'] then 'VOIDED'
      else 'MATCHED' end
  end as verdict
from joined;
revoke all on public.hq_vinted_order_reconciliation from anon, authenticated;
grant select on public.hq_vinted_order_reconciliation to authenticated, service_role;

-- Sprawy: add the discrepancies to the existing exception queue (same columns).
create or replace view public.hq_vinted_operations_exceptions
with (security_invoker = true) as
 SELECT e.source_event_id AS reference_id,
    'GMAIL_REVIEW'::text AS exception_type,
    e.created_at,
    e.event_type,
    e.item_title,
    e.amount,
    e.vinted_transaction_id
   FROM hq_external_events e
  WHERE ((e.source = 'GMAIL_VINTED'::text) AND (e.state = 'NEEDS_REVIEW'::text))
UNION ALL
 SELECT t.canonical_key AS reference_id,
    'RECORDED_SALE_WITHOUT_CASH'::text AS exception_type,
    t.state_updated_at AS created_at,
    'SALE_PENDING'::text AS event_type,
    pending_mail.item_title,
    (pending_mail.amount)::numeric AS amount,
    t.vinted_transaction_id
   FROM (hq_vinted_transaction_current t
     LEFT JOIN hq_external_events pending_mail ON (((pending_mail.source = 'GMAIL_VINTED'::text) AND (pending_mail.source_event_id = SUBSTRING(t.canonical_key FROM 7)))))
  WHERE ((t.current_state = 'SALE_RECORDED'::text) AND (t.state_updated_at < (now() - '21 days'::interval)))
UNION ALL
 SELECT 'vinted-order:' || r.transaction_id AS reference_id,
    'VINTED_' || r.verdict AS exception_type,
    r.first_seen_at AS created_at,
    upper(r.kind) AS event_type,
    r.title AS item_title,
    r.amount,
    r.transaction_id AS vinted_transaction_id
   FROM hq_vinted_order_reconciliation r
  WHERE r.verdict in ('NO_DEN', 'LEDGER_NOT_SOLD', 'PRICE_DIFF', 'PURCHASE_CANCELLED_DEN_ACTIVE', 'PURCHASE_NO_DEN');
revoke all on public.hq_vinted_operations_exceptions from anon;
grant select on public.hq_vinted_operations_exceptions to authenticated, service_role;
