"""Owner-session wardrobe read for the hourly HQ collector (audit P1-4).

The public wardrobe endpoint hides the owner's statistics: every listing came
back with ``view_count = 0`` and HQ showed zero views for the whole shop. The
same endpoint read with the owner's Gateway session carries real views and
favourites, plus listing flags.

Semantics stay those of the public shop: only listings a buyer can see are
returned (active or reserved). Closed, hidden, draft and processing listings
are dropped here; a missing listing never means "sold" (the collector and the
sales reconciliation decide that from Vinted orders, not from absence).

Any failure (no session, 401, 403, partial pagination, budget) returns
``None`` and the collector falls back to the anonymous public read, so the
hourly snapshot never stops because of the account session.
"""
from __future__ import annotations

import os
import time
from typing import Optional

HIDDEN_FROM_BUYERS = ('is_closed', 'is_hidden', 'is_draft', 'is_processing')


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    if (env.get('VINTED_TRANSPORT') or 'gateway').strip().lower() == 'legacy':
        return False
    if (env.get('HQ_VG2_ACCOUNT_READ') or 'true').strip().lower() in {'0', 'false', 'no', 'off'}:
        return False
    return bool(env.get('SUPABASE_URL') and env.get('SUPABASE_SERVICE_ROLE_KEY'))


def buyer_visible(item: dict) -> bool:
    return not any(item.get(flag) is True for flag in HIDDEN_FROM_BUYERS)


def listing_state(item: dict) -> str:
    """State of one listing on the owner's account (closed first: a sold listing is closed)."""
    if item.get('is_closed') is True:
        return 'CLOSED'
    if item.get('is_draft') is True:
        return 'DRAFT'
    if item.get('is_hidden') is True:
        return 'HIDDEN'
    if item.get('is_processing') is True:
        return 'UNDER_REVIEW'
    if item.get('is_reserved') is True:
        return 'RESERVED'
    return 'ACTIVE'


def state_rows(items) -> list:
    rows = []
    for item in items:
        price = item.get('price')
        amount = price.get('amount') if isinstance(price, dict) else price
        try:
            amount = float(amount) if amount not in (None, '') else None
        except (TypeError, ValueError):
            amount = None
        rows.append({'vinted_item_id': str(item['id']), 'state': listing_state(item), 'title': item.get('title'),
                     'price_pln': amount,
                     'flags': {flag: item.get(flag) for flag in ('is_closed', 'is_draft', 'is_hidden', 'is_processing',
                                                                 'is_reserved', 'is_visible', 'item_closing_action')
                               if flag in item}})
    return rows


def persist_states(env, items, read_at: str) -> None:
    """Record the complete account read (every listing with its state). Never fatal."""
    import requests
    url, key = env.get('SUPABASE_URL'), env.get('SUPABASE_SERVICE_ROLE_KEY')
    headers = {'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    try:
        r = requests.post(f'{url.rstrip("/")}/rest/v1/rpc/record_hq_vinted_listing_states', headers=headers, timeout=60,
                          json={'p': state_rows(items), 'p_read_at': read_at})
        r.raise_for_status()
        requests.post(f'{url.rstrip("/")}/rest/v1/rpc/record_hq_vinted_primary_health', headers=headers, timeout=30,
                      json={'p': {'account_ok': True}}).raise_for_status()
        print(f'Listing states recorded: {r.json()}')
    except Exception as exc:  # the snapshot must not stop because of this
        print(f'::warning title=Listing states not recorded::{type(exc).__name__}')


def read_pages(client_get, user_id: int, *, anchor: Optional[int] = None) -> Optional[dict]:
    """Read every wardrobe page; ``None`` unless the read is complete and clean."""
    items: dict = {}
    page, pages, total = 1, 1, None
    anchor = anchor or int(time.time())
    while page <= pages:
        response = client_get(page, anchor)
        if response is None or not response.ok:
            return None
        payload = response.data if isinstance(response.data, dict) else {}
        batch = payload.get('items') or []
        for item in batch:
            owner = int(item.get('user_id') or (item.get('user') or {}).get('id') or user_id)
            if owner != user_id:
                raise RuntimeError('Refusing mixed-seller Vinted response')
        pagination = payload.get('pagination') or {}
        pages = int(pagination.get('total_pages') or page)
        if pagination.get('total_entries') is not None:
            total = int(pagination['total_entries'])
        anchor = pagination.get('time') or anchor
        if not batch and page < pages:
            return None
        items.update({int(item['id']): item for item in batch})
        page += 1
    if total is not None and len(items) < total:
        return None
    return {'items': items, 'total': total}


def account_items_or_none(user_id: int, env=None) -> Optional[list]:
    env = dict(os.environ if env is None else env)
    if not enabled(env):
        return None
    try:
        from vinted_upstream_gateway import GatewayStop, SupabaseStore, build, up_http
    except Exception as exc:  # upstream not installed (legacy runner)
        print(f'Account wardrobe read unavailable ({type(exc).__name__}); using the public read')
        return None
    try:
        gateway = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), store=SupabaseStore.from_env(env),
                        budget=int(env.get('HQ_VG2_ACCOUNT_BUDGET') or '8'))
    except Exception as exc:
        print(f'Account wardrobe read unavailable ({type(exc).__name__}); using the public read')
        return None

    def get(page, anchor):
        return gateway.client.get('core', f'/wardrobe/{user_id}/items',
                                  {'page': page, 'per_page': 96, 'order': 'newest_first', 'time': anchor})

    try:
        read = read_pages(get, user_id)
    except (GatewayStop, up_http.TransportError) as exc:
        print(f'Account wardrobe read stopped ({type(exc).__name__}); using the public read')
        return None
    if read is None:
        print(f'Account wardrobe read incomplete (statuses {gateway.guard.statuses}); using the public read')
        return None
    from datetime import datetime, timezone
    persist_states(env, read['items'].values(), datetime.now(timezone.utc).isoformat())
    visible = [item for item in read['items'].values() if buyer_visible(item)]
    print(f"Account wardrobe read: {len(read['items'])} listings on the account, {len(visible)} visible to buyers, "
          f"{gateway.guard.attempts} Vinted request(s)")
    return visible


__all__ = ['HIDDEN_FROM_BUYERS', 'account_items_or_none', 'buyer_visible', 'enabled', 'listing_state', 'persist_states',
           'read_pages', 'state_rows']
