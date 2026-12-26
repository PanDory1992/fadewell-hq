// Vinted Center: owner-only queue for the 60 figurophobia/vinted-mcp tools.
// The owner's call is stored in hq_vinted_gateway_calls and the GitHub worker
// (vinted-gateway-tool.yml) runs it with the shared Gateway session. Read
// tools run live; writes, automations and checkout are blocked in the worker.
// action 'wake' starts the same worker for the owner's relist jobs, which are
// created and limited by owner-checked RPCs (hq_vinted_relist_jobs).
import {createClient} from 'npm:@supabase/supabase-js@2';

const projectUrl = Deno.env.get('SUPABASE_URL')!;
const serviceKey = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!;
const githubToken = Deno.env.get('GITHUB_WORKFLOW_DISPATCH_TOKEN');
const db = createClient(projectUrl, serviceKey, { auth: { persistSession: false } });
const capabilities = new Set([
  'block_user', 'checkout_pay', 'checkout_prepare', 'checkout_status', 'counter_offer', 'delete_conversation',
  'delete_draft', 'delete_item', 'delete_message', 'edit_item', 'find_brand', 'find_city',
  'get_conversation', 'get_item', 'get_offer_constraints', 'get_offer_status', 'get_seller', 'get_transaction',
  'item_stats', 'list_categories', 'list_favorites', 'list_inbox', 'list_item_likers', 'list_notifications',
  'list_purchases', 'list_sales', 'list_saved_searches', 'listing_from_photos', 'listing_options', 'mark_conversation_read',
  'message_all_likers', 'my_items', 'negotiate_offer', 'offer_to_liker', 'pause_item', 'pickup_points',
  'publish_draft', 'publish_item', 'relist_item', 'reserve_item', 'respond_offer', 'save_search',
  'search', 'search_filters', 'seller_items', 'send_message', 'send_offer', 'session_status',
  'set_bundle_discounts', 'set_favorite', 'set_holiday_mode', 'similar_items', 'suggest', 'suggest_category',
  'toggle_follow', 'unread_count', 'update_draft', 'update_profile', 'wallet', 'whoami',
]);
const cors = {
  'access-control-allow-origin': 'https://hq.fadewell.eu',
  'access-control-allow-headers': 'authorization, apikey, content-type, x-client-info',
  'access-control-allow-methods': 'POST, OPTIONS',
  'content-type': 'application/json',
};
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: cors });
const github = (path: string, init: RequestInit = {}) => fetch(`https://api.github.com${path}`, {
  ...init,
  headers: { Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28', Authorization: `Bearer ${githubToken}`, ...(init.headers || {}) },
});

Deno.serve(async request => {
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
  if (request.method !== 'POST') return reply({ error: 'Method not allowed.' }, 405);
  const authorization = request.headers.get('authorization') || '';
  if (!/^Bearer\s+.+/i.test(authorization)) return reply({ error: 'Authentication is required.' }, 401);
  const ownerCheck = await fetch(`${projectUrl}/rest/v1/rpc/is_hq_owner`, {
    method: 'POST', headers: { apikey: serviceKey, authorization, 'content-type': 'application/json' }, body: '{}',
  });
  if (!ownerCheck.ok || !(await ownerCheck.json())) return reply({ error: 'HQ owner access is required.' }, 403);
  const { data: user } = await db.auth.getUser(authorization.replace(/^Bearer\s+/i, ''));

  const body = await request.json().catch(() => ({})) as { action?: string; capability?: string; arguments?: unknown };
  if (body.action === 'login_ticket') {
    // One-time ticket for RUN_VINTED_GATEWAY_LOGIN.cmd (fadewell-login://), valid 20 minutes.
    const bytes = crypto.getRandomValues(new Uint8Array(32));
    const ticket = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(ticket))))
      .map(b => b.toString(16).padStart(2, '0')).join('');
    const expires = new Date(Date.now() + 20 * 60 * 1000).toISOString();
    const { error } = await db.from('hq_vinted_login_tickets').insert({ token_hash: hash, created_by: user?.user?.id ?? null, expires_at: expires });
    if (error) return reply({ error: 'Could not create a login ticket.' }, 500);
    return reply({ ticket, expires_at: expires, url: `fadewell-login://start/?ticket=${ticket}` });
  }
  if (body.action === 'health') {
    const [session, runs] = await Promise.all([
      db.from('hq_vinted_gateway_session').select('refresh_iat,updated_at,upstream_sha,updated_by,source').eq('id', 'primary').maybeSingle(),
      db.from('hq_collector_runs').select('source,status,started_at,completed_at,item_count,error').order('started_at', { ascending: false }).limit(8),
    ]);
    return reply({
      session: session.data ? { refreshed_at: new Date(Number(session.data.refresh_iat) * 1000).toISOString(), saved_at: session.data.updated_at, upstream: session.data.upstream_sha, by: session.data.updated_by } : null,
      last_whoami: (await db.from('hq_vinted_gateway_calls').select('state,error,finished_at').eq('capability', 'whoami').not('finished_at', 'is', null).order('finished_at', { ascending: false }).limit(1).maybeSingle()).data,
      collector_runs: runs.data || [],
    });
  }

  if (body.action === 'wake') {
    // The owner queued a relist preview or confirmation (RPCs with their own
    // limits); start the worker that drains both queues.
    if (!githubToken) return reply({ error: 'Gateway worker trigger is not configured.' }, 503);
    const started = await wakeWorker();
    return reply({ ok: true, started, paused: !started && (await db.from('hq_vinted_safety').select('paused').eq('id', true).maybeSingle()).data?.paused === true }, 202);
  }

  const capability = String(body.capability || '');
  if (!capabilities.has(capability)) return reply({ error: 'Unknown tool.' }, 400);
  const args = body.arguments ?? {};
  if (typeof args !== 'object' || Array.isArray(args) || JSON.stringify(args).length > 12000) return reply({ error: 'Arguments must be a small JSON object.' }, 400);
  if (!githubToken) return reply({ error: 'Gateway worker trigger is not configured.' }, 503);

  const { count } = await db.from('hq_vinted_gateway_calls').select('id', { count: 'exact', head: true }).in('state', ['QUEUED', 'RUNNING']);
  if ((count || 0) >= 20) return reply({ error: 'Za dużo oczekujących wywołań. Poczekaj na ich zakończenie.' }, 429);
  const { data: call, error } = await db.from('hq_vinted_gateway_calls')
    .insert({ capability, arguments: args, requested_by: user?.user?.id ?? null }).select('id,state,requested_at').single();
  if (error) return reply({ error: 'Could not queue the call.' }, 500);

  if (!(await wakeWorker())) return reply({ ...call, warning: 'Queued, but the worker did not start; it will run with the next call.' }, 202);
  return reply(call, 202);
});

async function wakeWorker(): Promise<boolean> {
  // Hot button: while Vinted traffic is paused, nothing wakes the worker (calls wait).
  const { data: safety } = await db.from('hq_vinted_safety').select('paused').eq('id', true).maybeSingle();
  if (safety?.paused) return false;
  const runs = await github('/repos/PanDory1992/fadewell-hq/actions/workflows/vinted-gateway-tool.yml/runs?status=queued&per_page=1');
  const queued = runs.ok ? ((await runs.json()).total_count || 0) : 0;
  if (queued) return true;
  const dispatched = await github('/repos/PanDory1992/fadewell-hq/actions/workflows/vinted-gateway-tool.yml/dispatches', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ ref: 'main' }),
  });
  return dispatched.ok;
}
