-- Owner rule (22.12.2026): everything in the Ledger until the end of 21.12.2026
-- is canon and not a point of discussion. Vinted orders dated before
-- 22.12.2026 00:00 Warsaw stay visible as facts in hq_vinted_order_reconciliation
-- (canon_period = true) but never open a case in Sprawy.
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
  end as verdict,
  coalesce(order_date < timestamptz '2026-12-22 00:00:00 Europe/Warsaw', false) as canon_period
from joined;
revoke all on public.hq_vinted_order_reconciliation from anon, authenticated;
grant select on public.hq_vinted_order_reconciliation to authenticated, service_role;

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
  WHERE NOT r.canon_period
    AND r.verdict in ('NO_DEN', 'LEDGER_NOT_SOLD', 'PRICE_DIFF', 'PURCHASE_CANCELLED_DEN_ACTIVE', 'PURCHASE_NO_DEN')
UNION ALL
 SELECT 'ledger-sale:' || b.event_id::text AS reference_id,
    'SOLD_WITHOUT_VINTED_ORDER' AS exception_type,
    b.created_at,
    'SALE' AS event_type,
    b.item_id || ' · ' || coalesce(b.name, '') AS item_title,
    b.amount,
    NULL::text AS vinted_transaction_id
   FROM hq_ledger_sold_backing b
  WHERE b.backing = 'NO_VINTED_ORDER';
revoke all on public.hq_vinted_operations_exceptions from anon;
grant select on public.hq_vinted_operations_exceptions to authenticated, service_role;
