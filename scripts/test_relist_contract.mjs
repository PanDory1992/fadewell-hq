import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const operations=readFileSync(new URL('../web/operations.html',import.meta.url),'utf8');
const migration=readFileSync(new URL('../supabase/migrations/20260808183858_relist_pending_state_machine_20260808.sql',import.meta.url),'utf8');
const correction=readFileSync(new URL('../supabase/migrations/20260820143626_correct_relist_identity_and_title_provenance_20260820.sql',import.meta.url),'utf8');
// The live collector is cloud/vinted_snapshot_sync.py (Gateway v2); the Edge
// collector was retired on 21.12.2026 after Vinted refused it with HTTP 403.
const collector=readFileSync(new URL('../cloud/vinted_snapshot_sync.py',import.meta.url),'utf8');
const resolver=readFileSync(new URL('../cloud/listing_resolver.py',import.meta.url),'utf8');
const retiredEdge=readFileSync(new URL('../supabase/functions/hq-vinted-collector/index.ts',import.meta.url),'utf8');
const hq=readFileSync(new URL('../web/hq.js',import.meta.url),'utf8');
const ledger=readFileSync(new URL('../web/ledger.html',import.meta.url),'utf8');

assert.match(operations,/RELIST PENDING/,'Operations must surface a persisted relist candidate as one relist decision.');
assert.match(operations,/relistPairs\.map\(relistPairCard\)/,'Operations must render paired relists as one action.');
assert.match(operations,/old_vinted_item_id:previousId,new_vinted_item_id:String\(vintedId\)/,'The owner action must send an explicit old-to-new transition.');
assert.match(operations,/item\?\.ledger_status!=='UNLISTED-BACKLOG'&&!isMissing\(item\)/,'The fallback DEN selector must retain missing listed items for a relist.');
assert.match(migration,/limit 2[\s\S]*new_cycle_count < 2/,'The database must require two complete snapshots.');
assert.match(migration,/hq_vinted_listing_lineage/,'Both relist paths must retain listing lineage.');
assert.match(migration,/current_snapshot\.price_pln/,'Live price must come from the verified snapshot.');
assert.match(migration,/hq_vinted_relist_candidates/,'The transition must persist pending and confirmed relist state.');
assert.match(migration,/actor = 'MANUAL' and current_new_count < 1/,'Owner confirmation may proceed after one current complete snapshot.');
assert.match(collector,/apply_hq_system_relist/,'The collector must use the atomic system relist RPC.');
assert.match(collector,/api\/v2\/wardrobe\/\{USER_ID\}\/items/,'The collector must use Vinted\'s live wardrobe endpoint.');
assert.match(collector,/unresolved_live_listings\(live_items, linked_listing_ids\(\)\)/,'The collector must retry unresolved live listings.');
assert.match(resolver,/item\.get\('live_title'/,'The resolver must compare against the prior verified live title.');
assert.match(resolver,/item\.get\('manual_title'/,'The resolver must compare the last owner title from Ledger.');
assert.match(resolver,/conflicting_size/,'A conflicting waist or length must block automatic identity resolution.');
assert.match(collector,/"storefront_hidden":"eq\.false"/,'The collector must not auto-relist an owner-hidden DEN.');
assert.match(hq,/item\.ledger_status==='LISTED-BACKLOG'&&!item\.storefront_hidden&&item\.vinted_item_id/,'An owner-hidden listing must not create a MISSING LIVE exception.');
assert.match(hq,/fadewell-hq-data-v8/,'Operations must not reuse an old cached MISSING LIVE result after this rule changes.');
assert.match(collector,/tytuł w Ledger przed Vinted/,'Automatic listing events must retain the title transition.');
assert.match(retiredEdge,/status: 410/,'The retired Edge collector must fail visibly instead of fetching Vinted.');
assert.match(correction,/owner_hidden_requires_manual_resolution/,'The database must reject a stale system relist for an owner-hidden DEN.');
assert.match(correction,/DEN-274/,'The production identity correction must be tracked as a guarded migration.');
assert.match(hq,/Tytuł przed Vinted/,'The item card must expose the last Ledger title before the live Vinted title.');
assert.match(ledger,/installPreviousTitleProvenance/,'Ledger must install title provenance on item cards.');

console.log('Relist contract regression checks passed');
