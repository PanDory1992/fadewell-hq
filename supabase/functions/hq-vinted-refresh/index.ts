import {createClient} from 'npm:@supabase/supabase-js@2';

const projectUrl = Deno.env.get('SUPABASE_URL')!;
const serviceKey = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!;
const githubToken = Deno.env.get('GITHUB_WORKFLOW_DISPATCH_TOKEN');
const db = createClient(projectUrl, serviceKey, { auth: { persistSession: false } });
const cors = {
  'access-control-allow-origin': 'https://hq.fadewell.eu',
  'access-control-allow-headers': 'authorization, apikey, content-type, x-client-info',
  'access-control-allow-methods': 'POST, OPTIONS',
  'content-type': 'application/json'
};
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: cors });
const github = (path: string, init: RequestInit = {}) => fetch(`https://api.github.com${path}`, {
  ...init,
  headers: {
    Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28',
    Authorization: `Bearer ${githubToken}`,
    ...(init.headers || {})
  }
});

Deno.serve(async (request) => {
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
  if (request.method !== 'POST') return reply({ error: 'Method not allowed.' }, 405);
  const authorization = request.headers.get('authorization') || '';
  if (!/^Bearer\s+.+/i.test(authorization)) return reply({ error: 'Authentication is required.' }, 401);

  const ownerCheck = await fetch(`${projectUrl}/rest/v1/rpc/is_hq_owner`, {
    method: 'POST', headers: { apikey: serviceKey, authorization, 'content-type': 'application/json' }, body: '{}'
  });
  if (!ownerCheck.ok || !(await ownerCheck.json())) return reply({ error: 'HQ owner access is required.' }, 403);
  if (!githubToken) return reply({ error: 'Manual collector trigger is not configured.' }, 503);

  const body = await request.json().catch(() => ({})) as { status_only?: boolean; since?: string };
  // Hot button: while HQ traffic on the Vinted account is paused, no manual read starts.
  if (!body.status_only) {
    const { data: safety } = await db.from('hq_vinted_safety').select('paused').eq('id', true).maybeSingle();
    if (safety?.paused) return reply({ status: 'paused' });
  }

  const active = await github('/repos/PanDory1992/fadewell-hq/actions/workflows/vinted-cloud-sync.yml/runs?per_page=20');
  if (!active.ok) return reply({ error: 'Could not inspect collector status.' }, 502);
  const runs = (await active.json()).workflow_runs || [];
  if (body.status_only) {
    const since = body.since ? new Date(body.since).getTime() - 30000 : 0;
    const run = runs.find((candidate: { created_at: string }) => new Date(candidate.created_at).getTime() >= since);
    if (!run) return reply({ status: 'pending' });
    return reply({ status: run.status, conclusion: run.conclusion, run_url: run.html_url, created_at: run.created_at });
  }

  const { data: recentManual, error: recentManualError } = await db
    .from('hq_collector_runs')
    .select('started_at')
    .eq('collector_key', 'vinted_live')
    .eq('source', 'GITHUB_MANUAL')
    .order('started_at', { ascending: false })
    .limit(1)
    .maybeSingle();
  if (recentManualError) return reply({ error: 'Could not check the manual refresh cooldown.' }, 502);
  const lastManualAt = recentManual?.started_at ? new Date(recentManual.started_at).getTime() : 0;
  const cooldownMs = 10 * 60 * 1000;
  if (lastManualAt && Date.now() - lastManualAt < cooldownMs) {
    return reply({ status: 'cooldown', retry_at: new Date(lastManualAt + cooldownMs).toISOString() });
  }
  const activeRun = runs.find((run: { status: string; html_url: string }) => run.status !== 'completed');
  if (activeRun) return reply({ status: 'already_running', run_url: activeRun.html_url, requested_at: activeRun.created_at });

  const requestedAt = new Date().toISOString();
  const dispatched = await github('/repos/PanDory1992/fadewell-hq/actions/workflows/vinted-cloud-sync.yml/dispatches', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ ref: 'main' })
  });
  if (!dispatched.ok) return reply({ error: 'Could not start collector.' }, 502);
  return reply({ status: 'started', requested_at: requestedAt }, 202);
});
