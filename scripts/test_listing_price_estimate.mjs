import assert from 'node:assert/strict';
import {listPrice, endInNine} from './listing_price_estimate.mjs';

assert.equal(endInNine(150), 159);
assert.equal(endInNine(159), 159);
assert.equal(endInNine(160), 169);
assert.equal(endInNine(158.2), 159);
const sold = (id, price, list, size = 'W32') => ({item_id: id, ledger_status: 'SOLD', sale_price_arbitrage: price, sold_on: '2026-12-01',
  vinted_item_id: `v${id}`, live_title: `Levi's 501 ${size} Made in USA`, item_dna: {facts: {brand: "Levi's", model: '501', tagged_size: size, origin: 'USA'}}, live_list_price: list});
const items = [sold(1, 120, 150), sold(2, 128, 160), sold(3, 136, 170), sold(4, 144, 180), sold(5, 152, 190)];
const out = listPrice({target: {brand: "Levi's", model: '501', tagged_size: 'W32', origin: 'USA', total_capital: 40}, items, snapshots: []});
assert.equal(out.status, 'READY');
assert.equal(out.list_ratio, 0.8);
assert.equal(out.list_price % 10, 9);
assert.ok(out.list_price >= 169 && out.list_price <= 189, String(out.list_price));
assert.equal(out.expected_profit, out.expected_close - 40);
const none = listPrice({target: {brand: 'Wrangler', model: 'Texas'}, items, snapshots: []});
assert.equal(none.status, 'INSUFFICIENT');
console.log('listing price estimate: ok');
