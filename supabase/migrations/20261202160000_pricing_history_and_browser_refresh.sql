-- Pricing previously requested 5,000 snapshot rows and sorted all of them in
-- PostgREST.  Keep that read bounded to the listings visible in Pricing and
-- let the existing (vinted_item_id, captured_at desc) index serve it.
create or replace function public.hq_browser_pricing_history(p_vinted_item_ids text[] default array[]::text[])
returns table(
  vinted_item_id text,
  captured_at timestamptz,
  price_pln numeric,
  favourites integer,
  views integer,
  visible boolean
)
language sql
stable
security definer
set search_path = public
as $$
  select snapshot.vinted_item_id,
         snapshot.captured_at,
         snapshot.price_pln,
         snapshot.favourites,
         snapshot.views,
         snapshot.visible
  from unnest(coalesce(p_vinted_item_ids, array[]::text[])) as requested(vinted_item_id)
  cross join lateral (
    select s.vinted_item_id, s.captured_at, s.price_pln, s.favourites, s.views, s.visible
    from public.hq_listing_snapshots s
    where s.vinted_item_id = requested.vinted_item_id
      and s.source in ('github_actions_vinted', 'supabase_edge_vinted')
    order by s.captured_at desc
    limit 32
  ) snapshot
  where public.is_hq_owner()
  order by snapshot.vinted_item_id, snapshot.captured_at asc;
$$;

revoke all on function public.hq_browser_pricing_history(text[]) from public, anon;
grant execute on function public.hq_browser_pricing_history(text[]) to authenticated, service_role;
