"""Vinted orders as the primary source of HQ transactions.

Runs hourly inside the collector job (HQ_ORDER_MODE=hourly, 14 days back) and
nightly (HQ_ORDER_MODE=nightly, 75 days back, catalogue refresh). Everything
goes through the owner's Gateway session (pinned figurophobia/vinted-mcp
transport); the job only reads Vinted.

1. Reads sale and purchase orders (vinted.pl escrow-orders API).
2. Reads each new transaction once (listing ids, per-item prices, categories,
   buyer-protection fee, goods total) and stores a minimal fact sheet.
3. Keeps the Vinted category tree, classified with the storefront's rules.
4. Asks the database to book (apply_hq_vinted_order_bookings): sales when the
   order appears, purchases of jeans/trousers as new DENs. The booking rules
   live in SQL; this job never writes Ledger rows itself.
5. Records the wallet balance (available / escrow). Wallet history needs the
   owner's strong authentication and is deliberately not read.
6. Records health: while orders are read, Gmail intake stays on standby.

Never prints order contents (the repository and its Action logs are public):
logs carry counts only.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from storefront_sync import garment_type_from_vinted_category
from vinted_gateway_tools import ESCROW_ORDERS

MODE = (os.environ.get('HQ_ORDER_MODE') or 'nightly').strip().lower()
LOOKBACK_DAYS = int(os.environ.get('HQ_ORDER_LOOKBACK_DAYS') or ('14' if MODE == 'hourly' else '75'))
MAX_PAGES = 2 if MODE == 'hourly' else 8
MAX_DETAIL_PER_RUN = int(os.environ.get('HQ_ORDER_RESOLVE_MAX') or ('10' if MODE == 'hourly' else '25'))
MAX_RESOLVE_ATTEMPTS = 3
CUTOFF = '2026-12-21T23:00:00Z'   # 22.12.2026 00:00 Warsaw: the Ledger before it is canon
CANCELLED = {'failed', 'canceled', 'cancelled', 'refunded'}
NOT_DENIM_WORDS = ('legginsy', 'leggings')
SCOPE_FILE = Path(__file__).resolve().parent.parent / 'operational_scope.json'
CASE_VERDICTS = {'NO_DEN', 'LEDGER_NOT_SOLD', 'PRICE_DIFF', 'PURCHASE_CANCELLED_DEN_ACTIVE', 'PURCHASE_NO_DEN',
                 'PURCHASE_NOT_DENIM', 'PURCHASE_NEEDS_DECISION'}


def excluded_listing_ids() -> set:
    """Listings the owner excluded from DEN (shared with collector and storefront)."""
    try:
        return {str(i) for i in json.loads(SCOPE_FILE.read_text(encoding='utf-8')).get('excluded_live_vinted_ids') or []}
    except (OSError, ValueError):
        return set()


class Hq:
    def __init__(self, url: str, key: str):
        self.url = url.rstrip('/')
        self.headers = {'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}

    def rpc(self, name: str, payload: dict):
        r = requests.post(f'{self.url}/rest/v1/rpc/{name}', headers=self.headers, json=payload, timeout=120)
        r.raise_for_status()
        return r.json() if r.content else None

    def rows(self, table: str, params: dict) -> list:
        r = requests.get(f'{self.url}/rest/v1/{table}', headers=self.headers, timeout=60, params=params)
        r.raise_for_status()
        return r.json()

    def known(self) -> dict:
        rows = self.rows('hq_vinted_order_observations',
                         {'select': 'transaction_id,item_ids,resolve_attempts,detail_fetched_at', 'limit': '5000'})
        return {row['transaction_id']: row for row in rows}

    def catalog_ids(self) -> set:
        return {int(r['catalog_id']) for r in self.rows('hq_vinted_catalog', {'select': 'catalog_id', 'limit': '20000'})}

    def upsert_catalog(self, rows: list) -> None:
        for start in range(0, len(rows), 1000):
            r = requests.post(f'{self.url}/rest/v1/hq_vinted_catalog?on_conflict=catalog_id', timeout=120,
                              headers={**self.headers, 'Prefer': 'resolution=merge-duplicates,return=minimal'},
                              json=rows[start:start + 1000])
            r.raise_for_status()

    def verdicts(self) -> Counter:
        rows = self.rows('hq_vinted_order_reconciliation', {'select': 'kind,verdict,canon_period', 'limit': '5000'})
        return Counter(f"{row['kind']}:{row['verdict']}" for row in rows if not row.get('canon_period'))


# ------------------------------------------------------------------ Vinted reads
def read_orders(gateway, kind: str, since: datetime) -> list:
    rows = []
    stamp = since.strftime('%Y-%m-%dT%H:%M:%SZ')
    for page in range(1, MAX_PAGES + 1):
        response = gateway.client.http.request('GET', ESCROW_ORDERS, params={'page': page, 'per_page': 20, 'type': kind},
                                               headers={'Accept': 'application/json'})
        if not response.ok:
            raise RuntimeError(f'{kind} orders page {page}: HTTP {response.status}')
        payload = response.data if isinstance(response.data, dict) else {}
        batch = [raw for raw in payload.get('my_orders') or [] if isinstance(raw, dict)]
        rows.extend(batch)
        dates = [row['date'] for row in batch if row.get('date')]
        if len(batch) < 20 or (dates and min(dates) < stamp):
            break
    return [row for row in rows if not row.get('date') or row['date'] >= stamp]


def observation(row: dict, kind: str) -> dict:
    price = row.get('price') if isinstance(row.get('price'), dict) else {}
    amount = price.get('amount')
    return {'transaction_id': str(row.get('transaction_id') or ''), 'kind': kind, 'order_date': row.get('date'),
            'user_status': row.get('transaction_user_status'), 'title': row.get('title'),
            'amount': float(amount) if amount not in (None, '') else None, 'currency': price.get('currency_code')}


def _amount(value):
    if isinstance(value, dict):
        value = value.get('amount')
    try:
        return float(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None


def detail_lite(tx: dict) -> dict:
    """Minimal fact sheet of one transaction: no buyer/seller data, no photos."""
    order = tx.get('order') if isinstance(tx.get('order'), dict) else {}
    item_ids = [str(i) for i in (order.get('item_ids') or ([tx['item_id']] if tx.get('item_id') else []))]
    items = []
    for raw in order.get('items') or []:
        if isinstance(raw, dict) and raw.get('id'):
            items.append({'id': str(raw['id']), 'title': raw.get('title'),
                          'price': {'amount': _amount(raw.get('price'))}, 'catalog_id': raw.get('catalog_id')})
    offer = tx.get('offer') if isinstance(tx.get('offer'), dict) else {}
    return {'item_ids': item_ids, 'items': items, 'item_count': order.get('item_count') or len(item_ids),
            'offer_price': _amount(offer.get('price')), 'service_fee': _amount(tx.get('service_fee')),
            'total_without_tax': _amount(tx.get('total_amount_without_tax')), 'user_side': tx.get('user_side'),
            'status': tx.get('status')}


def read_transaction(gateway, transaction_id: str):
    response = gateway.client.get('core', f'/transactions/{int(transaction_id)}')
    if not response.ok:
        return None
    payload = response.data if isinstance(response.data, dict) else {}
    tx = payload.get('transaction') if isinstance(payload.get('transaction'), dict) else payload
    return detail_lite(tx) if isinstance(tx, dict) else None


def resolve_items(gateway, transaction_id: str):
    detail = read_transaction(gateway, transaction_id)
    return (detail or {}).get('item_ids') or None


def flatten_catalog(nodes, trail=()) -> list:
    flat = []
    for node in nodes or []:
        path = trail + (str(node.get('title') or ''),)
        flat.append({'catalog_id': int(node['id']), 'path': ' > '.join(path)})
        flat.extend(flatten_catalog(node.get('catalogs') or [], path))
    return flat


def classify(path: str):
    if any(word in path.lower() for word in NOT_DENIM_WORDS):
        return None
    return garment_type_from_vinted_category({'catalog_path': path.split(' > ')})


def read_catalog(gateway) -> list:
    response = gateway.client.get('core', '/item_upload/catalogs')
    if not response.ok:
        raise RuntimeError(f'catalogue: HTTP {response.status}')
    now = datetime.now(timezone.utc).isoformat()
    return [{**row, 'garment_type': classify(row['path']), 'refreshed_at': now}
            for row in flatten_catalog((response.data or {}).get('catalogs'))]


def read_wallet(gateway):
    response = gateway.client.get('edge', '/ledger/wallet/balance')
    if not response.ok or not isinstance(response.data, dict):
        return None
    main, escrow = response.data.get('main') or {}, response.data.get('escrow') or {}
    return {'available': _amount(main), 'escrow': _amount(escrow), 'currency': main.get('currency_code') or escrow.get('currency_code')}


def needs_detail(obs: dict, prior: dict) -> bool:
    if prior.get('detail_fetched_at') or int(prior.get('resolve_attempts') or 0) >= MAX_RESOLVE_ATTEMPTS:
        return False
    if obs['kind'] == 'sold':
        return not prior.get('item_ids') or (obs.get('order_date') or '') >= CUTOFF
    return (obs.get('order_date') or '') >= CUTOFF and (obs.get('user_status') or '') not in CANCELLED


# ------------------------------------------------------------------ main
def orders_fresh(hq: 'Hq', minutes: str) -> bool:
    """For the :32 retry run: True when the last successful orders read is newer than ``minutes``."""
    if not minutes.strip():
        return False
    rows = hq.rows('hq_vinted_primary_health', {'select': 'orders_ok_at', 'singleton': 'eq.true'})
    last = (rows[0] or {}).get('orders_ok_at') if rows else None
    if not last:
        return False
    age = datetime.now(timezone.utc) - datetime.fromisoformat(last.replace('Z', '+00:00'))
    return age.total_seconds() < int(minutes) * 60


def main() -> int:
    env = dict(os.environ)
    from vinted_upstream_gateway import GatewayStop, SupabaseStore, build, up_http
    hq = Hq(env['SUPABASE_URL'], env['SUPABASE_SERVICE_ROLE_KEY'])
    if orders_fresh(hq, env.get('HQ_ORDER_ONLY_IF_STALE_MIN') or ''):
        print('Orders read is fresh; retry run skips it (no Vinted request).')
        return 0
    health = {'mode': MODE}
    try:
        gateway = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), store=SupabaseStore.from_env(env),
                        budget=int(env.get('HQ_VG2_BUDGET') or ('25' if MODE == 'hourly' else '60')),
                        pace_s=float(env.get('HQ_VG2_PACE_S') or '3.0'))
    except Exception as exc:
        hq.rpc('record_hq_vinted_primary_health', {'p': {**health, 'error': f'session: {type(exc).__name__}'}})
        print(f'::error title=Vinted session unavailable::{type(exc).__name__}')
        return 1
    since = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    known = hq.known()
    try:
        observations = [observation(r, 'sold') for r in read_orders(gateway, 'sold', since)]
        observations += [observation(r, 'purchased') for r in read_orders(gateway, 'purchased', since)]
    except (GatewayStop, up_http.TransportError, RuntimeError) as exc:
        hq.rpc('record_hq_vinted_primary_health', {'p': {**health, 'error': f'orders: {type(exc).__name__}: {str(exc)[:120]}'}})
        print(f'::error title=Vinted orders unavailable::{type(exc).__name__}: {str(exc)[:160]}')
        return 1
    observations = [o for o in observations if o['transaction_id']]

    details, attempted, read_ok = [], 0, 0
    for obs in observations:
        prior = known.get(obs['transaction_id']) or {}
        obs['resolve_attempts'] = int(prior.get('resolve_attempts') or 0)
        if attempted >= MAX_DETAIL_PER_RUN or not needs_detail(obs, prior):
            continue
        attempted += 1
        try:
            detail = read_transaction(gateway, obs['transaction_id'])
        except (GatewayStop, up_http.TransportError):
            break
        obs['resolve_attempts'] += 1
        if detail:
            read_ok += 1
            if detail['item_ids']:
                obs['item_ids'] = detail['item_ids']
            details.append({'transaction_id': obs['transaction_id'], 'detail': detail, 'item_ids': detail['item_ids'] or None})

    excluded = excluded_listing_ids()
    for obs in observations:
        items = obs.get('item_ids') or (known.get(obs['transaction_id']) or {}).get('item_ids') or []
        obs['out_of_scope'] = bool(items) and all(str(i) in excluded for i in items)
    stored = hq.rpc('record_hq_vinted_order_observations', {'p': observations})
    if details:
        hq.rpc('record_hq_vinted_order_details', {'p': details})
    health['orders_ok'] = True

    # Categories: nightly refresh, or whenever a purchase shows an unknown category.
    try:
        wanted = {int(i['catalog_id']) for d in details for i in d['detail']['items'] if i.get('catalog_id')}
        if MODE != 'hourly' or (wanted - hq.catalog_ids()):
            catalog = read_catalog(gateway)
            hq.upsert_catalog(catalog)
            health['catalog_ok'] = True
            health['catalog_size'] = len(catalog)
    except (GatewayStop, up_http.TransportError, RuntimeError, requests.RequestException) as exc:
        health['error'] = f'catalogue: {type(exc).__name__}'

    bookings = {}
    if (env.get('HQ_ORDER_BOOKINGS') or 'true').strip().lower() not in {'0', 'false', 'no', 'off'}:
        bookings = hq.rpc('apply_hq_vinted_order_bookings', {'p_dry_run': False}) or {}

    try:
        wallet = read_wallet(gateway)
        if wallet:
            health['wallet'] = hq.rpc('record_hq_vinted_wallet_snapshot', {'p': wallet})
            health['wallet_ok'] = True
    except (GatewayStop, up_http.TransportError, requests.RequestException) as exc:
        health['error'] = f'wallet: {type(exc).__name__}'

    health.update({'orders': len(observations), 'details_read': read_ok, 'requests': gateway.guard.attempts,
                   'sales_booked': bookings.get('sales_booked', 0), 'purchases_booked': bookings.get('purchases_booked', 0)})
    hq.rpc('record_hq_vinted_primary_health', {'p': health})

    verdicts = hq.verdicts()
    print(f'Vinted orders ({MODE}, {LOOKBACK_DAYS} days): {sum(o["kind"] == "sold" for o in observations)} sales, '
          f'{sum(o["kind"] == "purchased" for o in observations)} purchases; {read_ok}/{attempted} transactions read; '
          f'{stored} stored; booked {health["sales_booked"]} sale(s), {health["purchases_booked"]} purchase(s); '
          f'{gateway.guard.attempts} Vinted request(s)')
    print('Verdicts since 22.12: ' + (', '.join(f'{k}={v}' for k, v in sorted(verdicts.items())) or 'none'))
    open_cases = sum(v for k, v in verdicts.items() if k.split(':')[1] in CASE_VERDICTS)
    if open_cases:
        print(f'::notice title=Sprawy::{open_cases} order case(s) wait in HQ Sprawy')
    return 0


if __name__ == '__main__':
    sys.exit(main())
