-- Gateway v2: owner-initiated calls of the 60 figurophobia/vinted-mcp tools.
-- Rows are created only by the owner-checked Edge function (service role);
-- the GitHub worker executes them with the shared Gateway session. Results
-- may hold private Vinted data (inbox, orders): owner-only RLS, never logged.
create table if not exists public.hq_vinted_gateway_calls (
  id uuid primary key default gen_random_uuid(),
  capability text not null check (capability = any(array['block_user','checkout_pay','checkout_prepare','checkout_status','counter_offer','delete_conversation','delete_draft','delete_item','delete_message','edit_item','find_brand','find_city','get_conversation','get_item','get_offer_constraints','get_offer_status','get_seller','get_transaction','item_stats','list_categories','list_favorites','list_inbox','list_item_likers','list_notifications','list_purchases','list_sales','list_saved_searches','listing_from_photos','listing_options','mark_conversation_read','message_all_likers','my_items','negotiate_offer','offer_to_liker','pause_item','pickup_points','publish_draft','publish_item','relist_item','reserve_item','respond_offer','save_search','search','search_filters','seller_items','send_message','send_offer','session_status','set_bundle_discounts','set_favorite','set_holiday_mode','similar_items','suggest','suggest_category','toggle_follow','unread_count','update_draft','update_profile','wallet','whoami']::text[])),
  arguments jsonb not null default '{}'::jsonb check (jsonb_typeof(arguments) = 'object' and pg_column_size(arguments) <= 16384),
  state text not null default 'QUEUED' check (state in ('QUEUED','RUNNING','DONE','FAILED','BLOCKED')),
  mode text check (mode in ('LIVE','BLOCKED')),
  result jsonb,
  error text,
  requested_by uuid,
  requested_at timestamptz not null default now(),
  started_at timestamptz,
  finished_at timestamptz,
  run_id text
);
create index if not exists hq_vinted_gateway_calls_queue on public.hq_vinted_gateway_calls (state, requested_at);
alter table public.hq_vinted_gateway_calls enable row level security;
revoke all on public.hq_vinted_gateway_calls from public, anon, authenticated;
grant select on public.hq_vinted_gateway_calls to authenticated;
grant select, insert, update on public.hq_vinted_gateway_calls to service_role;
drop policy if exists hq_vinted_gateway_calls_owner_read on public.hq_vinted_gateway_calls;
create policy hq_vinted_gateway_calls_owner_read on public.hq_vinted_gateway_calls
  for select to authenticated using (public.is_hq_owner());

-- Worker claim: oldest queued call, atomically (skip locked).
create or replace function public.claim_hq_vinted_gateway_call(p_run_id text)
returns public.hq_vinted_gateway_calls
language plpgsql security definer set search_path = public as $$
declare v public.hq_vinted_gateway_calls;
begin
  update public.hq_vinted_gateway_calls c set state = 'RUNNING', started_at = now(), run_id = left(p_run_id, 100)
  where c.id = (select id from public.hq_vinted_gateway_calls where state = 'QUEUED'
                order by requested_at for update skip locked limit 1)
  returning c.* into v;
  return v;
end $$;
revoke all on function public.claim_hq_vinted_gateway_call(text) from public, anon, authenticated;
grant execute on function public.claim_hq_vinted_gateway_call(text) to service_role;

-- Calls stuck RUNNING longer than 15 minutes (cancelled runner) become FAILED.
create or replace function public.expire_hq_vinted_gateway_calls()
returns integer language sql security definer set search_path = public as $$
  with x as (update public.hq_vinted_gateway_calls set state = 'FAILED', error = 'worker did not finish', finished_at = now()
             where state = 'RUNNING' and started_at < now() - interval '15 minutes' returning 1)
  select count(*)::integer from x
$$;
revoke all on function public.expire_hq_vinted_gateway_calls() from public, anon, authenticated;
grant execute on function public.expire_hq_vinted_gateway_calls() to service_role;
