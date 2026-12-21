/* Owner-facing Gateway v2 request boundary. No Vinted calls. This module
 * only orchestrates trusted, injected auth/DB dependencies. Default disabled.
 */
const headers = {
  'access-control-allow-origin':'https://hq.fadewell.eu',
  'access-control-allow-headers':'authorization, apikey, content-type, x-client-info',
  'access-control-allow-methods':'POST, OPTIONS',
  'content-type':'application/json; charset=utf-8',
  'cache-control':'no-store',
};
const reply=(body,status=200)=>new Response(JSON.stringify(body),{status,headers});
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const healthFields=['health','blocked','release_at','last_success','last_error'];
const jobFields=['id','capability','state','created_at','next_at','attempts','error'];
const project=(obj,fields)=>obj===null?null:Object.fromEntries(fields.filter(k=>Object.hasOwn(obj,k)).map(k=>[k,obj[k]]));

export function ownerHandler({enabled=false, verifyOwner, getState, enqueueWardrobe}) {
  return async request=>{
    if(request.method==='OPTIONS')return new Response(null,{status:204,headers});
    if(request.method!=='POST')return reply({error:'method_not_allowed'},405);
    const auth=request.headers.get('authorization')||'';
    if(!/^Bearer\s+\S+$/i.test(auth))return reply({error:'authentication_required'},401);
    let owner;
    try { owner=await verifyOwner(auth); } catch { return reply({error:'authorization_unavailable'},503); }
    if(owner!==true)return reply({error:'owner_required'},403);
    if(enabled!==true)return reply({mode:'DISABLED',error:'gateway_not_enabled'},503);
    let body;
    try {
      const length=request.headers.get('content-length');
      if(length!==null&&Number(length)>2048)return reply({error:'payload_too_large'},413);
      // Limit streamed bytes too; Content-Length can be missing or false.
      if(!request.body)return reply({error:'invalid_request'},400);
      const reader=request.body.getReader();const parts=[];let total=0;
      for(;;){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;
        if(total>2048){await reader.cancel();return reply({error:'payload_too_large'},413);} parts.push(value);}
      const bytes=new Uint8Array(total);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.byteLength;}
      body=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
    } catch { return reply({error:'invalid_request'},400); }
    if(!body||typeof body!=='object'||Array.isArray(body))return reply({error:'invalid_request'},400);
    try {
      if(body.action==='status'&&Object.keys(body).length===1){
        const state=await getState();
        return reply({mode:'STAGING',health:project(state.health,healthFields),jobs:state.jobs.map(j=>project(j,jobFields))});
      }
      if(body.action==='refresh'&&Object.keys(body).length===2&&typeof body.request_key==='string'&&uuid.test(body.request_key)){
        // Account scope and capability are server configuration, never input.
        const job=await enqueueWardrobe(body.request_key);
        if(typeof job!=='string'||!uuid.test(job))throw Error('invalid job');
        return reply({mode:'STAGING',job_id:job,status:'accepted',external_execution_confirmed:false},202);
      }
      return reply({error:'unsupported_action'},400);
    } catch { return reply({error:'gateway_storage_unavailable'},503); }
  };
}
