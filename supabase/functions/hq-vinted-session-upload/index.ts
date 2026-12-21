// Receives a fresh Vinted session from RUN_VINTED_GATEWAY_LOGIN.cmd (upstream
// `vinted login --wizard` on the owner's computer). Authorized only by a
// one-time ticket that the owner created with the HQ button (20 minutes).
// The session must belong to the FADEWELL account; it is stored in Supabase
// Vault (put_hq_vinted_gateway_session) and verified at once with whoami.
import {createClient} from 'npm:@supabase/supabase-js@2';

const projectUrl = Deno.env.get('SUPABASE_URL')!;
const serviceKey = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!;
const githubToken = Deno.env.get('GITHUB_WORKFLOW_DISPATCH_TOKEN');
const accountId = Deno.env.get('VINTED_USER_ID') || '271911480';
const db = createClient(projectUrl, serviceKey, { auth: { persistSession: false } });
const KEEP = new Set(['access_token_web', 'refresh_token_web', '_vinted_fr_session', 'anon_id', 'datadome', 'cf_clearance', '__cf_bm', 'v_udt', 'v_sid', 'v_uid']);
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

function claims(token: unknown): Record<string, unknown> {
  try {
    const part = String(token).split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(atob(part + '='.repeat((4 - part.length % 4) % 4)));
  } catch { return {}; }
}

Deno.serve(async request => {
  if (request.method !== 'POST') return reply({ error: 'Method not allowed.' }, 405);
  const raw = await request.text();
  if (raw.length > 65536) return reply({ error: 'Too large.' }, 413);
  let body: { ticket?: string; session?: { domain?: string; source?: string; cookies?: Record<string, unknown> } };
  try { body = JSON.parse(raw); } catch { return reply({ error: 'Invalid JSON.' }, 400); }
  const ticket = String(body.ticket || '');
  if (!/^[A-Za-z0-9_-]{30,100}$/.test(ticket)) return reply({ error: 'Invalid ticket.' }, 403);
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(ticket))))
    .map(b => b.toString(16).padStart(2, '0')).join('');
  const { data: used } = await db.from('hq_vinted_login_tickets').update({ used_at: new Date().toISOString() })
    .eq('token_hash', hash).is('used_at', null).gt('expires_at', new Date().toISOString()).select('token_hash');
  if (!used || used.length !== 1) return reply({ error: 'Ticket expired or already used. Click the button in HQ again.' }, 403);

  const session = body.session || {};
  if ((session.domain || 'pl') !== 'pl') return reply({ error: 'Session is not for vinted.pl.' }, 400);
  const cookies: Record<string, string> = {};
  for (const [name, value] of Object.entries(session.cookies || {})) {
    if (KEEP.has(name) && typeof value === 'string' && value && value.length < 8000) cookies[name] = value;
  }
  const access = claims(cookies.access_token_web), refresh = claims(cookies.refresh_token_web);
  if (!cookies.refresh_token_web) return reply({ error: 'Session has no refresh token.' }, 400);
  const subject = String(access.sub ?? refresh.sub ?? '');
  if (subject !== accountId) return reply({ error: 'Session belongs to another Vinted account.' }, 403);
  const iat = Number(refresh.iat || access.iat || Math.floor(Date.now() / 1000));
  const { error } = await db.rpc('put_hq_vinted_gateway_session', {
    p_session: { domain: 'pl', source: 'wizard', cookies, upstream: '8dd96238c67c134cfd0fe96305264089b00b62ed' },
    p_refresh_iat: iat, p_by: 'hq-relogin', p_new_login: true, p_sealed: null,
  });
  if (error) return reply({ error: 'Could not store the session.' }, 500);

  const { data: call } = await db.from('hq_vinted_gateway_calls').insert({ capability: 'whoami', arguments: {} }).select('id').single();
  if (githubToken) {
    await fetch('https://api.github.com/repos/PanDory1992/fadewell-hq/actions/workflows/vinted-gateway-tool.yml/dispatches', {
      method: 'POST',
      headers: { Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28', Authorization: `Bearer ${githubToken}`, 'content-type': 'application/json' },
      body: JSON.stringify({ ref: 'main' }),
    }).catch(() => null);
  }
  return reply({ ok: true, verification_call: call?.id ?? null });
});
