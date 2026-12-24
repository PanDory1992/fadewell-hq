// Listing drafts from photos: one-time photo intake (24.12.2026).
// Claude opens an intake for one draft (start_hq_listing_draft) and receives a
// token valid 20 minutes for up to 20 photos. Each POST carries one photo as the
// raw body, the token in x-intake-token and its position (?n=0..19). Photos go to
// the private bucket hq-listing-photos/<draft>/<nn>.<ext>. Nothing reaches Vinted
// here; the draft is only created after Miki's confirmation, by the worker.
import {createClient} from 'npm:@supabase/supabase-js@2';

const db = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!,
  { auth: { persistSession: false } });
const types = new Map([['image/jpeg', 'jpg'], ['image/png', 'png'], ['image/webp', 'webp']]);
const maxBytes = 20 * 1024 * 1024;
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' },
});

async function sha256(text: string) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
}

// GET ?action=price-inputs with the same token returns HQ's own sold pairs and
// their last list prices, so the price estimate (scripts/listing_price_estimate.mjs)
// runs on the same data as the Ceny page without passing through the chat.
async function priceInputs(token: string) {
  const { data: draftId } = await db.rpc('peek_hq_listing_photo_intake', { p_token_hash: await sha256(token) });
  if (!draftId) return reply({ error: 'Forbidden.' }, 403);
  const { data: items, error } = await db.from('hq_ledger_items')
    .select('item_id,ledger_status,sale_price_arbitrage,sale_price_recycled,sold_on,vinted_item_id,live_title,manual_title,name,live_list_price,item_dna')
    .eq('ledger_status', 'SOLD').limit(2000);
  if (error) return reply({ error: 'Ledger read failed.' }, 500);
  const ids = (items || []).map(row => row.vinted_item_id).filter(Boolean);
  const snapshots: unknown[] = [];
  for (let i = 0; i < ids.length; i += 200) {
    const { data } = await db.from('hq_listing_snapshots').select('vinted_item_id,captured_at,price_pln')
      .in('vinted_item_id', ids.slice(i, i + 200)).order('captured_at', { ascending: false }).limit(5000);
    snapshots.push(...(data || []));
  }
  const slim = (items || []).map(row => ({ ...row, item_dna: { facts: (row.item_dna as { facts?: unknown } | null)?.facts || {} } }));
  return reply({ items: slim, snapshots });
}

Deno.serve(async request => {
  const token = request.headers.get('x-intake-token') || '';
  if (!/^[0-9a-f]{48}$/.test(token)) return reply({ error: 'Forbidden.' }, 403);
  if (request.method === 'GET' && new URL(request.url).searchParams.get('action') === 'price-inputs') return priceInputs(token);
  if (request.method !== 'POST') return reply({ error: 'Method not allowed.' }, 405);
  const n = Number(new URL(request.url).searchParams.get('n'));
  if (!Number.isInteger(n) || n < 0 || n > 19) return reply({ error: 'Photo position must be 0..19.' }, 400);
  const type = (request.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
  const ext = types.get(type);
  if (!ext) return reply({ error: 'Only JPEG, PNG or WebP photos.' }, 415);
  const body = new Uint8Array(await request.arrayBuffer());
  if (!body.length || body.length > maxBytes) return reply({ error: 'Photo must be 1 byte to 20 MB.' }, 413);

  const { data: draftId, error } = await db.rpc('use_hq_listing_photo_intake', { p_token_hash: await sha256(token) });
  if (error) return reply({ error: 'Intake check failed.' }, 500);
  if (!draftId) return reply({ error: 'Forbidden (expired, used up or draft no longer in preparation).' }, 403);

  const key = `${draftId}/${String(n).padStart(2, '0')}.${ext}`;
  const { error: upload } = await db.storage.from('hq-listing-photos').upload(key, body, { contentType: type, upsert: true });
  if (upload) return reply({ error: `Storage: ${upload.message}` }, 502);
  return reply({ ok: true, key });
});
