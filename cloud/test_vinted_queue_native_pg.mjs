/* Local native PostgreSQL 17 concurrency gate. No production configuration.
 * Usage: node this.mjs ABSOLUTE_TEST_DEPS_DIRECTORY
 * Pinned npm binaries/pg driver, disposable cluster bound only to loopback.
 */
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {mkdtemp,mkdir,readFile,writeFile,unlink} from 'node:fs/promises';
import {randomBytes} from 'node:crypto';
import {createServer} from 'node:net';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const run=promisify(execFile);
if(!process.argv[2])throw Error('Explicit isolated test dependencies directory required');
const deps=resolve(process.argv[2]);
const bin=join(deps,'node_modules','@embedded-postgres','windows-x64','native','bin');
const {default:pg}=await import(pathToFileURL(join(deps,'node_modules','pg','lib','index.js')).href);
const root=await mkdtemp(join(process.argv[3]||tmpdir(),'fadewell-vg2-pg17-'));
const data=join(root,'data'),log=join(root,'server.log'),pwfile=join(root,'pw');
const password=randomBytes(32).toString('hex');
await writeFile(pwfile,password+'\n',{mode:0o600});
const port=await new Promise((ok,fail)=>{const s=createServer();s.once('error',fail);s.listen(0,'127.0.0.1',()=>{const p=s.address().port;s.close(()=>ok(p));});});
const exe=(name,args)=>run(join(bin,name+'.exe'),args,{windowsHide:true,timeout:60000,maxBuffer:1024*1024});
let started=false,pool;
const one=async(db,sql,params=[]) => (await db.query(sql,params)).rows[0];
try{
  await mkdir(data);
  await exe('initdb',['-D',data,'-U','vg2test','--pwfile',pwfile,'--auth-host=scram-sha-256','--auth-local=scram-sha-256','--encoding=UTF8','--locale=C']);
  await exe('pg_ctl',['-D',data,'-l',log,'-o',`-h 127.0.0.1 -p ${port}`,'-w','start']);
  started=true;
  pool=new pg.Pool({host:'127.0.0.1',port,database:'postgres',user:'vg2test',password,max:12,connectionTimeoutMillis:5000,statement_timeout:10000});
  assert.match((await one(pool,'select version() as v')).v,/PostgreSQL 17\.6/);
  await pool.query('create role anon; create role authenticated; create role service_role bypassrls');
  await pool.query(await readFile(new URL('vinted_queue_postgres_draft.sql',import.meta.url),'utf8'));
  await pool.query(await readFile(new URL('vinted_queue_postgres_checks.sql',import.meta.url),'utf8'));
  console.log('Native PostgreSQL 17.6 schema and SQL checks passed');
  const jobs=await Promise.all(Array.from({length:12},(_,i)=>one(pool,"select public.hq_vg2_enqueue('race','my_items','wardrobe',$1) as id",['r'+i])));
  assert.equal(new Set(jobs.map(x=>x.id)).size,1);
  const claims=await Promise.all(Array.from({length:12},()=>one(pool,"select public.hq_vg2_claim('race',60) as lease")));
  const accepted=claims.map(x=>x.lease).filter(Boolean);assert.equal(accepted.length,1);
  const lease=accepted[0];
  const payload=JSON.stringify([{id:1,seller_id:42,price:'25.00',currency:'PLN',status:'active'}]);
  const finishes=await Promise.all(Array.from({length:8},()=>one(pool,"select public.hq_vg2_stage_wardrobe('race',$1,$2,42,clock_timestamp(),1,$3::jsonb) as ok",[lease.id,lease.token,payload])));
  assert.equal(finishes.filter(x=>x.ok).length,1);
  assert.equal((await one(pool,'select count(*)::int as n from public.hq_vg2_snapshot_items where job_id=$1',[lease.id])).n,1);
  assert.equal((await one(pool,"select health from public.hq_vg2_scopes where scope='race'")).health,'healthy');
  console.log('12 simultaneous enqueues, 12 claims and 8 finalizations: one job, one lease, one atomic snapshot');
  await one(pool,"select public.hq_vg2_enqueue('deny','my_items','wardrobe','a')");
  const denied=(await one(pool,"select public.hq_vg2_claim('deny',60) as lease")).lease;
  await one(pool,"select public.hq_vg2_enqueue('deny','get_transaction','photo','b')");
  assert.equal((await one(pool,"select public.hq_vg2_finish('deny',$1,$2,403,false,null) as ok",[denied.id,denied.token])).ok,true);
  const deniedClaims=await Promise.all(Array.from({length:10},()=>one(pool,"select public.hq_vg2_claim('deny',60) as lease")));
  assert(deniedClaims.every(x=>x.lease===null));
  assert.equal((await one(pool,"select count(*)::int as n from public.hq_vg2_jobs where scope='deny' and state='queued'")).n,1);
  console.log('403 latch rejects 10 concurrent claims, queued photo remains');
  const conn=await pool.connect();try{await conn.query('set role authenticated');await assert.rejects(conn.query('select * from public.hq_vg2_jobs'),/permission denied/i);await conn.query('reset role');}finally{conn.release();}
  console.log('Role isolation verified');
}finally{
  if(pool)await pool.end();
  if(started)await exe('pg_ctl',['-D',data,'-m','fast','-w','stop']);
  await unlink(pwfile).catch(()=>{});
}
