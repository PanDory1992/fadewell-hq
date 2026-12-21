"""Read-only comparison: Gateway wardrobe reads vs the latest HQ snapshot.

Two reads through the pinned upstream client:
* public: anonymous upstream client + the unchanged legacy ``fetch_items``
  (exactly what the HQ collector publishes);
* account: the owner's Gateway session, raw wardrobe pages with listing flags.
Nothing is written to HQ. Output: counts and listing ids only.
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter

import requests

from vinted_gateway_http import GatewayHTTP
from vinted_snapshot_sync import DB_HEADERS, SCOPE, SUPABASE_URL, USER_ID, amount, fetch_items, rec_listing_ids
from vinted_upstream_gateway import GatewayStop, SupabaseStore, build, build_anonymous, up_http

FLAGS = ('is_closed', 'is_draft', 'is_hidden', 'is_reserved', 'is_processing')


def hq_latest():
    r = requests.get(f'{SUPABASE_URL}/rest/v1/hq_listing_snapshots', headers=DB_HEADERS, timeout=60,
                     params={'select': 'captured_at', 'order': 'captured_at.desc', 'limit': '1'})
    r.raise_for_status()
    at = r.json()[0]['captured_at']
    r = requests.get(f'{SUPABASE_URL}/rest/v1/hq_listing_snapshots', headers=DB_HEADERS, timeout=60,
                     params={'select': 'vinted_item_id,title,price_pln,visible', 'captured_at': f'eq.{at}', 'limit': '1000'})
    r.raise_for_status()
    return at, {str(x['vinted_item_id']): x for x in r.json()}


def public_read():
    gw = build_anonymous(budget=14)
    try:
        items = {str(i['id']): i for i in fetch_items(session=GatewayHTTP(gw), max_passes=2)}
        return {'ok': True, 'items': items, 'attempts': gw.guard.attempts, 'statuses': gw.guard.statuses}
    except Exception as exc:  # report, never hide
        return {'ok': False, 'error': f'{type(exc).__name__}: {str(exc)[:160]}', 'attempts': gw.guard.attempts,
                'statuses': gw.guard.statuses, 'items': {}}


def account_read(env):
    gw = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), store=SupabaseStore.from_env(env), budget=8)
    items, page, pages, anchor = {}, 1, 1, int(time.time())
    try:
        while page <= pages:
            r = gw.client.get('core', f'/wardrobe/{USER_ID}/items',
                              {'page': page, 'per_page': 96, 'order': 'newest_first', 'time': anchor})
            if not r.ok:
                return {'ok': False, 'status': r.status, 'items': items, 'attempts': gw.guard.attempts}
            pag = r.data.get('pagination') or {}
            pages, anchor = int(pag.get('total_pages') or page), pag.get('time') or anchor
            items.update({str(i['id']): i for i in r.data.get('items') or []})
            page += 1
        return {'ok': True, 'items': items, 'attempts': gw.guard.attempts, 'total_entries': pag.get('total_entries'),
                'persist_error': gw.persist_error}
    except (GatewayStop, up_http.TransportError) as exc:
        return {'ok': False, 'error': type(exc).__name__, 'items': items, 'attempts': gw.guard.attempts}


def main() -> int:
    env = dict(os.environ)
    excluded = set(SCOPE['excluded_live_vinted_ids']) | rec_listing_ids()
    at, hq = hq_latest()
    pub = public_read()
    acc = account_read(env)
    pub_scope = {k: v for k, v in pub['items'].items() if k not in excluded}
    acc_flags = Counter(next((f for f in FLAGS if v.get(f) is True), 'active') for v in acc['items'].values())
    acc_scope = {k: v for k, v in acc['items'].items() if k not in excluded}
    report = {
        'hq_latest_captured_at': at, 'hq_count': len(hq),
        'public': {'ok': pub['ok'], 'error': pub.get('error'), 'attempts': pub['attempts'], 'statuses': pub['statuses'],
                   'total': len(pub['items']), 'in_den_scope': len(pub_scope)},
        'account': {'ok': acc['ok'], 'status': acc.get('status'), 'error': acc.get('error'), 'attempts': acc['attempts'],
                    'total': len(acc['items']), 'advertised': acc.get('total_entries'), 'flags': dict(acc_flags),
                    'in_den_scope': len(acc_scope), 'persist_error': acc.get('persist_error')},
    }
    for name, scoped in (('public', pub_scope), ('account', acc_scope)):
        if not scoped:
            continue
        only_live = sorted(set(scoped) - set(hq))
        only_hq = sorted(set(hq) - set(scoped))
        price = sorted(k for k in set(scoped) & set(hq) if amount(scoped[k].get('price')) != hq[k]['price_pln'])
        title = sorted(k for k in set(scoped) & set(hq) if (scoped[k].get('title') or None) != hq[k]['title'])
        report[name]['vs_hq'] = {'matching_ids': len(set(scoped) & set(hq)), 'only_on_vinted': only_live,
                                 'only_in_hq': only_hq, 'price_changed': price, 'title_changed': title}
    if pub_scope and acc_scope:
        report['public_vs_account'] = {'only_public': sorted(set(pub_scope) - set(acc_scope)),
                                       'only_account': {k: next((f for f in FLAGS if acc_scope[k].get(f) is True), 'active')
                                                        for k in sorted(set(acc_scope) - set(pub_scope))}}
    line = json.dumps(report, sort_keys=True)
    print(line)
    if env.get('GITHUB_STEP_SUMMARY'):
        with open(env['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write('### Gateway v2 wardrobe vs HQ\n\n```json\n' + json.dumps(report, indent=1, sort_keys=True) + '\n```\n')
    return 0 if (pub['ok'] or acc['ok']) else 1


if __name__ == '__main__':
    sys.exit(main())
