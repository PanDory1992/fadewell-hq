import assert from 'node:assert/strict';
import {ownerHandler} from './handler.mjs';

const UUID='12345678-1234-1234-1234-123456789abc';
let writes=0,reads=0,checks=0;
const deps={enabled:true,verifyOwner:async t=>{checks++;return t==='Bearer valid';},
  getState:async()=>{reads++;return {health:{health:'access_denied',blocked:true,token:'secret'},jobs:[{id:UUID,state:'queued',token:'secret',work_key:'private'}]};},
  enqueueWardrobe:async key=>{assert.equal(key,UUID);writes++;return UUID;}};
const handler=ownerHandler(deps);
const req=(body,token='Bearer valid')=>new Request('https://example.invalid/',{method:'POST',headers:{authorization:token},body:JSON.stringify(body)});

assert.equal((await handler(req({action:'status'},''))).status,401);
assert.equal((await handler(req({action:'refresh',request_key:UUID},'Bearer foreign'))).status,403);
assert.equal(writes,0);assert.equal(reads,0);
assert.equal((await ownerHandler({...deps,enabled:false})(req({action:'refresh',request_key:UUID}))).status,503);
assert.equal((await ownerHandler({...deps,verifyOwner:async()=>({owner:true})})(req({action:'status'}))).status,403);
assert.equal((await handler(req({action:'refresh',request_key:UUID,scope:'user-supplied'}))).status,400);
assert.equal((await handler(req({action:'checkout_pay',request_key:UUID}))).status,400);
assert.equal((await handler(req({action:'status',extra:'x'.repeat(3000)}))).status,413);
assert.equal(writes,0);
const status=await handler(req({action:'status'}));
assert.equal(status.status,200);assert.equal(status.headers.get('cache-control'),'no-store');
const view=await status.json();assert.equal(view.health.blocked,true);assert.equal(view.health.token,undefined);assert.equal(view.jobs[0].token,undefined);assert.equal(view.jobs[0].work_key,undefined);
const refreshed=await handler(req({action:'refresh',request_key:UUID}));
assert.equal(refreshed.status,202);assert.equal((await refreshed.json()).external_execution_confirmed,false);assert.equal(writes,1);
const failed=await ownerHandler({...deps,enqueueWardrobe:async()=>{throw Error('secret db diagnostic');}})(req({action:'refresh',request_key:UUID}));
assert.equal(failed.status,503);assert.equal((await failed.json()).error,'gateway_storage_unavailable');
console.log('Owner authorization, disabled mode, bounded request, allowlist, response redaction and enqueue checks passed');
