-- P1-6 (audit 21.12.2026): the hourly collector and the storefront sync read
-- the same Vinted photo through different endpoints, which return different
-- size variants (/t/<id>/f800/... vs /tc/<id>/...) and signatures (?s=...).
-- Each writer therefore "changed" last_photo_url back and forth: ~11 ledger
-- updates per listing per day, each one a browser delta row and a version bump.
-- The photo identity is the Vinted image id segment (NN_xxxxx_token). Keep the
-- stored URL unless that identity changes.
create or replace function public.hq_vinted_photo_key(p_url text)
returns text
language sql
immutable
set search_path = public
as $$
  select case
    when nullif(p_url, '') is null then null
    else coalesce(substring(p_url from '/([0-9]{2}_[0-9a-f]{5}_[A-Za-z0-9]+)/'),
                  split_part(p_url, '?', 1))
  end
$$;

create or replace function public.sync_hq_live_listing_metadata(p jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare changed integer;
begin
  update public.hq_ledger_items item
  set live_title = coalesce(feed.title, item.live_title),
      live_list_price = coalesce(feed.price_pln, item.live_list_price),
      last_photo_url = case
        when public.hq_vinted_photo_key(feed.photo_url) is null then item.last_photo_url
        when public.hq_vinted_photo_key(feed.photo_url) is not distinct from public.hq_vinted_photo_key(item.last_photo_url) then item.last_photo_url
        else feed.photo_url end,
      last_live_check_on = current_date,
      version = item.version + 1
  from jsonb_to_recordset(coalesce(p, '[]'::jsonb)) as feed(vinted_item_id text,title text,price_pln numeric,photo_url text)
  where item.vinted_item_id = feed.vinted_item_id
    and item.ledger_status = 'LISTED-BACKLOG'
    and (item.live_title is distinct from coalesce(feed.title, item.live_title)
      or item.live_list_price is distinct from coalesce(feed.price_pln, item.live_list_price)
      or (public.hq_vinted_photo_key(feed.photo_url) is not null
          and public.hq_vinted_photo_key(feed.photo_url) is distinct from public.hq_vinted_photo_key(item.last_photo_url))
      or item.last_live_check_on is distinct from current_date);
  get diagnostics changed = row_count;
  return changed;
end;
$$;
revoke all on function public.sync_hq_live_listing_metadata(jsonb) from public, anon, authenticated;
grant execute on function public.sync_hq_live_listing_metadata(jsonb) to service_role;
