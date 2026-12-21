/* Isolated embedded PostgreSQL 17 verification; no Supabase or network.
 * Install pinned @electric-sql/pglite@0.3.15 into a disposable directory
 * with --ignore-scripts. Pass the absolute package dist/index.js path.
 */
import {readFile} from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';

if (!process.argv[2]) throw Error('Pass the isolated PGlite module path');
const {PGlite} = await import(pathToFileURL(process.argv[2]).href);
const db = new PGlite();
const sql = name => readFile(new URL(name,import.meta.url),'utf8');
const one = async (q,args=[]) => (await db.query(q,args)).rows[0];
try {
  const version = await one('select version() as version');
  assert.match(version.version,/PostgreSQL 17\./);
  console.log(version.version);
  // Simulate only Supabase role properties relevant to this draft.
  await db.exec('create role anon; create role authenticated; create role service_role bypassrls;');
  await db.exec(await sql('vinted_queue_postgres_draft.sql'));
  await db.exec(await sql('vinted_queue_postgres_checks.sql'));
  console.log('SQL draft and transactional checks passed');
  await db.exec('set role authenticated');
  await assert.rejects(db.query("select public.hq_vg2_enqueue('test','my_items','wardrobe','r1')"),/permission denied/i);
  await assert.rejects(db.query('select * from public.hq_vg2_jobs'),/permission denied/i);
  await db.exec('reset role; set role service_role');
  const j = (await one("select public.hq_vg2_enqueue('account','my_items','wardrobe','r1') as id")).id;
  assert.equal((await one("select public.hq_vg2_enqueue('account','my_items','wardrobe','r2') as id")).id,j);
  await assert.rejects(db.query("select public.hq_vg2_enqueue('account','my_items','other','r1')"),/idempotency key conflict/);
  await assert.rejects(db.query("select public.hq_vg2_enqueue('account','checkout_pay','x','r3')"),/check constraint/i);
  const claim = (await one("select public.hq_vg2_claim('account',60) as lease")).lease;
  assert.equal(claim.id,j);
  assert.equal((await one("select public.hq_vg2_claim('account',60) as lease")).lease,null);
  assert.equal((await one("select public.hq_vg2_finish('account',$1,$2,429,false,300) as ok",[j,claim.token])).ok,true);
  assert.equal((await one("select public.hq_vg2_claim('account',60) as lease")).lease,null);
  const state = await one("select blocked,health,release_at>clock_timestamp() as future from public.hq_vg2_scopes where scope='account'");
  assert.deepEqual(state,{blocked:true,health:'rate_limited',future:true});
  // Force the cooldown/queued time to the past only in this disposable DB.
  await db.exec("update public.hq_vg2_scopes set release_at=clock_timestamp()-interval '1 second' where scope='account'; update public.hq_vg2_jobs set next_at=clock_timestamp()-interval '1 second' where id='"+j+"';");
  const second = (await one("select public.hq_vg2_claim('account',60) as lease")).lease;
  assert.equal(second.id,j);
  assert.notEqual(second.token,claim.token);
  assert.equal((await one("select public.hq_vg2_finish('account',$1,$2,200,true,null) as ok",[j,claim.token])).ok,false);
  assert.equal((await one("select public.hq_vg2_finish('account',$1,$2,200,false,null) as ok",[j,second.token])).ok,true);
  assert.equal((await one("select health from public.hq_vg2_scopes where scope='account'")).health,'invalid_response');
  const stageJob = (await one("select public.hq_vg2_enqueue('stage-account','my_items','wardrobe','r1') as id")).id;
  const stageLease = (await one("select public.hq_vg2_claim('stage-account',60) as lease")).lease;
  const stageParams = [stageJob,stageLease.token,JSON.stringify([{id:1,seller_id:42,price:'99.90',currency:'PLN',status:'active'}])];
  assert.equal((await one("select public.hq_vg2_finish('stage-account',$1,$2,200,true,null) as ok",stageParams.slice(0,2))).ok,false);
  await assert.rejects(db.query("select public.hq_vg2_stage_wardrobe('stage-account',$1,$2,42,clock_timestamp(),2,$3::jsonb)",stageParams),/incomplete staged wardrobe/);
  assert.equal((await one('select count(*)::int as n from public.hq_vg2_snapshots where job_id=$1',[stageJob])).n,0);
  await assert.rejects(db.query("select public.hq_vg2_stage_wardrobe('stage-account',$1,$2,43,clock_timestamp(),1,$3::jsonb)",stageParams),/invalid normalized listing/);
  assert.equal((await one('select count(*)::int as n from public.hq_vg2_snapshots where job_id=$1',[stageJob])).n,0);
  assert.equal((await one("select public.hq_vg2_stage_wardrobe('stage-account',$1,$2,42,clock_timestamp(),1,$3::jsonb) as ok",stageParams)).ok,true);
  assert.equal((await one('select count(*)::int as n from public.hq_vg2_snapshot_items where job_id=$1',[stageJob])).n,1);
  assert.equal((await one("select health from public.hq_vg2_scopes where scope='stage-account'")).health,'healthy');
  const photoJob=(await one("select public.hq_vg2_enqueue('photos','get_transaction','photo:123','p1') as id")).id;
  await one("select public.hq_vg2_enqueue('photos','get_transaction','photo:999','p2')");
  const photoLease=(await one("select public.hq_vg2_claim('photos',60,'get_transaction','photo:123') as lease")).lease;
  assert.equal(photoLease.id,photoJob);
  const digest='a'.repeat(64),photo=[{listing_id:'5',den_id:'DEN-1',ordinal:1,sha256:digest,mime:'image/png',bytes:100,key:`vg2/${photoJob}/5/${digest}.png`}];
  const photoArgs=[photoJob,photoLease.token,JSON.stringify(photo)];
  assert.equal((await one("select public.hq_vg2_finish('photos',$1,$2,200,true,null) as ok",photoArgs.slice(0,2))).ok,false);
  await assert.rejects(db.query("select public.hq_vg2_stage_photos('photos',$1,$2,'123',array['DEN-1','DEN-2'],$3::jsonb)",photoArgs),/incomplete or ambiguous/);
  assert.equal((await one('select count(*)::int as n from public.hq_vg2_photo_items where job_id=$1',[photoJob])).n,0);
  assert.equal((await one("select public.hq_vg2_stage_photos('photos',$1,$2,'123',array['DEN-1'],$3::jsonb) as ok",photoArgs)).ok,true);
  assert.equal((await one('select count(*)::int as n from public.hq_vg2_photo_items where job_id=$1',[photoJob])).n,1);
  await db.exec('reset role');
  console.log('Role isolation, service-role execution, cooldown, fencing, invalid-200, wardrobe and photo atomic staging checks passed');
} finally {
  await db.close();
}
