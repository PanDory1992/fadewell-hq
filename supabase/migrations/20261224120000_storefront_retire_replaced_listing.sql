-- Storefront: a listing HQ knows was replaced is no longer offered on the site.
-- Absence from a wardrobe read still changes nothing (STOREFRONT.md). Two explicit
-- facts do: HQ deleted the listing in a relist (deleted_at recorded), or the DEN
-- now points to another Vinted listing (relist by HQ, the owner, or a correction).
-- The old row becomes available = false (never sold). If that listing is in fact
-- still live, the next Storefront read marks it available again. 24.12.2026.

create or replace function public.retire_hq_replaced_storefront_listing()
returns trigger
language plpgsql security definer set search_path = public
as $$
declare replaced text;
begin
  if tg_table_name = 'hq_vinted_relist_jobs' then
    if new.deleted_at is null or old.deleted_at is not null then return new; end if;
    replaced := new.old_vinted_item_id;
  else
    if old.vinted_item_id is null or new.vinted_item_id is not distinct from old.vinted_item_id then return new; end if;
    replaced := old.vinted_item_id;
  end if;
  update public.fadewell_storefront_products
     set available = false, updated_at = now()
   where vinted_item_id = replaced and available and not sold;
  return new;
end;
$$;
revoke all on function public.retire_hq_replaced_storefront_listing() from public, anon, authenticated;

drop trigger if exists retire_storefront_after_relist_delete on public.hq_vinted_relist_jobs;
create trigger retire_storefront_after_relist_delete
  after update of deleted_at on public.hq_vinted_relist_jobs
  for each row execute function public.retire_hq_replaced_storefront_listing();

drop trigger if exists retire_storefront_after_den_moved on public.hq_ledger_items;
create trigger retire_storefront_after_den_moved
  after update of vinted_item_id on public.hq_ledger_items
  for each row execute function public.retire_hq_replaced_storefront_listing();

-- Repair: old listings HQ deleted in relists so far are still offered on the site.
update public.fadewell_storefront_products p
   set available = false, updated_at = now()
 where p.available and not p.sold
   and exists (select 1 from public.hq_vinted_relist_jobs j
                where j.old_vinted_item_id = p.vinted_item_id and j.deleted_at is not null);
