-- Gateway v2 PostgreSQL 17 review draft. NOT a Supabase migration.
-- Never execute against production; test in disposable PostgreSQL first.
-- No dependencies on DEN tables, existing collector or Gmail ingestion.
begin;

create table public.hq_vg2_scopes (
  scope text primary key check (length(scope) between 1 and 128),
  health text not null default 'unknown' check (health in ('unknown','healthy','auth_required','access_denied','rate_limited','temporary_error','invalid_response')),
  blocked boolean not null default false,
  release_at timestamptz,
  last_success timestamptz,
  last_error timestamptz,
  generation bigint not null default 0
);

create table public.hq_vg2_jobs (
  id uuid primary key default gen_random_uuid(),
  scope text not null references public.hq_vg2_scopes(scope),
  capability text not null check (capability in (
    'session_status','whoami','search','search_filters','suggest','list_categories','suggest_category','find_brand','find_city','listing_options','get_item','similar_items','get_seller','seller_items','my_items','list_favorites','list_inbox','get_conversation','get_offer_status','list_item_likers','item_stats','unread_count','list_notifications','list_purchases','list_sales','get_transaction','wallet','list_saved_searches','get_offer_constraints')),
  work_key text not null check (length(work_key) between 1 and 128),
  state text not null default 'queued' check (state in ('queued','running','done','failed')),
  created_at timestamptz not null default clock_timestamp(),
  next_at timestamptz not null default clock_timestamp(),
  attempts integer not null default 0 check (attempts between 0 and 3),
  token uuid,
  expires_at timestamptz,
  error text,
  check ((state = 'running' and token is not null and expires_at is not null) or
         (state <> 'running' and token is null and expires_at is null))
);
create unique index hq_vg2_active_work on public.hq_vg2_jobs(scope,capability,work_key) where state in ('queued','running');
create unique index hq_vg2_running_scope on public.hq_vg2_jobs(scope) where state='running';
create index hq_vg2_ready on public.hq_vg2_jobs(scope,next_at,created_at,id) where state='queued';

create table public.hq_vg2_requests (
  scope text not null references public.hq_vg2_scopes(scope),
  request_key text not null check (length(request_key) between 1 and 128),
  job_id uuid not null references public.hq_vg2_jobs(id),
  capability text not null,
  work_key text not null,
  primary key(scope,request_key)
);

-- Normalized wardrobe staging only; existing HQ snapshot tables untouched.
create table public.hq_vg2_snapshots (
  job_id uuid primary key references public.hq_vg2_jobs(id),
  seller_id bigint not null check (seller_id>0),
  captured_at timestamptz not null,
  item_count integer not null check (item_count>=0)
);
create table public.hq_vg2_snapshot_items (
  job_id uuid not null references public.hq_vg2_snapshots(job_id),
  listing_id bigint not null check (listing_id>0),
  price numeric not null check (price>=0 and price<'Infinity'::numeric),
  currency text not null check (currency='PLN'),
  status text not null check (status in ('active','hidden','reserved','draft','under_review','sold','unknown')),
  title text check(length(title)<=1000),
  views integer check(views>=0),
  favourites integer check(favourites>=0),
  visible boolean,
  photo_url text check(length(photo_url)<=4096 and photo_url ~ '^https://images[0-9]*\.vinted\.net(/|:443/)'),
  condition_label text check(length(condition_label)<=200),
  primary key(job_id,listing_id)
);

-- Photo manifests only; byte objects are staged in a separately authorized
-- private bucket. Never link to the canonical DEN tables in this draft.
create table public.hq_vg2_photo_items (
  job_id uuid not null references public.hq_vg2_jobs(id),
  transaction_id text not null check(transaction_id ~ '^[0-9]+$'),
  listing_id text not null check(listing_id ~ '^[0-9]+$'),
  den_id text not null check(den_id ~ '^DEN-[0-9]+$'),
  ordinal integer not null check(ordinal between 1 and 3),
  sha256 text not null check(sha256 ~ '^[a-f0-9]{64}$'),
  mime text not null check(mime in ('image/jpeg','image/png','image/webp')),
  bytes integer not null check(bytes between 1 and 12582912),
  object_key text not null,
  primary key(job_id,listing_id,ordinal), unique(job_id,listing_id,sha256), unique(job_id,object_key)
);

alter table public.hq_vg2_scopes enable row level security;
alter table public.hq_vg2_jobs enable row level security;
alter table public.hq_vg2_requests enable row level security;
alter table public.hq_vg2_snapshots enable row level security;
alter table public.hq_vg2_snapshot_items enable row level security;
alter table public.hq_vg2_photo_items enable row level security;
-- No browser policies: owner-authenticated Edge will eventually expose only
-- a redacted projection. Trusted service-role only, never on a client.
revoke all on public.hq_vg2_scopes,public.hq_vg2_jobs,public.hq_vg2_requests from public,anon,authenticated;
grant select,insert,update on public.hq_vg2_scopes,public.hq_vg2_jobs,public.hq_vg2_requests to service_role;
revoke all on public.hq_vg2_snapshots,public.hq_vg2_snapshot_items from public,anon,authenticated;
grant select,insert on public.hq_vg2_snapshots,public.hq_vg2_snapshot_items to service_role;
revoke all on public.hq_vg2_photo_items from public,anon,authenticated;
grant select,insert on public.hq_vg2_photo_items to service_role;

-- All transitions acquire the same scope row first. No remote request while
-- DB transaction is open. Unique indexes are additional integrity fences.
create function public.hq_vg2_enqueue(p_scope text,p_capability text,p_work_key text,p_request_key text)
returns uuid language plpgsql security invoker set search_path = '' as $$
declare existing public.hq_vg2_requests%rowtype; job uuid;
begin
  insert into public.hq_vg2_scopes(scope) values(p_scope) on conflict do nothing;
  perform 1 from public.hq_vg2_scopes where scope=p_scope for update;
  select * into existing from public.hq_vg2_requests where scope=p_scope and request_key=p_request_key;
  if found then
    if existing.capability is distinct from p_capability or existing.work_key is distinct from p_work_key then
      raise exception 'idempotency key conflict';
    end if;
    return existing.job_id;
  end if;
  select id into job from public.hq_vg2_jobs where scope=p_scope and capability=p_capability and work_key=p_work_key and state in ('queued','running');
  if not found then
    insert into public.hq_vg2_jobs(scope,capability,work_key) values(p_scope,p_capability,p_work_key) returning id into job;
  end if;
  insert into public.hq_vg2_requests(scope,request_key,job_id,capability,work_key) values(p_scope,p_request_key,job,p_capability,p_work_key);
  return job;
end $$;

create function public.hq_vg2_claim(p_scope text,p_ttl integer default 120,p_capability text default null,p_work_key text default null)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare s public.hq_vg2_scopes%rowtype; j public.hq_vg2_jobs%rowtype; t timestamptz;
begin
  if p_ttl is null or p_ttl not between 1 and 900 then raise exception 'invalid lease duration'; end if;
  select * into s from public.hq_vg2_scopes where scope=p_scope for update;
  if not found then return null; end if;
  t := clock_timestamp();
  if s.blocked then
    if s.health not in ('rate_limited','temporary_error') or s.release_at is null or s.release_at>t then return null; end if;
    update public.hq_vg2_scopes set health='unknown',blocked=false,release_at=null where scope=p_scope;
  end if;
  select * into j from public.hq_vg2_jobs where scope=p_scope and state='running';
  if found then
    if j.expires_at<=t then
      update public.hq_vg2_jobs set state='failed',error='lease_expired',token=null,expires_at=null where id=j.id;
      update public.hq_vg2_scopes set health='temporary_error',blocked=true,release_at=null,last_error=t,generation=generation+1 where scope=p_scope;
    end if;
    return null;
  end if;
  select * into j from public.hq_vg2_jobs where scope=p_scope and state='queued' and next_at<=t and (p_capability is null or capability=p_capability) and (p_work_key is null or work_key=p_work_key) order by created_at,id limit 1;
  if not found then return null; end if;
  update public.hq_vg2_jobs set state='running',attempts=attempts+1,token=gen_random_uuid(),expires_at=t+make_interval(secs=>p_ttl) where id=j.id returning * into j;
  return jsonb_build_object('id',j.id,'scope',j.scope,'capability',j.capability,'work_key',j.work_key,'token',j.token,'attempt',j.attempts,'expires_at',j.expires_at);
end $$;

-- Wardrobe success requires atomic staging through hq_vg2_stage_wardrobe.
-- Other capabilities still require their own staging contracts before live use.
-- Recheck the gate immediately before each external read. Require sufficient
-- remaining lease for a bounded transport timeout; no lease renewal by client.
create function public.hq_vg2_permit_read(p_scope text,p_job uuid,p_token uuid,p_min_remaining integer default 15)
returns boolean language sql security invoker set search_path = '' as $$
  select coalesce(p_min_remaining between 1 and 120,false) and exists(
    select 1 from public.hq_vg2_jobs j join public.hq_vg2_scopes s using(scope)
    where j.scope=p_scope and j.id=p_job and j.token=p_token and j.state='running'
      and not s.blocked and j.expires_at>clock_timestamp()+make_interval(secs=>p_min_remaining)
  )
$$;

create function public.hq_vg2_finish(p_scope text,p_job uuid,p_token uuid,p_http_status integer,p_valid_complete_read boolean default false,p_retry_after integer default null)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare s public.hq_vg2_scopes%rowtype; j public.hq_vg2_jobs%rowtype; t timestamptz;
  h text; timed_block boolean; latch boolean; retry boolean; delay_seconds integer;
begin
  select * into s from public.hq_vg2_scopes where scope=p_scope for update;
  if not found or s.blocked then return false; end if;
  t:=clock_timestamp();
  select * into j from public.hq_vg2_jobs where id=p_job and scope=p_scope and state='running' and token=p_token and expires_at>t;
  if not found then return false; end if;
  h:=case when p_http_status=403 then 'access_denied' when p_http_status=401 then 'auth_required'
    when p_http_status=429 then 'rate_limited' when p_http_status is null or p_http_status between 500 and 599 then 'temporary_error'
    when p_http_status between 200 and 299 and p_valid_complete_read is true then 'healthy' else 'invalid_response' end;
  if h='healthy' then
    if j.capability='my_items' and not exists(select 1 from public.hq_vg2_snapshots where job_id=j.id) then return false; end if;
    if j.capability='get_transaction' and j.work_key like 'photo:%' and not exists(select 1 from public.hq_vg2_photo_items where job_id=j.id) then return false; end if;
    update public.hq_vg2_jobs set state='done',error=null,token=null,expires_at=null where id=j.id;
    update public.hq_vg2_scopes set health=h,last_success=t where scope=p_scope;
    return true;
  end if;
  timed_block:=h in ('rate_limited','temporary_error');
  latch:=h in ('access_denied','auth_required') or timed_block;
  retry:=timed_block and j.attempts<3;
  delay_seconds:=case when h='rate_limited' then greatest(60,case when p_retry_after>=0 then p_retry_after else 900 end) else 60*j.attempts end;
  update public.hq_vg2_jobs set state=case when retry then 'queued' else 'failed' end,error=h,next_at=t+make_interval(secs=>delay_seconds),token=null,expires_at=null where id=j.id;
  update public.hq_vg2_scopes set health=h,blocked=latch,release_at=case when timed_block then t+make_interval(secs=>delay_seconds) else null end,last_error=t,generation=generation+1 where scope=p_scope;
  return true;
end $$;

create function public.hq_vg2_stage_photos(p_scope text,p_job uuid,p_token uuid,p_transaction text,p_den_ids text[],p_items jsonb)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare s public.hq_vg2_scopes%rowtype; j public.hq_vg2_jobs%rowtype; e jsonb; ext text; total bigint;
begin
  select * into s from public.hq_vg2_scopes where scope=p_scope for update;
  if not found or s.blocked then return false; end if;
  select * into j from public.hq_vg2_jobs where id=p_job and scope=p_scope and capability='get_transaction' and work_key='photo:'||p_transaction and state='running' and token=p_token and expires_at>clock_timestamp();
  if not found then return false; end if;
  if p_transaction is null or p_transaction !~ '^[0-9]+$' or coalesce(cardinality(p_den_ids),0) not between 1 and 10 or jsonb_typeof(p_items) is distinct from 'array' then raise exception 'invalid photo envelope'; end if;
  if jsonb_array_length(p_items) not between 1 and 30 then raise exception 'invalid photo count'; end if;
  for e in select value from jsonb_array_elements(p_items) loop
    ext:=case e->>'mime' when 'image/jpeg' then 'jpg' when 'image/png' then 'png' when 'image/webp' then 'webp' else null end;
    if ext is null or e->>'key' is distinct from ('vg2/'||p_job::text||'/'||(e->>'listing_id')||'/'||(e->>'sha256')||'.'||ext) then raise exception 'invalid private object key'; end if;
    insert into public.hq_vg2_photo_items(job_id,transaction_id,listing_id,den_id,ordinal,sha256,mime,bytes,object_key)
    values(p_job,p_transaction,e->>'listing_id',e->>'den_id',(e->>'ordinal')::integer,e->>'sha256',e->>'mime',(e->>'bytes')::integer,e->>'key');
  end loop;
  select sum(bytes) into total from public.hq_vg2_photo_items where job_id=p_job;
  if total>41943040 or (select count(distinct den_id) from public.hq_vg2_photo_items where job_id=p_job)<>cardinality(p_den_ids) or
    exists(select 1 from public.hq_vg2_photo_items where job_id=p_job and not(den_id=any(p_den_ids))) or
    exists(select 1 from unnest(p_den_ids) x where x is null or not exists(select 1 from public.hq_vg2_photo_items where job_id=p_job and den_id=x)) or
    exists(select 1 from public.hq_vg2_photo_items where job_id=p_job group by den_id having count(distinct listing_id)<>1) or
    exists(select 1 from public.hq_vg2_photo_items where job_id=p_job group by listing_id having count(distinct den_id)<>1 or min(ordinal)<>1 or max(ordinal)<>count(*)) then
    raise exception 'incomplete or ambiguous photo manifest';
  end if;
  if not public.hq_vg2_finish(p_scope,p_job,p_token,200,true,null) then raise exception 'stale photo lease'; end if;
  return true;
end $$;

-- Input is normalized by an authorized worker that already verified every
-- page, account and count. We repeat safety checks at the DB boundary.
-- Not yet a production projection or DEN update. Trusted worker only.
create function public.hq_vg2_stage_wardrobe(p_scope text,p_job uuid,p_token uuid,p_seller bigint,p_captured timestamptz,p_count integer,p_items jsonb)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare s public.hq_vg2_scopes%rowtype; j public.hq_vg2_jobs%rowtype; t timestamptz; elem jsonb;
begin
  select * into s from public.hq_vg2_scopes where scope=p_scope for update;
  if not found or s.blocked then return false; end if;
  t:=clock_timestamp();
  select * into j from public.hq_vg2_jobs where id=p_job and scope=p_scope and capability='my_items' and state='running' and token=p_token and expires_at>t;
  if not found then return false; end if;
  if p_seller is null or p_seller<=0 or p_captured is null or p_captured>t+interval '1 minute' or p_count is null or p_count<0 or p_count>10000 or jsonb_typeof(p_items) is distinct from 'array' then
    raise exception 'invalid staged wardrobe envelope';
  end if;
  if jsonb_array_length(p_items)<>p_count then raise exception 'incomplete staged wardrobe'; end if;
  insert into public.hq_vg2_snapshots(job_id,seller_id,captured_at,item_count) values(p_job,p_seller,p_captured,p_count);
  for elem in select value from jsonb_array_elements(p_items) loop
    if jsonb_typeof(elem) is distinct from 'object' or jsonb_typeof(elem->'id') is distinct from 'number' or
       jsonb_typeof(elem->'seller_id') is distinct from 'number' or (elem->>'seller_id')::numeric is distinct from p_seller::numeric or
       (elem->>'id') !~ '^[0-9]+$' or jsonb_typeof(elem->'price') is distinct from 'string' or
       (elem->>'price') !~ '^[0-9]+(\.[0-9]{1,2})?$' or elem->>'currency' is distinct from 'PLN' or elem->>'status' is null then
      raise exception 'invalid normalized listing';
    end if;
    if coalesce(jsonb_typeof(elem->'title'),'null') not in ('string','null') or coalesce(jsonb_typeof(elem->'views'),'null') not in ('number','null') or coalesce(jsonb_typeof(elem->'favourites'),'null') not in ('number','null') or coalesce(jsonb_typeof(elem->'visible'),'null') not in ('boolean','null') or coalesce(jsonb_typeof(elem->'photo_url'),'null') not in ('string','null') or coalesce(jsonb_typeof(elem->'condition_label'),'null') not in ('string','null') then raise exception 'invalid staged metadata'; end if;
    insert into public.hq_vg2_snapshot_items(job_id,listing_id,price,currency,status,title,views,favourites,visible,photo_url,condition_label)
      values(p_job,(elem->>'id')::bigint,(elem->>'price')::numeric,elem->>'currency',elem->>'status',elem->>'title',(elem->>'views')::integer,(elem->>'favourites')::integer,(elem->>'visible')::boolean,elem->>'photo_url',elem->>'condition_label');
  end loop;
  if not public.hq_vg2_finish(p_scope,p_job,p_token,200,true,null) then raise exception 'stale staging lease'; end if;
  return true;
end $$;

revoke all on function public.hq_vg2_enqueue(text,text,text,text),public.hq_vg2_claim(text,integer,text,text),public.hq_vg2_finish(text,uuid,uuid,integer,boolean,integer) from public,anon,authenticated;
grant execute on function public.hq_vg2_enqueue(text,text,text,text),public.hq_vg2_claim(text,integer,text,text),public.hq_vg2_finish(text,uuid,uuid,integer,boolean,integer) to service_role;
revoke all on function public.hq_vg2_stage_wardrobe(text,uuid,uuid,bigint,timestamptz,integer,jsonb) from public,anon,authenticated;
grant execute on function public.hq_vg2_stage_wardrobe(text,uuid,uuid,bigint,timestamptz,integer,jsonb) to service_role;
revoke all on function public.hq_vg2_permit_read(text,uuid,uuid,integer) from public,anon,authenticated;
grant execute on function public.hq_vg2_permit_read(text,uuid,uuid,integer) to service_role;
revoke all on function public.hq_vg2_stage_photos(text,uuid,uuid,text,text[],jsonb) from public,anon,authenticated;
grant execute on function public.hq_vg2_stage_photos(text,uuid,uuid,text,text[],jsonb) to service_role;
commit;
