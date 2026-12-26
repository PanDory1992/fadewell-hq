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
  if (payload?.action === 'unstick') return json({ cancelled: await unstickRuns() });
  if (payload?.action === 'safety') return json(await safety(payload?.paused === true));
  if (payload?.action === 'safety_report') return json(await report(await safetyState()));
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

// Runs of these workflows that GitHub never gave a machine to (no step started
// after 8 minutes) hold the shared concurrency group and block the queue
// (24.12.2026: a stuck run blocked the relist previews for 20 minutes). They
// did nothing on Vinted, so cancelling them is safe; the database re-wakes
// whatever was waiting. Called by pg_cron every 5 minutes.
const watched = new Set(['vinted-gateway-tool.yml', 'vinted-cloud-sync.yml', 'purchase-photo-capture.yml',
  'vinted-order-reconcile.yml', 'storefront-sync.yml']);
const stuckAfterMs = 8 * 60 * 1000;

async function github(path: string, init: RequestInit = {}) {
  return fetch(`https://api.github.com/repos/${repository}${path}`, {
    ...init,
    headers: {
      accept: 'application/vnd.github+json',
      authorization: `Bearer ${githubToken}`,
      'user-agent': 'fadewell-hq-supabase-scheduler',
      'x-github-api-version': '2022-11-28',
    },
    signal: AbortSignal.timeout(15_000),
  });
}

async function unstickRuns(): Promise<number[]> {
  const cancelled: number[] = [];
  for (const status of ['in_progress', 'queued']) {
    const listed = await github(`/actions/runs?status=${status}&per_page=30`);
    if (!listed.ok) continue;
    for (const run of (await listed.json()).workflow_runs || []) {
      if (!watched.has(String(run.path || '').split('/').pop())) continue;
      const jobsResponse = await github(`/actions/runs/${run.id}/jobs`);
      if (!jobsResponse.ok) continue;
      const jobs = (await jobsResponse.json()).jobs || [];
      const stuck = jobs.length > 0 && jobs.every((job: { steps?: unknown[]; started_at?: string; created_at?: string }) =>
        (job.steps || []).length === 0 && Date.now() - Date.parse(job.started_at || job.created_at || run.created_at) > stuckAfterMs);
      if (!stuck) continue;
      const forced = await github(`/actions/runs/${run.id}/force-cancel`, { method: 'POST' });
      if (forced.ok) cancelled.push(run.id);
    }
  }
  return cancelled;
}

// Hot button (26.12.2026): paused -> cancel every Vinted account run that is queued
// or running and switch the nightly order reconcile off; resumed -> switch it on.
// The public storefront read is not touched.
async function safety(paused: boolean) {
  const cancelled: number[] = [];
  if (paused) {
    for (const status of ['in_progress', 'queued', 'waiting', 'pending']) {
      const listed = await github(`/actions/runs?status=${status}&per_page=50`);
      if (!listed.ok) continue;
      for (const run of (await listed.json()).workflow_runs || []) {
        const file = String(run.path || '').split('/').pop();
        if (!watched.has(file) || file === 'storefront-sync.yml') continue;
        const done = await github(`/actions/runs/${run.id}/cancel`, { method: 'POST' });
        if (done.ok || done.status === 409) cancelled.push(run.id);
      }
    }
  }
  const toggled = await github(`/actions/workflows/vinted-order-reconcile.yml/${paused ? 'disable' : 'enable'}`, { method: 'PUT' });
  // Self-check (27.12.2026): read back what GitHub now says and report it to HQ.
  if (paused && cancelled.length) await new Promise(resolve => setTimeout(resolve, 8_000));
  const state = await safetyState();
  await report({ ...state, cancelled: cancelled.length, toggle: toggled.ok ? 'ok' : `HTTP ${toggled.status}` });
  return { paused, cancelled, reconcile: toggled.ok ? (paused ? 'disabled' : 'enabled') : `HTTP ${toggled.status}`, state };
}

// Current GitHub side of the switch: the nightly reconcile's state and how many
// Vinted account runs are still queued or running (the storefront is not counted).
async function safetyState() {
  const workflow = await github('/actions/workflows/vinted-order-reconcile.yml');
  const reconcile_state = workflow.ok ? String((await workflow.json()).state || 'unknown') : `HTTP ${workflow.status}`;
  let running = 0;
  for (const status of ['in_progress', 'queued', 'waiting', 'pending']) {
    const listed = await github(`/actions/runs?status=${status}&per_page=50`);
    if (!listed.ok) continue;
    for (const run of (await listed.json()).workflow_runs || []) {
      const file = String(run.path || '').split('/').pop();
      if (watched.has(file) && file !== 'storefront-sync.yml') running += 1;
    }
  }
  return { reconcile_state, running, read_at: new Date().toISOString() };
}

async function report(result: Record<string, unknown>) {
  const serviceKey = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY');
  if (!serviceKey) return { ...result, reported: false };
  const sent = await fetch(`${projectUrl}/rest/v1/rpc/report_hq_vinted_safety_github`, {
    method: 'POST',
    headers: { apikey: serviceKey, authorization: `Bearer ${serviceKey}`, 'content-type': 'application/json' },
    body: JSON.stringify({ p_result: result }),
    signal: AbortSignal.timeout(10_000),
  }).catch(() => null);
  return { ...result, reported: !!sent?.ok };
}
