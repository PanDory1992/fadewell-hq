-- Listings the owner excluded from DEN (operational_scope.json, shared by the
-- collector and the storefront) are an owner decision: a sale of such a
-- listing is OUT_OF_SCOPE and never a Sprawy case. The nightly job sets the flag.
alter table public.hq_vinted_order_observations add column if not exists out_of_scope boolean;  -- null = not evaluated yet

create or replace function public.record_hq_vinted_order_observations(p jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare n integer;
begin
  insert into public.hq_vinted_order_observations as o
    (transaction_id, kind, order_date, user_status, title, amount, currency, item_ids, resolve_attempts, out_of_scope)
  select r.transaction_id, r.kind, r.order_date, r.user_status, r.title, r.amount, r.currency,
         case when coalesce(array_length(r.item_ids, 1), 0) > 0 then r.item_ids end,
         coalesce(r.resolve_attempts, 0), r.out_of_scope
  from jsonb_to_recordset(coalesce(p, '[]'::jsonb)) as r(transaction_id text, kind text, order_date timestamptz,
       user_status text, title text, amount numeric, currency text, item_ids text[], resolve_attempts integer, out_of_scope boolean)
  where nullif(r.transaction_id, '') is not null and r.kind in ('sold', 'purchased')
  on conflict (transaction_id) do update set
    order_date = excluded.order_date,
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
      when den_item_ids is null and user_status = 'completed' then 'PURCHASE_NO_DEN'
      when den_item_ids is null then 'PURCHASE_PENDING'
      when ledger_states = array['VOIDED'] then 'VOIDED'
      else 'MATCHED' end
  end as verdict,
  coalesce(order_date < timestamptz '2026-12-22 00:00:00 Europe/Warsaw', false) as canon_period,
  coalesce(out_of_scope, false) as out_of_scope
from joined;
revoke all on public.hq_vinted_order_reconciliation from anon, authenticated;
grant select on public.hq_vinted_order_reconciliation to authenticated, service_role;

update public.hq_vinted_order_observations set out_of_scope = true
 where item_ids && array['7916904720','8578229244','8916337895','8924480190','8926548628','8837312918','8853691792','8776616695','8729545669','8596372926','8696758529','8646904601','8239444164','7849353377','8163231173','7255147504','8130234003','7983720125','8061503289','8130341023','7990892108','7916971249','7733165472','7588948828'];
