"""Run owner-queued calls of the 60 figurophobia/vinted-mcp tools.

Rows come from ``hq_vinted_gateway_calls`` (created only by the owner-checked
Edge function ``hq-vinted-tools``). Each run drains the queue oldest first, so
a workflow run cancelled by GitHub's concurrency rules loses no call.

* The 29 read tools run LIVE: the upstream tool function itself
  (``vinted_mcp.mcp_server``) on the shared Gateway session, behind the guard.
* The 27 write/automation tools and the 4 checkout tools are BLOCKED here
  (except the four owner-confirmed chat writes below);
  the guard would refuse their requests anyway.
* Results are stored for the owner only (RLS) and never printed: inbox and
  orders are private. Logs show call ids, tool names and states only.
* Four writes run only when Miki confirmed them in a Claude chat
  (``requested_via='CHAT'`` with ``approved_at``, queued through
  ``queue_hq_vinted_chat_call``): edit_item (price, title, description,
  measurements), send_message (reply), respond_offer, counter_offer. The guard
  opens exactly that one endpoint for that one call. Calls from the HQ page
  stay read-only.
* The owner's one-click relist jobs (``hq_vinted_relist_jobs``) run first,
  through ``vinted_relist`` (at most one relist and three previews per run).
  That is the only place where the guard opens a write, one step at a time.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

import vinted_listing_draft
import vinted_relist
from vinted_capability_schema import _matches, schemas
from vinted_gateway_v2 import CAPABILITIES, Kind
from vinted_upstream_gateway import UPSTREAM_SHA, ConfigError, GatewayStop, SupabaseStore, build, up_http

MAX_CALLS_PER_RUN = 10
CHAT_WRITES = frozenset({'edit_item', 'send_message', 'respond_offer', 'counter_offer'})
EDITABLE = frozenset({'item', 'price', 'title', 'description', 'measurement_width', 'measurement_length'})


def chat_write_endpoint(capability: str, args: dict) -> tuple[str, str]:
    """The single (METHOD, path) a confirmed chat write may use; ValueError when the arguments go wider."""
    keys = set(args)
    if capability == 'edit_item':
        if not keys <= EDITABLE or 'item' not in keys or len(keys) < 2:
            raise ValueError('edycja: tylko cena, tytuł, opis i wymiary jednego ogłoszenia')
        return ('PUT', f"/api/v2/item_upload/items/{int(args['item'])}")
    if capability == 'send_message':
        if keys != {'conversation_id', 'text'} or not str(args['text']).strip():
            raise ValueError('wiadomość: tylko odpowiedź w istniejącej rozmowie')
        return ('POST', f"/messaging/main/conversations/{int(args['conversation_id'])}/replies")
    if capability == 'respond_offer':
        if keys != {'transaction_id', 'offer_request_id', 'accept'} or not isinstance(args['accept'], bool):
            raise ValueError('oferta: transaction_id, offer_request_id i decyzja')
        action = 'accept' if args['accept'] else 'reject'
        return ('PUT', f"/api/v2/transactions/{int(args['transaction_id'])}/offer_requests/{int(args['offer_request_id'])}/{action}")
    if capability == 'counter_offer':
        if keys != {'transaction_id', 'price'} or float(args['price']) <= 0:
            raise ValueError('kontroferta: transaction_id i cena')
        return ('POST', f"/api/v2/transactions/{int(args['transaction_id'])}/offers")
    raise ValueError('ta funkcja nie jest dopuszczona do zapisu z czatu')


def confirmed_chat_write(call: dict) -> bool:
    return (call.get('capability') in CHAT_WRITES and call.get('requested_via') == 'CHAT'
            and bool(call.get('approved_at')) and bool((call.get('approval') or {}).get('confirmed_words')))
MAX_RELIST_PREVIEWS_PER_RUN = 3
MAX_DRAFT_CHECKS_PER_RUN = 10
LISTING_BUCKET = 'hq-listing-photos'
RELIST_BUCKET = 'hq-relist-photos'
MAX_RESULT_CHARS = 200_000
LIVE = frozenset(name for name, kind in CAPABILITIES.items() if kind is Kind.READ)
BLOCK_REASON = {
    Kind.WRITE: 'Zapis na koncie Vinted: zablokowany w HQ do osobnej decyzji właściciela dla tej funkcji.',
    Kind.AUTOMATION: 'Automatyzacja: zablokowana w HQ, bez masowych działań na koncie.',
    Kind.CHECKOUT: 'Checkout: HQ nie kupuje i nie płaci. Zakup finalizujesz w Vinted.',
}


STORAGE_RETRY_WAITS = (3, 8)


def storage_retry(send, sleep=time.sleep):
    """HQ Storage only (never Vinted): retry server errors and dropped connections twice."""
    for wait in (*STORAGE_RETRY_WAITS, None):
        try:
            r = send()
        except (requests.ConnectionError, requests.Timeout):
            if wait is None:
                raise
        else:
            if r.status_code < 500 or wait is None:
                r.raise_for_status()
                return r
        sleep(wait)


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

    def claim_relist(self, run_id: str):
        row = self.rpc('claim_hq_relist_job', {'p_run_id': run_id})
        return row if isinstance(row, dict) and row.get('id') else None

    def claim_draft_check(self, run_id: str):
        row = self.rpc('claim_hq_draft_check', {'p_run_id': run_id})
        return row if isinstance(row, dict) and row.get('id') else None

    def vinted_paused(self) -> bool:
        r = requests.get(f'{self.base}/hq_vinted_safety', headers=self.headers, params={'select': 'paused', 'id': 'eq.true'}, timeout=30)
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return bool(r.json() and r.json()[0].get('paused'))

    def claim_listing_draft(self, run_id: str):
        row = self.rpc('claim_hq_listing_draft', {'p_run_id': run_id})
        return row if isinstance(row, dict) and row.get('id') else None

    def claim_listing_draft_check(self, run_id: str):
        row = self.rpc('claim_hq_listing_draft_check', {'p_run_id': run_id})
        return row if isinstance(row, dict) and row.get('id') else None

    def patch_listing_draft(self, draft_id: str, patch: dict) -> None:
        r = requests.patch(f'{self.base}/hq_listing_drafts', headers={**self.headers, 'Prefer': 'return=minimal'},
                           params={'id': f'eq.{draft_id}'}, json=patch, timeout=30)
        r.raise_for_status()

    def listing_photo(self, key: str):
        r = storage_retry(lambda: requests.get(
            self.base.replace('/rest/v1', '/storage/v1/object') + f'/{LISTING_BUCKET}/{key}', timeout=60,
            headers={k: v for k, v in self.headers.items() if k != 'Content-Type'}))
        return r.content, r.headers.get('content-type', '').split(';')[0]

    def patch_relist(self, job_id: str, patch: dict) -> None:
        r = requests.patch(f'{self.base}/hq_vinted_relist_jobs', headers={**self.headers, 'Prefer': 'return=minimal'},
                           params={'id': f'eq.{job_id}'}, json=patch, timeout=30)
        r.raise_for_status()

    def _object(self, key: str) -> str:
        return self.base.replace('/rest/v1', '/storage/v1/object') + f'/{RELIST_BUCKET}/{key}'

    def storage_get(self, key: str):
        r = storage_retry(lambda: requests.get(self._object(key), timeout=60,
                                               headers={k: v for k, v in self.headers.items() if k != 'Content-Type'}))
        return r.content, r.headers.get('content-type', '').split(';')[0]

    def storage_put(self, key: str, data: bytes, ctype: str) -> None:
        # Our own bucket, upsert: safe to repeat. A one-off 5xx from Storage (24.12.2026:
        # a single 520) must not stop a relist before anything was changed on Vinted.
        storage_retry(lambda: requests.post(self._object(key), data=data, timeout=60,
                                            headers={**self.headers, 'Content-Type': ctype, 'x-upsert': 'true'}))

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


def fetch_photo(url: str):
    """A listing photo from Vinted's public image CDN (not through the account session)."""
    r = requests.get(url, timeout=60, headers={'User-Agent': 'Mozilla/5.0 (FADEWELL HQ relist backup)'})
    r.raise_for_status()
    ctype = r.headers.get('content-type', '').split(';')[0]
    if not ctype.startswith('image/'):
        raise ValueError('Adres zdjęcia nie zwrócił obrazu.')
    return r.content, ctype


def drain_relists(hq: 'Hq', open_gateway, run_id: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    previews = executions = 0
    while previews < MAX_RELIST_PREVIEWS_PER_RUN and executions < 1:
        job = hq.claim_relist(run_id)
        if job is None:
            break
        try:
            gateway = open_gateway()
        except ConfigError:
            failed = 'PREVIEW_FAILED' if job['state'] == 'PREVIEW_QUEUED' else 'FAILED'
            hq.patch_relist(job['id'], {'state': failed, 'finished_at': datetime.now(timezone.utc).isoformat(),
                                        'error': 'Sesja Vinted w HQ jest nieprawidłowa — zaloguj się ponownie. Nic nie zmieniono.'})
            counts[failed] = counts.get(failed, 0) + 1
            raise
        if job['state'] == 'PREVIEW_QUEUED':
            previews += 1
            try:
                out = vinted_relist.run_preview(gateway.client, job, hq.patch_relist)
            except Exception as exc:  # read-only step: nothing changed on Vinted
                out = {'state': 'PREVIEW_FAILED'}
                hq.patch_relist(job['id'], {'state': 'PREVIEW_FAILED', 'finished_at': datetime.now(timezone.utc).isoformat(),
                                            'error': f'Podgląd przerwany: {str(exc)[:200] or type(exc).__name__}'})
        else:
            executions += 1
            photos = vinted_relist.Photos(hq.storage_get, hq.storage_put, fetch_photo, vinted_relist.new_workdir())
            out = vinted_relist.run_execute(gateway.client, gateway.guard, job, save=hq.patch_relist, rpc=hq.rpc, photos=photos)
        counts[out['state']] = counts.get(out['state'], 0) + 1
        print(f"relist {job['id']} {job['state']} -> {out['state']}")
        if gateway.guard.denied:
            return counts
    checks = 0
    while checks < MAX_DRAFT_CHECKS_PER_RUN:
        job = hq.claim_draft_check(run_id)
        if job is None:
            break
        gateway = open_gateway()
        checks += 1
        try:
            out = vinted_relist.run_draft_check(gateway.client, job, save=hq.patch_relist, rpc=hq.rpc)
        except Exception as exc:  # read-only: nothing changed on Vinted, the job keeps waiting
            out = {'state': 'DRAFT_READY'}
            print(f'::warning title=Draft check failed::{type(exc).__name__}')
        key = 'DRAFT_LINKED' if out['state'] == 'DONE' else f"DRAFT_CHECK_{out['state']}"
        counts[key] = counts.get(key, 0) + 1
        if gateway.guard.denied:
            break
    return counts


def drain_listing_drafts(hq: 'Hq', open_gateway, run_id: str) -> dict[str, int]:
    """One new listing draft per run (one write step), then the publish checks (read-only)."""
    counts: dict[str, int] = {}
    job = hq.claim_listing_draft(run_id)
    gateway = None
    if job is not None:
        try:
            gateway = open_gateway()
        except ConfigError:
            hq.patch_listing_draft(job['id'], {'state': 'FAILED', 'finished_at': datetime.now(timezone.utc).isoformat(),
                                               'error': 'Sesja Vinted w HQ jest nieprawidłowa — zaloguj się ponownie. Nic nie zmieniono.'})
            raise
        out = vinted_listing_draft.run_create(gateway.client, gateway.guard, job, save=hq.patch_listing_draft,
                                              storage_get=hq.listing_photo, workdir=vinted_relist.new_workdir())
        counts[f"LISTING_{out['state']}"] = 1
        print(f"listing draft {job['id']} -> {out['state']}")
        if gateway.guard.denied:
            return counts
    checks = 0
    while checks < MAX_DRAFT_CHECKS_PER_RUN:
        job = hq.claim_listing_draft_check(run_id)
        if job is None:
            break
        gateway = open_gateway()
        checks += 1
        try:
            out = vinted_listing_draft.run_check(gateway.client, job, save=hq.patch_listing_draft, rpc=hq.rpc)
        except Exception as exc:  # read-only: nothing changed on Vinted
            out = {'state': 'DRAFT_READY'}
            print(f'::warning title=Listing draft check failed::{type(exc).__name__}')
        key = 'LISTING_LINKED' if out['state'] == 'DONE' else f"LISTING_CHECK_{out['state']}"
        counts[key] = counts.get(key, 0) + 1
        if gateway.guard.denied:
            break
    return counts

def main() -> int:
    env = dict(os.environ)
    hq = Hq(env['SUPABASE_URL'], env['SUPABASE_SERVICE_ROLE_KEY'])
    run_id = env.get('GITHUB_RUN_ID') or 'local'
    if hq.vinted_paused():
        print('::notice title=Hot button::Ruch HQ na koncie Vinted jest wstrzymany — nic nie uruchomiono.')
        return 0
    hq.rpc('expire_hq_vinted_gateway_calls', {})
    contracts = schemas()
    gateway = None
    counts: dict[str, int] = {}

    def open_gateway():
        nonlocal gateway
        if gateway is None:
            gateway = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), store=SupabaseStore.from_env(env),
                            budget=int(env.get('HQ_VG2_BUDGET') or '90'), pace_s=float(env.get('HQ_VG2_PACE_S') or '2.0'))
        return gateway

    relists: dict[str, int] = {}
    try:
        relists = drain_relists(hq, open_gateway, run_id)
    except ConfigError as exc:
        print(f'::error title=Relist not started::Gateway session invalid ({type(exc).__name__})')
    except Exception as exc:  # the call queue still runs; a running relist expires to NEEDS_CHECK
        print(f'::error title=Relist worker stopped::{type(exc).__name__}')
    try:
        relists.update(drain_listing_drafts(hq, open_gateway, run_id))
    except ConfigError as exc:
        print(f'::error title=Listing draft not started::Gateway session invalid ({type(exc).__name__})')
    except Exception as exc:  # a running draft expires to NEEDS_CHECK
        print(f'::error title=Listing draft worker stopped::{type(exc).__name__}')
    for _ in range(MAX_CALLS_PER_RUN):
        call = hq.claim(run_id)
        if call is None:
            break
        cid, capability, arguments = call['id'], call['capability'], call.get('arguments') or {}
        state, mode, result, error = 'FAILED', 'LIVE', None, None
        write = confirmed_chat_write(call)
        if capability not in LIVE and not write:
            state, mode, error = 'BLOCKED', 'BLOCKED', BLOCK_REASON[CAPABILITIES[capability]]
        elif not _matches(contracts[capability], arguments):
            error = 'Nieprawidłowe parametry dla tej funkcji (sprawdź sygnaturę).'
        else:
            try:
                open_gateway()
                if write:
                    endpoint = chat_write_endpoint(capability, arguments)
                    with vinted_relist.opened(gateway.guard, endpoint):
                        result = jsonable(execute(gateway, capability, arguments))
                else:
                    result = jsonable(execute(gateway, capability, arguments))
                state = 'DONE'
                if isinstance(result, dict) and result.get('ok') is False:
                    state, error = 'FAILED', str(result.get('error') or result.get('status') or 'Vinted odrzucił żądanie')[:500]
            except ConfigError as exc:
                error = f'Sesja Gateway nieprawidłowa: {exc}'
            except GatewayStop as exc:
                error = ('Vinted odmówił dostępu (403); dalsze żądania w tym przebiegu wstrzymane.'
                         if exc.reason == 'denied_latched' else f'Gateway zatrzymał żądanie: {exc.reason}')
            except up_http.UnknownOutcomeError:
                error = ('Wynik nieznany: połączenie zerwało się w trakcie zapisu. Sprawdź stan na Vinted, '
                         'zanim zlecisz to ponownie (HQ niczego nie ponawia samo).')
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
    print(json.dumps({'processed': counts, 'relists': relists, 'attempts': gateway.guard.attempts if gateway else 0}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
