// Staging-only entrypoint. DO NOT deploy before the migration and access gates.
// Reuses the live HQ is_hq_owner RPC boundary, but never dispatches Vinted.
import {ownerHandler} from './handler.mjs';

const projectUrl = Deno.env.get('SUPABASE_URL') || '';
const serviceKey = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') || '';
const scope = Deno.env.get('HQ_VG2_SCOPE') || '';
const enabled = Deno.env.get('HQ_VG2_STAGING_ENABLED') === 'true' &&
  /^[a-zA-Z0-9:_-]{1,128}$/.test(scope) && Boolean(projectUrl && serviceKey);

async function verifyOwner(authorization: string): Promise<boolean> {
  if (!projectUrl || !serviceKey) throw Error('missing auth configuration');
  const res = await fetch(`${projectUrl}/rest/v1/rpc/is_hq_owner`, {
    method:'POST', headers:{apikey:serviceKey,authorization,'content-type':'application/json'},
    body:'{}', signal:AbortSignal.timeout(10000),
  });
  if(res.status===401||res.status===403)return false;
  if(!res.ok)throw Error('owner RPC unavailable');
  return (await res.json())===true;
}

async function serviceRequest(path: string, init?: RequestInit) {
  const res = await fetch(`${projectUrl}/rest/v1/${path}`, {
    ...init, headers:{apikey:serviceKey,authorization:`Bearer ${serviceKey}`,'content-type':'application/json'},
    signal:AbortSignal.timeout(10000),
  });
  if(!res.ok)throw Error('gateway storage error');
  return await res.json();
}

async function getState() {
  const scopes=new URLSearchParams({select:'health,blocked,release_at,last_success,last_error',scope:`eq.${scope}`,limit:'1'});
  const jobs=new URLSearchParams({select:'id,capability,state,created_at,next_at,attempts,error',scope:`eq.${scope}`,order:'created_at.desc',limit:'20'});
  const [health,queue]=await Promise.all([serviceRequest(`hq_vg2_scopes?${scopes}`),serviceRequest(`hq_vg2_jobs?${jobs}`)]);
  if(!Array.isArray(health)||!Array.isArray(queue))throw Error('invalid state');
  return {health:health[0]??null,jobs:queue};
}

async function enqueueWardrobe(requestKey: string) {
  return await serviceRequest('rpc/hq_vg2_enqueue',{
    method:'POST',body:JSON.stringify({p_scope:scope,p_capability:'my_items',p_work_key:'wardrobe',p_request_key:requestKey}),
  });
}

Deno.serve(ownerHandler({enabled,verifyOwner,getState,enqueueWardrobe}));
