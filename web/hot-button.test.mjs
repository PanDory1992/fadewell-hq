// Contract checks for the hot button / "Odpalaj maszynę" (no browser needed).
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
const hq = readFileSync(new URL('./hq.js', import.meta.url), 'utf8');
const sql = readFileSync(new URL('../supabase/migrations/20261226100000_vinted_hot_button.sql', import.meta.url), 'utf8');
assert.match(hq, /Gorący guzik/, 'the pause button is on every HQ page');
assert.match(hq, /Odpalaj maszynę/, 'the resume button is on every HQ page');
assert.match(hq, /set_hq_vinted_pause/, 'both buttons go through the owner-checked RPC');
assert.match(sql, /if not public\.is_hq_owner\(\) then raise exception/, 'only the owner can press it');
for (const job of ['hq-vinted-primary-hourly', 'hq-vinted-primary-retry', 'hq-vinted-worker-safety-wake',
                   'hq-purchase-photos-pending', 'hq-relist-draft-follow-up', 'hq-listing-draft-follow-up']) {
  assert.ok(sql.includes(`'${job}'`), `pause covers ${job}`);
}
assert.match(sql, /p_name not in \('storefront-sync\.yml', 'gmail-sync-watchdog\.yml'\)/, 'storefront and Gmail keep running');
console.log('hot button contract: ok');

// Self-check after either button (27.12.2026).
const check = readFileSync(new URL('../supabase/migrations/20261227100000_hot_button_self_check.sql', import.meta.url), 'utf8');
const scheduler = readFileSync(new URL('../supabase/functions/hq-github-scheduler/index.ts', import.meta.url), 'utf8');
const refresh = readFileSync(new URL('../supabase/functions/hq-vinted-refresh/index.ts', import.meta.url), 'utf8');
assert.match(hq, /Wszystko działa po staremu/, 'HQ says when everything is back');
assert.match(hq, /Nie wszystko ruszyło/, 'HQ says when something did not start');
assert.match(check, /cron\.schedule\('hq-vinted-safety-check'/, 'the check runs on its own');
assert.ok(!check.match(/'hq-vinted-safety-check'[^;]*alter_job/), 'the check itself is never paused');
assert.match(check, /if not p_paused then perform public\.dispatch_hq_scheduler\('vinted-cloud-sync\.yml'\)/, 'resume reads the account once as proof');
assert.match(scheduler, /report_hq_vinted_safety_github/, 'GitHub state is reported back');
assert.match(refresh, /if \(safety\?\.paused\) return reply\(\{ status: 'paused' \}\)/, 'manual refresh respects the hot button');
console.log('hot button self-check contract: ok');
assert.match(hq, /const verdict=page!=='operations\.html'\?'':/, 'the check result shows only in Sprawy i system');
console.log('hot button verdict placement: ok');
