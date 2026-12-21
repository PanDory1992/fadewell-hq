-- Gateway v2: single sealed Vinted session shared by all Gateway workers.
-- The blob is AES-GCM sealed with a key derived from the GitHub secret
-- VINTED_GATEWAY_SESSION_SEED; the database alone cannot open it.
-- Additive only. Service role only; no browser access.
create table if not exists public.hq_vinted_gateway_session (
  id text primary key check (id = 'primary'),
  sealed text not null check (length(sealed) between 40 and 65536),
  refresh_iat bigint not null,
  upstream_sha text not null,
  updated_by text,
  updated_at timestamptz not null default now()
);
alter table public.hq_vinted_gateway_session enable row level security;
revoke all on public.hq_vinted_gateway_session from public, anon, authenticated;
grant select on public.hq_vinted_gateway_session to service_role;

-- Monotonic save: an older refresh token never overwrites a newer one
-- (Vinted revokes a session when a rotated refresh token is replayed).
create or replace function public.save_hq_vinted_gateway_session(
  p_sealed text, p_refresh_iat bigint, p_upstream_sha text, p_by text)
returns boolean
language plpgsql security definer set search_path = public as $$
declare v_rows integer;
begin
  insert into public.hq_vinted_gateway_session as s (id, sealed, refresh_iat, upstream_sha, updated_by, updated_at)
  values ('primary', p_sealed, p_refresh_iat, p_upstream_sha, left(p_by, 200), now())
  on conflict (id) do update
    set sealed = excluded.sealed, refresh_iat = excluded.refresh_iat, upstream_sha = excluded.upstream_sha,
        updated_by = excluded.updated_by, updated_at = now()
    where s.refresh_iat <= excluded.refresh_iat;
  get diagnostics v_rows = row_count;
  return v_rows > 0;
end $$;
revoke all on function public.save_hq_vinted_gateway_session(text, bigint, text, text) from public, anon, authenticated;
grant execute on function public.save_hq_vinted_gateway_session(text, bigint, text, text) to service_role;
