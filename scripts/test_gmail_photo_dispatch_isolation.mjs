import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { stripTypeScriptTypes } from 'node:module';
import vm from 'node:vm';

const source = await readFile(new URL('../supabase/functions/hq-gmail-ingest/index.ts', import.meta.url), 'utf8');
const owner = source.match(/payload\.email !== '([^']+)'/)[1];
const js = stripTypeScriptTypes(source.replace(/^import [^\n]+;\n/gm, ''), { mode: 'transform' });
const oldest = '2025-01-01T10:02:00Z';
const msg = { gmail_message_id: 'fixture-message', gmail_thread_id: 'fixture-thread', sender: 'no-reply@vinted.pl', subject: 'Fixture', received_at: '2025-01-01T10:00:00Z', body: 'Synthetic fixture' };
const json = (body, status = 200) => Response.json(body, { status });

async function run(options = {}) {
  const calls = [], warnings = [];
  let handle;
  const fetch = async (input, init) => {
    const u = new URL(String(input)), path = u.pathname.replace('/rest/v1/', '');
    const method = init.method ?? 'GET', body = init.body ? JSON.parse(init.body) : null;
    calls.push({ path, method, body });
    if (u.host === 'api.github.com') {
      assert.ok(init.signal instanceof AbortSignal);
      if (options.dispatch === 'timeout') throw new DOMException('timeout', 'TimeoutError');
      return options.dispatch === 'reject' ? json({ message: 'fixture rejection' }, 503) : new Response(null, { status: 204 });
    }
    assert.equal(u.host, 'supabase.invalid');
    if (path === 'hq_email_sync_state') return json({});
    if (path === 'hq_email_sync_runs') return method === 'POST' ? json([{ id: 'fixture-run' }]) : json({});
    if (path === 'hq_ledger_items') return options.ledgerError ? json({}, 503) : json([]);
    if (path === 'rpc/apply_hq_gmail_intake') return json({ state: 'AUTO_APPLIED', item_id: 'DEN-1' });
    if (['rpc/record_hq_gmail_evidence', 'rpc/match_hq_sourcing_photos', 'rpc/reconcile_hq_vinted_transaction_message'].includes(path)) return json({});
    if (path === 'hq_purchase_photo_ingest_jobs') {
      if (method === 'POST') return options.enqueueError ? json({}, 503) : json({});
      if (options.lookup === 'failure') return json({}, 503);
      if (options.lookup === 'empty') return json([]);
      if (options.lookup === 'invalid') return json({});
      return json([{ created_at: oldest }]);
    }
    throw new Error('Unmocked route ' + path);
  };
  vm.runInNewContext(js, {
    URL, Response, Request, AbortSignal, TextEncoder, crypto: globalThis.crypto, fetch,
    createRemoteJWKSet: () => null,
    jwtVerify: async () => ({ payload: { email: owner, email_verified: true } }),
    VINTED_PARSER_VERSION: 'fixture', nonEmptyLines: s => s.split('\n').filter(Boolean),
    parseVintedMail: () => ({ event_type: 'PURCHASE_CONFIRMED', item_title: 'Fixture jeans', amount: 20, transaction_id: '42', bundle_items: [], fields: {} }),
    Deno: { env: { get: key => key === 'SUPABASE_URL' ? 'https://supabase.invalid' : 'mock-token' }, serve: fn => { handle = fn; } },
    console: { warn: (...args) => warnings.push(args), error: () => {} },
  }, { filename: 'hq-gmail-ingest/index.ts' });
  const response = await handle(new Request('https://local.invalid/', { method: 'POST', headers: { authorization: 'Bearer fixture' }, body: JSON.stringify({ source: 'fadewell_apps_script_v1', messages: [msg] }) }));
  return { status: response.status, result: await response.json(), calls, warnings };
}

for (const [options, want, stage] of [
  [{ dispatch: 'reject' }, 'retry_pending', 'dispatch'],
  [{ dispatch: 'timeout' }, 'retry_pending', 'dispatch'],
  [{ lookup: 'failure' }, 'retry_pending', 'queue_lookup'],
  [{ lookup: 'invalid' }, 'retry_pending', 'queue_lookup'],
  [{ lookup: 'empty' }, 'no_pending', null],
  [{}, 'dispatched', null],
]) {
  const r = await run(options);
  assert.equal(r.status, 200);
  assert.equal(r.result.applied, 1);
  assert.deepEqual(r.result.purchase_photos, { status: want, failure_stage: stage, oldest_pending_at: options.lookup ? null : oldest });
  assert.equal(r.warnings.length, stage ? 1 : 0);
  assert.equal(r.calls.filter(x => x.path === 'hq_purchase_photo_ingest_jobs' && x.method === 'POST').length, 1);
  assert.ok(r.calls.some(x => x.path === 'hq_email_sync_state' && x.body?.last_success_at));
  assert.ok(r.calls.some(x => x.path === 'hq_email_sync_runs' && x.body?.status === 'SUCCEEDED'));
  assert.ok(!r.calls.some(x => x.path === 'hq_purchase_photo_ingest_jobs' && x.method === 'PATCH'));
  assert.equal(r.calls.some(x => x.path.endsWith('/dispatches')), !options.lookup);
}
for (const options of [{ ledgerError: true }, { enqueueError: true }]) {
  const r = await run(options);
  assert.equal(r.status, 500);
  assert.ok(!r.calls.some(x => x.path === 'hq_email_sync_state' && x.body?.last_success_at));
  assert.ok(!r.calls.some(x => x.path.endsWith('/dispatches')));
}
console.log('Gmail photo dispatch isolation: 8 mocked handler cases passed');
