"""Nightly Vinted order reconciliation (audit P1-7 / P1-8).

Reads the owner's Vinted orders (sold and purchased) through the Gateway
session (pinned figurophobia/vinted-mcp transport, escrow-orders API on
vinted.pl) and stores the facts in hq_vinted_order_observations. Verdicts
against the Ledger are computed in the database view
hq_vinted_order_reconciliation; discrepancies surface in Sprawy.

Never writes to the Ledger. Never prints order contents (the repository and
its Action logs are public): logs carry counts and verdict totals only.

Sales need the listing id to find the DEN; the order row does not carry it,
so each new sale is resolved once through GET /api/v2/transactions/<id>
(budgeted, retried on later nights while unresolved).
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import json
from pathlib import Path

import requests

from vinted_gateway_tools import ESCROW_ORDERS

LOOKBACK_DAYS = int(os.environ.get('HQ_ORDER_LOOKBACK_DAYS') or '75')
MAX_PAGES = 8
MAX_RESOLVE_PER_RUN = int(os.environ.get('HQ_ORDER_RESOLVE_MAX') or '25')
MAX_RESOLVE_ATTEMPTS = 3
SCOPE_FILE = Path(__file__).resolve().parent.parent / 'operational_scope.json'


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
        r = requests.post(f'{self.url}/rest/v1/rpc/{name}', headers=self.headers, json=payload, timeout=60)
        r.raise_for_status()
        return r.json() if r.content else None

    def known(self) -> dict:
        r = requests.get(f'{self.url}/rest/v1/hq_vinted_order_observations', headers=self.headers, timeout=60,
                         params={'select': 'transaction_id,item_ids,resolve_attempts', 'limit': '5000'})
        r.raise_for_status()
        return {row['transaction_id']: row for row in r.json()}

    def verdicts(self) -> Counter:
        r = requests.get(f'{self.url}/rest/v1/hq_vinted_order_reconciliation', headers=self.headers, timeout=60,
                         params={'select': 'kind,verdict', 'limit': '5000'})
        r.raise_for_status()
        return Counter(f"{row['kind']}:{row['verdict']}" for row in r.json())


def read_orders(gateway, kind: str, since: datetime) -> list:
    rows = []
    for page in range(1, MAX_PAGES + 1):
        response = gateway.client.http.request('GET', ESCROW_ORDERS, params={'page': page, 'per_page': 20, 'type': kind},
                                               headers={'Accept': 'application/json'})
        if not response.ok:
            raise RuntimeError(f'{kind} orders page {page}: HTTP {response.status}')
        payload = response.data if isinstance(response.data, dict) else {}
        batch = [raw for raw in payload.get('my_orders') or [] if isinstance(raw, dict)]
        rows.extend(batch)
        dates = [row['date'] for row in batch if row.get('date')]
        if len(batch) < 20 or (dates and min(dates) < since.strftime('%Y-%m-%dT%H:%M:%SZ')):
            break
    return [row for row in rows if not row.get('date') or row['date'] >= since.strftime('%Y-%m-%dT%H:%M:%SZ')]


def observation(row: dict, kind: str) -> dict:
    price = row.get('price') if isinstance(row.get('price'), dict) else {}
    amount = price.get('amount')
    return {'transaction_id': str(row.get('transaction_id') or ''), 'kind': kind, 'order_date': row.get('date'),
            'user_status': row.get('transaction_user_status'), 'title': row.get('title'),
            'amount': float(amount) if amount not in (None, '') else None, 'currency': price.get('currency_code')}


def resolve_items(gateway, transaction_id: str):
    response = gateway.client.get('core', f'/transactions/{int(transaction_id)}')
    if not response.ok:
        return None
    payload = response.data if isinstance(response.data, dict) else {}
    tx = payload.get('transaction') if isinstance(payload.get('transaction'), dict) else payload
    order = tx.get('order') if isinstance(tx.get('order'), dict) else {}
    ids = order.get('item_ids') or ([tx['item_id']] if tx.get('item_id') else [])  # bundles: every listing
    return [str(i) for i in ids] or None


def main() -> int:
    env = dict(os.environ)
    from vinted_upstream_gateway import GatewayStop, SupabaseStore, build, up_http
    hq = Hq(env['SUPABASE_URL'], env['SUPABASE_SERVICE_ROLE_KEY'])
    gateway = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), store=SupabaseStore.from_env(env),
                    budget=int(env.get('HQ_VG2_BUDGET') or '50'), pace_s=float(env.get('HQ_VG2_PACE_S') or '2.0'))
    since = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    known = hq.known()
    try:
        observations = [observation(r, 'sold') for r in read_orders(gateway, 'sold', since)]
        observations += [observation(r, 'purchased') for r in read_orders(gateway, 'purchased', since)]
    except (GatewayStop, up_http.TransportError, RuntimeError) as exc:
        print(f'::error title=Vinted orders unavailable::{type(exc).__name__}: {str(exc)[:160]}')
        return 1
    observations = [o for o in observations if o['transaction_id']]
    resolved = attempted = 0
    for obs in observations:
        prior = known.get(obs['transaction_id']) or {}
        obs['resolve_attempts'] = int(prior.get('resolve_attempts') or 0)
        if obs['kind'] != 'sold' or prior.get('item_ids') or attempted >= MAX_RESOLVE_PER_RUN \
                or obs['resolve_attempts'] >= MAX_RESOLVE_ATTEMPTS:
            continue
        attempted += 1
        try:
            items = resolve_items(gateway, obs['transaction_id'])
        except (GatewayStop, up_http.TransportError):
            break
        obs['resolve_attempts'] += 1
        if items:
            obs['item_ids'] = items
            resolved += 1
    excluded = excluded_listing_ids()
    for obs in observations:
        items = obs.get('item_ids') or (known.get(obs['transaction_id']) or {}).get('item_ids') or []
        obs['out_of_scope'] = bool(items) and all(str(i) in excluded for i in items)
    stored = hq.rpc('record_hq_vinted_order_observations', {'p': observations})
    verdicts = hq.verdicts()
    print(f'Vinted orders: {sum(o["kind"] == "sold" for o in observations)} sales, '
          f'{sum(o["kind"] == "purchased" for o in observations)} purchases in {LOOKBACK_DAYS} days; '
          f'{resolved}/{attempted} sales resolved to listings; {stored} stored; '
          f'{gateway.guard.attempts} Vinted request(s)')
    print('Verdicts: ' + ', '.join(f'{k}={v}' for k, v in sorted(verdicts.items())))
    open_cases = sum(v for k, v in verdicts.items() if k.split(':')[1] in {
        'NO_DEN', 'LEDGER_NOT_SOLD', 'PRICE_DIFF', 'PURCHASE_CANCELLED_DEN_ACTIVE', 'PURCHASE_NO_DEN'})
    if open_cases:
        print(f'::notice title=Sprawy::{open_cases} order discrepancy case(s) wait in HQ Sprawy')
    return 0


if __name__ == '__main__':
    sys.exit(main())
