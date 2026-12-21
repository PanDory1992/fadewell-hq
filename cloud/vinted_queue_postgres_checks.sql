-- Run only against a DISPOSABLE PostgreSQL 17 database after the draft SQL.
-- No remote network calls. Roll back all fixture rows.
begin;
do $$
declare j uuid; second uuid; claim jsonb; accepted boolean;
begin
  if has_table_privilege('anon','public.hq_vg2_jobs','SELECT') or
     has_table_privilege('authenticated','public.hq_vg2_jobs','SELECT') or
     has_function_privilege('authenticated','public.hq_vg2_claim(text,integer,text,text)','EXECUTE') or
     has_function_privilege('authenticated','public.hq_vg2_permit_read(text,uuid,uuid,integer)','EXECUTE') then
    raise exception 'unexpected public grant';
  end if;
  j:=public.hq_vg2_enqueue('test-account','my_items','wardrobe','manual-1');
  if j is distinct from public.hq_vg2_enqueue('test-account','my_items','wardrobe','auto-1') then raise exception 'coalescing failed'; end if;
  claim:=public.hq_vg2_claim('test-account',60);
  if claim is null or (claim->>'id')::uuid<>j then raise exception 'claim failed'; end if;
  if not public.hq_vg2_permit_read('test-account',j,(claim->>'token')::uuid,15) then raise exception 'valid lease denied'; end if;
  if public.hq_vg2_permit_read('test-account',j,gen_random_uuid(),15) then raise exception 'stale lease allowed'; end if;
  if public.hq_vg2_claim('test-account',60) is not null then raise exception 'duplicate lease'; end if;
  second:=public.hq_vg2_enqueue('test-account','get_transaction','photo','photo-1');
  accepted:=public.hq_vg2_finish('test-account',j,gen_random_uuid(),200,true,null);
  if accepted then raise exception 'stale fencing token accepted'; end if;
  accepted:=public.hq_vg2_finish('test-account',j,(claim->>'token')::uuid,403,false,null);
  if not accepted then raise exception '403 not recorded'; end if;
  if public.hq_vg2_permit_read('test-account',j,(claim->>'token')::uuid,15) then raise exception '403 did not close gate'; end if;
  if public.hq_vg2_claim('test-account',60) is not null then raise exception '403 not latched'; end if;
  if not exists(select 1 from public.hq_vg2_jobs where id=second and state='queued') then raise exception 'photo job lost'; end if;
  if not exists(select 1 from public.hq_vg2_scopes where scope='test-account' and health='access_denied' and blocked and last_success is null) then raise exception 'wrong health'; end if;
end $$;
rollback;
