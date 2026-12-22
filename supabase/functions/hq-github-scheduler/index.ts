const projectUrl = Deno.env.get('SUPABASE_URL')!;
const cronSecret = Deno.env.get('VINTED_COLLECTOR_CRON_SECRET')!;
const githubToken = Deno.env.get('GITHUB_WORKFLOW_DISPATCH_TOKEN')!;
const repository = 'PanDory1992/fadewell-hq';
// Allowed dispatches: name -> workflow file and the fixed inputs it runs with.
// This is the only scheduler of the Vinted work (pg_cron calls it):
// vinted-cloud-sync.yml "scheduled" (:07) and "retry" (:32, only when the :07
// read did not land), Storefront, the Vinted Center worker and pending
// purchase photos. Night slots are decided in the database.
const workflows = new Map<string, { file: string; inputs: Record<string, string> | null }>([
  ['storefront-sync.yml', { file: 'storefront-sync.yml', inputs: null }],
  ['gmail-sync-watchdog.yml', { file: 'gmail-sync-watchdog.yml', inputs: null }],
  ['vinted-cloud-sync.yml', { file: 'vinted-cloud-sync.yml', inputs: { mode: 'scheduled' } }],
  ['vinted-cloud-sync-retry', { file: 'vinted-cloud-sync.yml', inputs: { mode: 'retry' } }],
  ['vinted-gateway-tool.yml', { file: 'vinted-gateway-tool.yml', inputs: null }],
  ['purchase-photo-capture.yml', { file: 'purchase-photo-capture.yml', inputs: null }],
]);

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' },
});

async function sameSecret(left: string, right: string) {
  if (!left || !right) return false;
  const encoder = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest('SHA-256', encoder.encode(left)),
    crypto.subtle.digest('SHA-256', encoder.encode(right)),
  ]);
  return new Uint8Array(a).every((value, index) => value === new Uint8Array(b)[index]);
}

Deno.serve(async request => {
  if (request.method !== 'POST') return json({ error: 'Method not allowed.' }, 405);
  const supplied = (request.headers.get('authorization') || '').replace(/^Bearer\s+/i, '');
  if (!await sameSecret(supplied, cronSecret)) return json({ error: 'Forbidden.' }, 403);
  if (!githubToken) return json({ error: 'GitHub workflow token is not configured.' }, 503);

  const payload = await request.json().catch(() => ({}));
  const workflow = String(payload?.workflow || '');
  const target = workflows.get(workflow);
  if (!target) return json({ error: 'Unsupported workflow.' }, 400);

  const response = await fetch(
    `https://api.github.com/repos/${repository}/actions/workflows/${target.file}/dispatches`,
    {
      method: 'POST',
      headers: {
        accept: 'application/vnd.github+json',
        authorization: `Bearer ${githubToken}`,
        'content-type': 'application/json',
        'user-agent': 'fadewell-hq-supabase-scheduler',
        'x-github-api-version': '2022-11-28',
      },
      body: JSON.stringify(target.inputs ? { ref: 'main', inputs: target.inputs } : { ref: 'main' }),
      signal: AbortSignal.timeout(15_000),
    },
  ).catch(error => new Response(String(error), { status: 599 }));

  if (!response.ok) {
    const detail = (await response.text()).replace(/\s+/g, ' ').slice(0, 500);
    return json({ error: `GitHub workflow dispatch HTTP ${response.status}: ${detail}` }, 502);
  }
  return json({ dispatched: true, workflow, scheduler: projectUrl }, 202);
});
