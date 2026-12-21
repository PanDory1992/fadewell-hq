-- Gateway v2: the shared Vinted session lives in Supabase Vault so that both
-- the GitHub worker and the owner's re-login (Edge hq-vinted-session-upload)
-- can store it without a key held only in GitHub. Service role only.
alter table public.hq_vinted_gateway_session alter column sealed drop not null;
alter table public.hq_vinted_gateway_session add column if not exists source text;

create or replace function public.get_hq_vinted_gateway_session()
returns jsonb language plpgsql security definer set search_path = public, vault as $$
declare v text;
begin
  select decrypted_secret into v from vault.decrypted_secrets where name = 'vinted_gateway_session' limit 1;
  return case when v is null then null else v::jsonb end;
end $$;

-- Monotonic unless p_new_login: an older refresh token never replaces a newer
-- one. p_sealed keeps the legacy sealed column readable for older workers.
create or replace function public.put_hq_vinted_gateway_session(
  p_session jsonb, p_refresh_iat bigint, p_by text, p_new_login boolean default false, p_sealed text default null)
returns boolean language plpgsql security definer set search_path = public, vault as $$
declare v_current bigint; v_id uuid;
begin
  if jsonb_typeof(p_session) <> 'object' or jsonb_typeof(p_session->'cookies') <> 'object' then
    raise exception 'invalid session';
  end if;
  select refresh_iat into v_current from public.hq_vinted_gateway_session where id = 'primary' for update;
  if v_current is not null and v_current > p_refresh_iat and not p_new_login then
    return false;
  end if;
  select id into v_id from vault.secrets where name = 'vinted_gateway_session';
  if v_id is null then
    perform vault.create_secret(p_session::text, 'vinted_gateway_session', 'FADEWELL Gateway v2 Vinted session');
  else
    perform vault.update_secret(v_id, p_session::text);
  end if;
  insert into public.hq_vinted_gateway_session as s (id, sealed, refresh_iat, upstream_sha, updated_by, updated_at, source)
  values ('primary', p_sealed, p_refresh_iat, coalesce(p_session->>'upstream', 'unknown'), left(p_by, 200), now(), p_session->>'source')
  on conflict (id) do update set sealed = excluded.sealed, refresh_iat = excluded.refresh_iat,
    upstream_sha = excluded.upstream_sha, updated_by = excluded.updated_by, updated_at = now(), source = excluded.source;
  return true;
end $$;

revoke all on function public.get_hq_vinted_gateway_session() from public, anon, authenticated;
revoke all on function public.put_hq_vinted_gateway_session(jsonb, bigint, text, boolean, text) from public, anon, authenticated;
grant execute on function public.get_hq_vinted_gateway_session() to service_role;
grant execute on function public.put_hq_vinted_gateway_session(jsonb, bigint, text, boolean, text) to service_role;

-- One-time tickets for the HQ "log in to Vinted again" button.
create table if not exists public.hq_vinted_login_tickets (
  token_hash text primary key,
  created_by uuid,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  used_at timestamptz
);
alter table public.hq_vinted_login_tickets enable row level security;
revoke all on public.hq_vinted_login_tickets from public, anon, authenticated;
grant select, insert, update on public.hq_vinted_login_tickets to service_role;
