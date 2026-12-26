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
