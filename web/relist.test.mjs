// Contract checks for the owner-confirmed relist page (no browser needed).
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';

const page = readFileSync(new URL('./relist.html', import.meta.url), 'utf8');
const ledger = readFileSync(new URL('./ledger.html', import.meta.url), 'utf8');
const ops = readFileSync(new URL('./operations.html', import.meta.url), 'utf8');

assert.match(page, /choice=\{mode:'DRAFT'/, 'draft mode is the default');
assert.match(page, /request_hq_relist_preview/, 'preview goes through the owner RPC');
assert.match(page, /confirm_hq_relist/, 'confirmation goes through the owner RPC with limits');
assert.match(page, /if\(!confirm\(text\)\)return;/, 'the owner confirms before anything is queued');
assert.match(page, /p_photo_source:choice\.mode==='DRAFT'\?'CURRENT'/, 'draft mode keeps the current photos');
assert.match(page, /action:'wake'/, 'the worker is woken through the owner-checked Edge function');
assert.doesNotMatch(page, /delete_item|publish_item|relist_item/, 'the page never calls Vinted tools directly');
assert.match(ledger, /relist\.html\?item=/, 'the Ledger card links to the relist page');
assert.match(ops, /RELIST_FAILED:/, 'Sprawy explain relist cases');
assert.match(ops, /relist\.html\?job=/, 'relist cases open the relist page');
assert.match(page, /request_hq_draft_check/, 'the owner can ask HQ to check published drafts now');
console.log('relist page contract: ok');
