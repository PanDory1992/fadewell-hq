-- Vinted marks every closed listing with item_closing_action ('sold' for all
-- 54 closed listings on 22.12.2026). Use Vinted's own statement:
-- * an order with the listing, or a SOLD DEN closed/removed on Vinted -> SOLD
--   (for SOLD DENs before 22.12 the Ledger is canon);
-- * closed with closing action 'sold' but no Vinted order -> MARKED_SOLD_NO_ORDER
--   (e.g. marked sold by hand on Vinted): on a listed DEN a Sprawy case, the
--   owner books it manually with an annotation if it is a real sale;
-- * closed for another reason -> CLOSED_WITHOUT_ORDER.
create or replace view public.hq_vinted_listing_explanations
with (security_invoker = true) as
with base as (
  select l.item_id, l.name, l.ledger_status, l.vinted_item_id, s.state, s.state_since, s.absent_since, s.last_seen_at,
    s.flags->>'item_closing_action' as closing_action,
    (select array_agg(o.transaction_id) from public.hq_vinted_order_observations o
      where o.kind = 'sold' and l.vinted_item_id = any(o.item_ids)
        and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')) as sale_orders,
    s.vinted_item_id is not null as seen
  from public.hq_ledger_items l
  left join public.hq_vinted_listing_states s on s.vinted_item_id = l.vinted_item_id
  where l.vinted_item_id is not null and l.ledger_status in ('LISTED-BACKLOG', 'UNLISTED-BACKLOG', 'SOLD')
)
select item_id, name, ledger_status, vinted_item_id, state, state_since, absent_since, last_seen_at, sale_orders,
  case
    when not seen then 'NOT_YET_SEEN'
    when sale_orders is not null then 'SOLD'
    when state in ('ACTIVE', 'RESERVED') then 'VISIBLE'
    when ledger_status = 'SOLD' and state in ('CLOSED', 'ABSENT') then 'SOLD'
    when state = 'HIDDEN' then 'HIDDEN'
    when state = 'DRAFT' then 'DRAFT'
    when state = 'UNDER_REVIEW' then 'UNDER_REVIEW'
    when state = 'ABSENT' and exists (select 1 from public.hq_vinted_relist_candidates c
                                       where c.old_vinted_item_id = base.vinted_item_id) then 'RELISTED'
    when state = 'ABSENT' then 'DELETED'
    when state = 'CLOSED' and closing_action = 'sold' then 'MARKED_SOLD_NO_ORDER'
    when state = 'CLOSED' then 'CLOSED_WITHOUT_ORDER'
  end as reason,
  closing_action
from base;
revoke all on public.hq_vinted_listing_explanations from anon, authenticated;
grant select on public.hq_vinted_listing_explanations to authenticated, service_role;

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
) cases
where not exists (select 1 from public.hq_vinted_case_decisions d where d.reference_id = cases.reference_id);
revoke all on public.hq_vinted_operations_exceptions from anon;
grant select on public.hq_vinted_operations_exceptions to authenticated, service_role;
