// Contract checks for the listing-drafts page (no browser needed).
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
const page = readFileSync(new URL('./drafts.html', import.meta.url), 'utf8');
const hq = readFileSync(new URL('./hq.js', import.meta.url), 'utf8');
assert.match(hq, /\['drafts\.html','Szkice','stock'\]/, 'drafts page is in the HQ navigation');
assert.match(page, /request_hq_draft_check/, 'the owner can ask HQ to check a published draft now');
assert.match(page, /cancel_hq_listing_draft/, 'cancel goes through the owner-checked RPC');
assert.match(page, /hq-listing-photos/, 'photos are read from the private bucket with signed URLs');
assert.doesNotMatch(page, /queue_hq_listing_draft|publish_item|delete_item|edit_item/, 'the page never queues or writes on Vinted');
console.log('drafts page contract: ok');
