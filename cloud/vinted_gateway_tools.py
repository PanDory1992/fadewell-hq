"""Run owner-queued calls of the 60 figurophobia/vinted-mcp tools.

Rows come from ``hq_vinted_gateway_calls`` (created only by the owner-checked
Edge function ``hq-vinted-tools``). Each run drains the queue oldest first, so
a workflow run cancelled by GitHub's concurrency rules loses no call.

* The 29 read tools run LIVE: the upstream tool function itself
  (``vinted_mcp.mcp_server``) on the shared Gateway session, behind the guard.
* The 27 write/automation tools and the 4 checkout tools are BLOCKED here;
  the guard would refuse their requests anyway.
* Results are stored for the owner only (RLS) and never printed: inbox and
  orders are private. Logs show call ids, tool names and states only.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import requests

from vinted_capability_schema import _matches, schemas
from vinted_gateway_v2 import CAPABILITIES, Kind
from vinted_upstream_gateway import UPSTREAM_SHA, ConfigError, GatewayStop, SupabaseStore, build, up_http

MAX_CALLS_PER_RUN = 10
MAX_RESULT_CHARS = 200_000
LIVE = frozenset(name for name, kind in CAPABILITIES.items() if kind is Kind.READ)
BLOCK_REASON = {
    Kind.WRITE: 'Zapis na koncie Vinted: zablokowany w HQ do osobnej decyzji właściciela dla tej funkcji.',
    Kind.AUTOMATION: 'Automatyzacja: zablokowana w HQ, bez masowych działań na koncie.',
    Kind.CHECKOUT: 'Checkout: HQ nie kupuje i nie płaci. Zakup finalizujesz w Vinted.',
}


class Hq:
    def __init__(self, url: str, key: str):
        self.base = url.rstrip('/') + '/rest/v1'
        self.headers = {'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}

    def rpc(self, name: str, body: dict):
        r = requests.post(f'{self.base}/rpc/{name}', headers=self.headers, json=body, timeout=30)
        r.raise_for_status()
        return r.json()

    def claim(self, run_id: str):
        row = self.rpc('claim_hq_vinted_gateway_call', {'p_run_id': run_id})
        return row if isinstance(row, dict) and row.get('id') else None

    def finish(self, call_id: str, state: str, mode: str, result=None, error=None):
        r = requests.patch(f'{self.base}/hq_vinted_gateway_calls', headers={**self.headers, 'Prefer': 'return=minimal'},
                           params={'id': f'eq.{call_id}', 'state': 'eq.RUNNING'}, timeout=30,
                           json={'state': state, 'mode': mode, 'result': result, 'error': error,
                                 'finished_at': datetime.now(timezone.utc).isoformat()})
        r.raise_for_status()


def jsonable(value):
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        return {'truncated': True, 'chars': len(text), 'preview': text[:MAX_RESULT_CHARS]}
    return json.loads(text)


ESCROW_ORDERS = 'https://api.vinted.pl/escrow-orders/api/v2/current-user/escrow-orders'


def pl_orders(gateway, kind: str, arguments: dict) -> dict:
    """list_purchases / list_sales on vinted.pl.

    Upstream calls /api/v2/my_orders (researched on vinted.es), which vinted.pl
    answers with 404. The Polish web app reads the escrow-orders API instead;
    HQ's purchase-photo worker uses the same endpoint. Same tool name and
    parameters; Vinted's status filter is applied here on the returned rows.
    """
    page = int(arguments.get('page') or 1)
    r = gateway.client.http.request('GET', ESCROW_ORDERS, params={'page': page, 'per_page': 20, 'type': kind},
                                    headers={'Accept': 'application/json'})
    if not r.ok:
        return {'ok': False, 'status': r.status, 'error': r.error_reason}
    rows = (r.data or {}).get('my_orders') or []
    status = arguments.get('status') or 'in_progress'
    if status != 'all':
        wanted = {'in_progress': ('progress', 'pending', 'shipped', 'transit', 'paid'),
                  'completed': ('complete', 'finished', 'delivered'), 'canceled': ('cancel', 'refund')}[status]
        rows = [o for o in rows if any(w in str(o.get('status') or o.get('transaction_user_status') or '').lower() for w in wanted)]
    return {'ok': True, 'source': 'vinted.pl escrow-orders API (upstream /my_orders is 404 on PL)', 'page': page,
            'status_filter': status, 'orders': rows}


PL_OVERRIDES = {'list_purchases': lambda g, a: pl_orders(g, 'purchased', a),
                'list_sales': lambda g, a: pl_orders(g, 'sold', a)}


def execute(gateway, capability: str, arguments: dict):
    if capability in PL_OVERRIDES:
        return PL_OVERRIDES[capability](gateway, arguments)
    if capability == 'session_status':
        return {'logged_in': True, 'domain': 'pl', 'source': gateway.state.source, 'upstream': UPSTREAM_SHA,
                'writes_enabled': False, 'checkout_enabled': False, **gateway.cookie_claims()}
    from vinted_mcp import mcp_server as tools
    tools._client = gateway.client
    tools._allow_writes = False
    tools._allow_checkout = False
    return getattr(tools, capability)(**arguments)


def main() -> int:
    env = dict(os.environ)
    hq = Hq(env['SUPABASE_URL'], env['SUPABASE_SERVICE_ROLE_KEY'])
    run_id = env.get('GITHUB_RUN_ID') or 'local'
    hq.rpc('expire_hq_vinted_gateway_calls', {})
    contracts = schemas()
    gateway = None
    counts: dict[str, int] = {}
    for _ in range(MAX_CALLS_PER_RUN):
        call = hq.claim(run_id)
        if call is None:
            break
        cid, capability, arguments = call['id'], call['capability'], call.get('arguments') or {}
        state, mode, result, error = 'FAILED', 'LIVE', None, None
        if capability not in LIVE:
            state, mode, error = 'BLOCKED', 'BLOCKED', BLOCK_REASON[CAPABILITIES[capability]]
        elif not _matches(contracts[capability], arguments):
            error = 'Nieprawidłowe parametry dla tej funkcji (sprawdź sygnaturę).'
        else:
            try:
                if gateway is None:
                    gateway = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), store=SupabaseStore.from_env(env),
                                    budget=int(env.get('HQ_VG2_BUDGET') or '60'), pace_s=float(env.get('HQ_VG2_PACE_S') or '2.0'))
                result = jsonable(execute(gateway, capability, arguments))
                state = 'DONE'
                if isinstance(result, dict) and result.get('ok') is False:
                    state, error = 'FAILED', str(result.get('error') or result.get('status') or 'Vinted odrzucił żądanie')[:500]
            except ConfigError as exc:
                error = f'Sesja Gateway nieprawidłowa: {exc}'
            except GatewayStop as exc:
                error = ('Vinted odmówił dostępu (403); dalsze żądania w tym przebiegu wstrzymane.'
                         if exc.reason == 'denied_latched' else f'Gateway zatrzymał żądanie: {exc.reason}')
            except (up_http.ApiError, ValueError, TypeError, KeyError) as exc:
                error = str(exc)[:500] or type(exc).__name__
        hq.finish(cid, state, mode, result, error)
        counts[state] = counts.get(state, 0) + 1
        print(f'{cid} {capability} {state}')
        if gateway is not None and gateway.guard.denied:
            break
    if gateway is not None and gateway.persist_error:
        print(f'::error title=Gateway session not persisted::{gateway.persist_error}')
        return 1
    print(json.dumps({'processed': counts, 'attempts': gateway.guard.attempts if gateway else 0}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
