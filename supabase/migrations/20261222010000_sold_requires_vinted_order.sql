-- Owner rule (22.12.2026): from midnight 22.12 (Warsaw) every Ledger entry that
-- becomes SOLD must be backed by an actual Vinted sale order, unless Miki marked
-- it SOLD manually with an annotation (SALE event source MANUAL with a note).
-- Existing canon entries are not re-checked. The Ledger is never changed here:
-- an unbacked SOLD is a case in Sprawy for the owner to decide.
-- A sale gets 36 hours before it is flagged, so the nightly order
-- reconciliation can read and resolve its Vinted order first.
create or replace view public.hq_ledger_sold_backing
with (security_invoker = true) as
with sales as (
  select e.id as event_id, e.item_id, e.source, e.detail, e.amount, e.occurred_on, e.created_at,
         l.name, l.ledger_status,
         array_remove(array[l.vinted_item_id] || coalesce((
           select array_agg(x) from public.hq_vinted_relist_candidates c,
                  unnest(array[c.old_vinted_item_id, c.new_vinted_item_id]) x
           where c.item_id = l.item_id and x is not null), '{}'), null) as listing_ids
  from public.hq_ledger_events e
  join public.hq_ledger_items l on l.item_id = e.item_id
  where e.event_type = 'SALE' and e.created_at >= timestamptz '2026-12-22 00:00:00 Europe/Warsaw'
)
select s.event_id, s.item_id, s.name, s.source, s.amount, s.occurred_on, s.created_at, s.ledger_status, s.listing_ids,
  (select array_agg(o.transaction_id) from public.hq_vinted_order_observations o
    where o.kind = 'sold' and o.item_ids && s.listing_ids
      and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')) as vinted_transaction_ids,
  case
    when s.source = 'MANUAL' and nullif(btrim(coalesce(s.detail, '')), '') is not null then 'MANUAL_ANNOTATED'
    when exists (select 1 from public.hq_vinted_order_observations o
                 where o.kind = 'sold' and o.item_ids && s.listing_ids
                   and coalesce(o.user_status, '') not in ('failed', 'canceled', 'cancelled', 'refunded')) then 'BACKED'
    when s.created_at > now() - interval '36 hours' then 'WAITING_FOR_ORDER'
    else 'NO_VINTED_ORDER'
  end as backing
from sales s
where s.ledger_status = 'SOLD';
revoke all on public.hq_ledger_sold_backing from anon, authenticated;
grant select on public.hq_ledger_sold_backing to authenticated, service_role;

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
  WHERE r.verdict in ('NO_DEN', 'LEDGER_NOT_SOLD', 'PRICE_DIFF', 'PURCHASE_CANCELLED_DEN_ACTIVE', 'PURCHASE_NO_DEN')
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
