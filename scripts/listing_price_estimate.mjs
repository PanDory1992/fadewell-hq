// Starting price for a new listing draft, from HQ's own sales (24.12.2026).
// Uses the same comparable-sales model as the Ceny page (web/pricing.js):
// brand, model, size, fit, origin, wash, era and condition of sold pairs.
// Output: the expected selling price (close) and a list price, which is the
// close divided by how much below the list price Miki's comparable pairs sold
// (median; 0.80 when there are too few), ending in 9 like his prices.
// Miki corrects the price in the draft before publishing; nothing here decides it.
//
// node scripts/listing_price_estimate.mjs input.json
// input: {target:{brand,model,tagged_size,fit,origin,wash,era,condition,title,total_capital},
//         items:[hq_ledger_items rows], snapshots:[{vinted_item_id,captured_at,price_pln}]}
import {readFileSync} from 'node:fs';
import {estimate} from '../web/pricing.js';

const DEFAULT_RATIO = 0.8;
const close = item => Number(item.sale_price_arbitrage ?? item.sale_price_recycled);
const median = values => { const s = [...values].sort((a, b) => a - b), m = Math.floor(s.length / 2); return s.length ? (s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2) : null; };
export const endInNine = value => Math.max(9, Math.ceil((value + 1) / 10) * 10 - 1);

export function listPrice(input) {
  const {target = {}, items = [], snapshots = []} = input;
  const facts = {brand: target.brand, model: target.model, tagged_size: target.tagged_size, fit: target.fit, origin: target.origin,
                 wash: target.wash, era: target.era, condition: target.condition};
  const probe = {item_id: '__draft__', live_title: target.title || [target.brand, target.model, target.fit, target.tagged_size].filter(Boolean).join(' '),
                 item_dna: {facts}};
  const sold = items.filter(item => item.ledger_status === 'SOLD' && Number.isFinite(close(item)));
  const model = estimate(probe, sold);
  const lastList = new Map();
  for (const row of [...snapshots].sort((a, b) => String(a.captured_at).localeCompare(String(b.captured_at)))) {
    if (Number(row.price_pln) > 0) lastList.set(String(row.vinted_item_id), Number(row.price_pln));
  }
  const ratios = (model.comparables || []).map(row => {
    const listed = lastList.get(String(row.item.vinted_item_id)) ?? Number(row.item.live_list_price);
    return listed > 0 ? row.price / listed : null;
  }).filter(r => r && r > 0.4 && r <= 1.05);
  const ratio = ratios.length >= 3 ? median(ratios) : DEFAULT_RATIO;
  const capital = Number(target.total_capital) || null;
  const comps = (model.comparables || []).slice().sort((a, b) => b.match.score - a.match.score).slice(0, 8)
    .map(row => ({item_id: row.item.item_id, title: row.item.live_title || row.item.manual_title || row.item.name, sold_for: row.price,
                  sold_on: row.item.sold_on, why: row.match.reasons.join(', ')}));
  if (model.status !== 'READY') {
    return {status: 'INSUFFICIENT', reason: model.reason, comparables: comps, list_ratio: ratio, ratio_from: ratios.length};
  }
  const list = endInNine(model.center / ratio);
  return {
    status: 'READY', confidence: model.confidence, reason: model.reason,
    expected_close: Math.round(model.center), close_range: [Math.round(model.low), Math.round(model.high)],
    list_ratio: Math.round(ratio * 1000) / 1000, ratio_from: ratios.length, list_price: list,
    capital, expected_profit: capital === null ? null : Math.round(model.center - capital),
    comparables: comps,
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const input = JSON.parse(readFileSync(process.argv[2] || 0, 'utf8'));
  console.log(JSON.stringify(listPrice(input), null, 2));
}
