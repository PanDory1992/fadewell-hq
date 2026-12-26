"""Offline tests for the upstream-backed Gateway transport. No network.

The pinned upstream client runs for real; only curl_cffi's Session.request is
replaced by a scripted fake, so headers, refresh and replay logic are upstream's.
"""
import base64
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from curl_cffi import requests as cffi
from vinted_mcp import http as up_http

import vinted_upstream_gateway as gw
import vinted_upstream_identity as ident
from vinted_read_adapter import ReadFailed, collect
from vinted_upstream_sources import UpstreamPurchaseSource, UpstreamWardrobeSource
from vinted_photo_contract import Receipt
from vinted_purchase_read import single_photo_plan

USER = 271911480


def jwt(sub=USER, exp_in=3600, iat=None):
    now = int(time.time())
    payload = {'exp': now + exp_in, 'iat': iat if iat is not None else now}
    if sub is not None:
        payload['sub'] = str(sub)
    enc = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip('=')
    return f'eyJhbGciOiJIUzI1NiJ9.{enc}.c2ln'


def seed(source='wizard', access=None, refresh=None, domain='pl'):
    return json.dumps({'domain': domain, 'source': source, 'cookies': {
        'access_token_web': access or jwt(), 'refresh_token_web': refresh or jwt(exp_in=86400 * 7, iat=1000),
        'anon_id': 'anon-1', 'unrelated': 'x'}})


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, session, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get('params')))
        status, body, cookies, headers = self.responses.pop(0)
        text = body if isinstance(body, str) else json.dumps(body)
        ctype = 'text/html' if isinstance(body, str) else 'application/json'
        return mock.Mock(status_code=status, text=text, headers={'content-type': ctype, **(headers or {})},
                         cookies=cookies or {})


def reply(status, body, cookies=None, headers=None):
    return (status, body, cookies, headers)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sealed = Path(self.tmp.name) / 'state.enc'
        patcher = mock.patch.object(up_http, '_pace', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def network(self, *responses):
        fake = Fake(*responses)
        patcher = mock.patch.object(cffi.Session, 'request', autospec=True, side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class SeedAndSealTest(Base):
    def test_upstream_session_json_and_cookie_export_are_accepted(self):
        state = gw.parse_seed(seed())
        self.assertEqual(state.source, 'wizard')
        self.assertNotIn('unrelated', state.cookies)
        export = json.dumps([{'name': 'access_token_web', 'value': jwt(), 'domain': '.vinted.pl'},
                             {'name': 'refresh_token_web', 'value': jwt(), 'domain': '.vinted.pl'}])
        self.assertEqual(gw.parse_seed(export).source, 'cookies')

    def test_bad_seeds_fail_without_network(self):
        cases = {'': 'seed_missing', seed(domain='es'): 'seed_wrong_domain', '{"cookies":{"x":"1"}}':
                 'seed_has_no_session_cookies', seed(access=jwt(sub=None), refresh=jwt(sub=None)): 'seed_is_anonymous'}
        for text, reason in cases.items():
            with self.subTest(reason=reason), self.assertRaises(gw.ConfigError) as ctx:
                gw.parse_seed(text)
            self.assertEqual(str(ctx.exception), reason)

    def test_seal_belongs_to_its_seed_and_newest_tokens_win(self):
        s = seed()
        state = gw.parse_seed(s)
        state.cookies['refresh_token_web'] = jwt(iat=5000)
        gw.write_sealed(self.sealed, state, s)
        self.assertEqual(gw.choose_state(s, self.sealed).origin, 'sealed')
        self.assertIsNone(gw.unseal(self.sealed.read_bytes(), seed(refresh=jwt(iat=9000))))
        relogin = seed(refresh=jwt(iat=9000))
        self.assertEqual(gw.choose_state(relogin, self.sealed).origin, 'seed')
        self.assertNotIn(b'refresh_token_web', self.sealed.read_bytes())


class GuardTest(Base):
    def test_writes_foreign_hosts_and_budget_never_reach_network(self):
        fake = self.network(reply(200, {'user': {'id': USER}}))
        g = gw.build(seed(), self.sealed, budget=1)
        for call, reason in ((lambda: g.client.send('POST', 'core', '/items', {}), 'write_blocked'),
                             (lambda: g.client.get('https://example.com', '/x'), 'host_not_allowed')):
            with self.subTest(reason=reason), self.assertRaises(gw.GatewayStop) as ctx:
                call()
            self.assertEqual(ctx.exception.reason, reason)
        g.client.get('core', '/users/current')
        with self.assertRaises(gw.GatewayStop) as ctx:
            g.client.get('core', '/users/current')
        self.assertEqual(ctx.exception.reason, 'budget_exhausted')
        self.assertEqual(len(fake.calls), 1)

    def test_anti_bot_403_latches_and_is_not_retried(self):
        fake = self.network(reply(403, '<html>blocked</html>'))
        g = gw.build(seed(), self.sealed)
        self.assertTrue(g.client.get('core', '/users/current').blocked)
        with self.assertRaises(gw.GatewayStop) as ctx:
            g.client.get('core', '/users/current')
        self.assertEqual(ctx.exception.reason, 'denied_latched')
        self.assertEqual(len(fake.calls), 1)


class IdentityTest(Base):
    def env(self, s=None, **extra):
        return {'HQ_VG2_UPSTREAM_ENABLED': 'true', 'VINTED_USER_ID': str(USER), 'VINTED_GATEWAY_SESSION_SEED': s or seed(),
                'HQ_VG2_SESSION_FILE': str(self.sealed), **extra}

    def test_disabled_or_unconfigured_makes_no_request(self):
        fake = self.network()
        self.assertEqual(ident.run({})[0], 2)
        self.assertEqual(ident.run(self.env(s='nothing'))[1]['outcome'], 'config_error')
        self.assertEqual(fake.calls, [])

    def test_verified_identity_report_is_redacted(self):
        s = seed()
        fake = self.network(reply(200, {'user': {'id': USER, 'login': 'secret-login', 'email': 'x@y'}}))
        code, report = ident.run(self.env(s))
        self.assertEqual((code, report['outcome'], report['attempts']), (0, 'verified', 1))
        self.assertEqual(fake.calls[0][1], 'https://www.vinted.pl/api/v2/users/current')
        text = json.dumps(report)
        for secret in ('secret-login', 'x@y', json.loads(s)['cookies']['refresh_token_web']):
            self.assertNotIn(secret, text)

    def test_expired_access_refreshes_once_and_seals_rotated_tokens(self):
        s = seed()
        new_refresh = jwt(exp_in=86400 * 7, iat=7777)
        fake = self.network(reply(401, {'code': 100}), reply(200, {}, {'access_token_web': jwt(), 'refresh_token_web': new_refresh}),
                            reply(200, {'user': {'id': USER}}))
        code, report = ident.run(self.env(s))
        self.assertEqual((code, report['refreshes']), (0, 1))
        self.assertEqual(fake.calls[1][:2], ('POST', 'https://www.vinted.pl/web/api/auth/refresh'))
        self.assertEqual(gw.unseal(self.sealed.read_bytes(), s).cookies['refresh_token_web'], new_refresh)

    def test_forced_refresh_rotates_and_seals(self):
        s = seed()
        new_refresh = jwt(exp_in=86400 * 7, iat=8888)
        self.network(reply(200, {}, {'access_token_web': jwt(), 'refresh_token_web': new_refresh}), reply(200, {'user': {'id': USER}}))
        code, report = ident.run(self.env(s, HQ_VG2_FORCE_REFRESH='true'))
        self.assertEqual((code, report['forced_refresh_ok'], report['refreshes']), (0, True, 1))
        self.assertEqual(gw.unseal(self.sealed.read_bytes(), s).cookies['refresh_token_web'], new_refresh)
        self.assertNotIn(new_refresh, json.dumps(report))

    def test_browser_shared_session_is_never_refreshed(self):
        fake = self.network(reply(401, {'code': 100}))
        code, report = ident.run(self.env(seed(source='firefox')))
        self.assertEqual((code, report['outcome'], len(fake.calls)), (1, 'session_expired_shared_browser_source', 1))

    def test_declared_dedicated_cookie_export_may_refresh(self):
        fake = self.network(reply(401, {}), reply(200, {}, {'access_token_web': jwt()}), reply(200, {'user': {'id': USER}}))
        code, report = ident.run(self.env(seed(source='cookies'), HQ_VG2_SEED_DEDICATED='true'))
        self.assertEqual((code, report['refreshes'], len(fake.calls)), (0, 1, 3))

    def test_rejected_refresh_requires_new_upstream_login(self):
        self.network(reply(401, {}), reply(401, {}))
        self.assertEqual(ident.run(self.env())[1]['outcome'], 'session_revoked_relogin_required')

    def test_denial_is_reported_without_retry(self):
        fake = self.network(reply(403, '<html>cf</html>'))
        self.assertEqual(ident.run(self.env())[1]['outcome'], 'access_denied')
        self.assertEqual(len(fake.calls), 1)

    def test_wrong_account_is_not_verified(self):
        self.network(reply(200, {'user': {'id': 1}}))
        self.assertEqual(ident.run(self.env())[1]['outcome'], 'identity_mismatch')


class WardrobeTest(Base):
    def item(self, i):
        return {'id': i, 'user_id': USER, 'price': {'amount': '120.0', 'currency_code': 'PLN'}, 'title': f'Levi {i}',
                'is_closed': False, 'is_draft': False, 'is_hidden': False, 'is_reserved': False, 'is_processing': False}

    def test_upstream_pages_feed_existing_collect_contract(self):
        page = lambda n, items: reply(200, {'items': items, 'pagination': {'total_pages': 2, 'total_entries': 3, 'time': 123}})
        fake = self.network(page(1, [self.item(1), self.item(2)]), page(2, [self.item(3)]))
        g = gw.build(seed(), self.sealed)
        snap = collect(UpstreamWardrobeSource(g), USER, datetime.now(timezone.utc))
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(fake.calls[1][2]['time'], 123)
        self.assertTrue(all('/wardrobe/271911480/items' in c[1] for c in fake.calls))
        self.assertTrue(snap)

    def test_denial_mid_snapshot_fails_closed(self):
        ok = reply(200, {'items': [self.item(1)], 'pagination': {'total_pages': 2, 'total_entries': 2}})
        self.network(ok, reply(403, '<html>no</html>'))
        g = gw.build(seed(), self.sealed)
        with self.assertRaises(ReadFailed) as ctx:
            collect(UpstreamWardrobeSource(g), USER, datetime.now(timezone.utc))
        self.assertEqual(ctx.exception.status, 403)



class PurchaseTest(Base):
    def test_transaction_read_feeds_photo_plan(self):
        tx = {'id': 10, 'buyer_id': USER, 'item_ids': [5], 'item_photo': {'full_size_url': 'https://images1.vinted.net/x.jpg'}}
        fake = self.network(reply(200, {'transaction': tx}))
        g = gw.build(seed(), self.sealed)
        plan = single_photo_plan(UpstreamPurchaseSource(g).transaction(10), Receipt('10', ('DEN-1',), ('x',)),
                                 expected_buyer=USER)
        self.assertEqual(fake.calls[0][:2], ('GET', 'https://www.vinted.pl/api/v2/transactions/10'))
        self.assertEqual(plan[0].den_id, 'DEN-1')



class FakeStore:
    paused = False

    def __init__(self, legacy=None, fail=False):
        self.legacy, self.fail, self.saves = legacy, fail, 0
        self.cookies, self.source, self.iat = None, None, 0

    def vinted_paused(self):
        return self.paused

    def load_session(self):
        return gw.SessionState(dict(self.cookies), self.source, 'store') if self.cookies else None

    def save_session(self, state, sealed=None):
        if self.fail:
            raise OSError('session_store_save_failed: test')
        self.saves += 1
        if state.refresh_iat >= self.iat:
            self.cookies, self.source, self.iat = dict(state.cookies), state.source, state.refresh_iat
        return True

    def load(self):
        return self.legacy


class StoreTest(Base):
    def test_hot_button_stops_before_any_session(self):
        store = FakeStore()
        store.paused = True
        with self.assertRaises(gw.VintedPaused):
            gw.build('', store=store)
        self.assertEqual(store.saves, 0)

    def test_seed_and_legacy_sealed_state_migrate_into_vault(self):
        s = seed()
        store = FakeStore()
        gw.build(s, None, store=store)
        self.assertEqual(store.iat, gw.parse_seed(s).refresh_iat)
        newer = gw.parse_seed(s)
        newer.cookies['refresh_token_web'] = jwt(iat=6000)
        store2 = FakeStore(legacy=gw.seal(newer, s))
        g = gw.build(s, None, store=store2)
        self.assertEqual((g.state.origin, store2.iat), ('sealed', 6000))
        self.assertEqual(gw.choose_state(s, None, store2).origin, 'store')

    def test_vault_session_works_without_seed_and_newer_login_wins(self):
        store = FakeStore()
        store.cookies, store.source, store.iat = {'access_token_web': jwt(), 'refresh_token_web': jwt(iat=7000)}, 'wizard', 7000
        g = gw.build('', None, store=store)
        self.assertEqual((g.state.origin, store.saves), ('store', 0))
        self.assertEqual(gw.choose_state(seed(), None, store).origin, 'store')
        with self.assertRaises(gw.ConfigError):
            gw.choose_state('', None, FakeStore())

    def test_rotation_reaches_store_and_failure_is_reported(self):
        s = seed()
        store = FakeStore()
        new_refresh = jwt(iat=9999)
        self.network(reply(200, {}, {'access_token_web': jwt(), 'refresh_token_web': new_refresh}))
        g = gw.build(s, None, store=store)
        self.assertTrue(g.client.refresh())
        self.assertEqual(store.cookies['refresh_token_web'], new_refresh)
        broken = FakeStore()
        g2 = gw.build(s, None, store=broken)
        broken.fail = True
        g2.client.http.on_unauthorized = None
        g2.client._persist()
        self.assertIn('session_store_save_failed', g2.persist_error)


class AdapterTest(Base):
    def test_requests_face_for_legacy_collectors(self):
        from vinted_gateway_http import GatewayHTTP
        fake = self.network(reply(200, {'items': []}), reply(403, '<html>x</html>'))
        http = GatewayHTTP(gw.build_anonymous())
        r = http.get('https://www.vinted.pl/api/v2/wardrobe/1/items', params={'page': 1},
                     headers={'User-Agent': 'Mozilla/old', 'Accept': 'application/json'}, timeout=30)
        self.assertEqual((r.status_code, r.json()), (200, {'items': []}))
        self.assertEqual(fake.calls[0][2], {'page': 1})
        blocked = http.get('https://www.vinted.pl/items/5')
        self.assertEqual(blocked.status_code, 403)
        again = http.get('https://www.vinted.pl/items/6')
        self.assertEqual(again.status_code, 403)
        self.assertEqual(len(fake.calls), 2)
        import requests
        with self.assertRaises(requests.HTTPError):
            again.raise_for_status()



class BuyerTest(Base):
    def test_purchase_reads_use_gateway_session_and_legacy_endpoints(self):
        import os
        from purchase_photo_gateway import GatewayBuyer
        fake = self.network(reply(200, {'user': {'id': USER}}),
                            reply(200, {'my_orders': [{'transaction_id': 10, 'conversation_id': 'uuid-1', 'photo_url': 'https://images1.vinted.net/o.jpg'}]}),
                            reply(200, {'transaction': {'id': 10, 'item': {'id': 5, 'photo': {'url': 'https://images1.vinted.net/a.jpg'}}}}),
                            reply(200, {'transaction': {'id': 10, 'item_ids': [5]}}))
        with mock.patch.dict(os.environ, {'VINTED_GATEWAY_SESSION_SEED': seed(), 'VINTED_USER_ID': str(USER)}, clear=False):
            os.environ.pop('SUPABASE_URL', None)
            buyer = GatewayBuyer.from_env()
        self.assertEqual(buyer.orders()[0]['transaction_id'], 10)
        tx = buyer.transaction('uuid-1')
        self.assertEqual((tx['id'], tx['item_ids'], tx['item_photo']['full_size_url']), (10, [5], 'https://images1.vinted.net/a.jpg'))
        self.assertEqual(buyer.transaction('uuid-1')['item_photo']['full_size_url'], 'https://images1.vinted.net/o.jpg')
        self.assertEqual([c[1] for c in fake.calls], ['https://www.vinted.pl/api/v2/users/current',
            'https://api.vinted.pl/escrow-orders/api/v2/current-user/escrow-orders',
            'https://www.vinted.pl/api/v2/transactions/10', 'https://www.vinted.pl/api/v2/transactions/10'])
        self.assertEqual(buyer.cookie_header(), '')

    def test_wrong_account_is_refused(self):
        import os
        from purchase_photo_gateway import GatewayBuyer
        self.network(reply(200, {'user': {'id': 1}}))
        with mock.patch.dict(os.environ, {'VINTED_GATEWAY_SESSION_SEED': seed(), 'VINTED_USER_ID': str(USER)}):
            os.environ.pop('SUPABASE_URL', None)
            with self.assertRaises(RuntimeError):
                GatewayBuyer.from_env()



class ToolsTest(Base):
    def run_queue(self, calls, *responses):
        import os
        import vinted_gateway_tools as tools
        queue, done = list(calls), []

        class FakeHq:
            def __init__(self, *a):
                pass

            def vinted_paused(self):
                return False

            def rpc(self, name, body):
                return 0

            def claim(self, run_id):
                return queue.pop(0) if queue else None

            def claim_relist(self, run_id):
                return None

            def claim_draft_check(self, run_id):
                return None

            def claim_listing_draft(self, run_id):
                return None

            def claim_listing_draft_check(self, run_id):
                return None

            def finish(self, cid, state, mode, result=None, error=None):
                done.append((cid, state, mode, result, error))

        fake = self.network(*responses)
        env = {'SUPABASE_URL': 'https://x.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'k', 'VINTED_GATEWAY_SESSION_SEED': seed()}
        with mock.patch.object(tools, 'Hq', FakeHq), mock.patch.object(tools, 'SupabaseStore') as store, \
                mock.patch.dict(os.environ, env):
            store.from_env.return_value = None
            code = tools.main()
        return code, done, fake

    def test_read_tool_runs_upstream_function_and_writes_are_blocked(self):
        calls = [{'id': '1', 'capability': 'whoami', 'arguments': {}},
                 {'id': '2', 'capability': 'send_message', 'arguments': {'conversation_id': 'x', 'text': 'hi'}},
                 {'id': '3', 'capability': 'checkout_pay', 'arguments': {}},
                 {'id': '4', 'capability': 'get_item', 'arguments': {'item': 5}}]
        code, done, fake = self.run_queue(calls, reply(200, {'user': {'id': USER, 'login': 'falka.falka35'}}))
        self.assertEqual(code, 0)
        self.assertEqual([(d[0], d[1], d[2]) for d in done], [('1', 'DONE', 'LIVE'), ('2', 'BLOCKED', 'BLOCKED'),
                                                              ('3', 'BLOCKED', 'BLOCKED'), ('4', 'FAILED', 'LIVE')])
        self.assertEqual(done[0][3]['id'], USER)
        self.assertEqual(len(fake.calls), 1)

    def test_purchases_use_polish_orders_endpoint(self):
        calls = [{'id': '1', 'capability': 'list_purchases', 'arguments': {'status': 'all'}}]
        code, done, fake = self.run_queue(calls, reply(200, {'my_orders': [{'transaction_id': 1, 'status': 'Completed'}]}))
        self.assertEqual(done[0][1], 'DONE')
        self.assertEqual(done[0][3]['orders'][0]['transaction_id'], 1)
        self.assertEqual(fake.calls[0][1], 'https://api.vinted.pl/escrow-orders/api/v2/current-user/escrow-orders')
        self.assertEqual(fake.calls[0][2]['type'], 'purchased')

    def test_denial_stops_the_run(self):
        calls = [{'id': '1', 'capability': 'list_inbox', 'arguments': {}}, {'id': '2', 'capability': 'whoami', 'arguments': {}}]
        code, done, fake = self.run_queue(calls, reply(403, '<html>no</html>'))
        self.assertEqual([d[1] for d in done], ['FAILED'])
        self.assertEqual(len(fake.calls), 1)

    def test_confirmed_chat_writes_open_one_endpoint(self):
        ok = {'requested_via': 'CHAT', 'approved_at': '2026-12-22T10:00:00Z', 'approval': {'confirmed_words': 'tak'}}
        calls = [{'id': '1', 'capability': 'send_message', 'arguments': {'conversation_id': '123', 'text': 'OK'}, **ok},
                 {'id': '2', 'capability': 'send_message', 'arguments': {'conversation_id': '123', 'text': 'OK'}},
                 {'id': '3', 'capability': 'counter_offer', 'arguments': {'transaction_id': 10, 'price': 150}, **ok},
                 {'id': '4', 'capability': 'edit_item', 'arguments': {'item': '5', 'catalog_id': 1}, **ok},
                 {'id': '5', 'capability': 'send_message', 'arguments': {'conversation_id': '123', 'text': 'OK'},
                  'requested_via': 'CHAT', 'approved_at': '2026-12-22T10:00:00Z', 'approval': {}}]
        code, done, fake = self.run_queue(calls, reply(200, {'reply': {'id': 1}}), reply(200, {'offer': {'id': 2}}))
        self.assertEqual(code, 0)
        self.assertEqual([(d[0], d[1]) for d in done], [('1', 'DONE'), ('2', 'BLOCKED'), ('3', 'DONE'), ('4', 'FAILED'), ('5', 'BLOCKED')])
        self.assertEqual([c[1] for c in fake.calls], ['https://api.vinted.pl/messaging/main/conversations/123/replies',
                                                      'https://www.vinted.pl/api/v2/transactions/10/offers'])
        self.assertIn('tylko cena', done[3][4])

    def test_storage_retry_only_on_server_errors(self):
        import requests
        import vinted_gateway_tools as tools

        def responses(*codes):
            seq = list(codes)

            def send():
                r = requests.Response()
                r.status_code = seq.pop(0)
                return r
            return send, seq
        send, seq = responses(520, 502, 200)
        self.assertEqual(tools.storage_retry(send, sleep=lambda s: None).status_code, 200)
        send, seq = responses(520, 520, 520)
        with self.assertRaises(requests.HTTPError):
            tools.storage_retry(send, sleep=lambda s: None)
        send, seq = responses(403, 200)
        with self.assertRaises(requests.HTTPError):
            tools.storage_retry(send, sleep=lambda s: None)
        self.assertEqual(seq, [200])

    def test_chat_write_endpoints(self):
        import vinted_gateway_tools as tools
        self.assertEqual(tools.chat_write_endpoint('edit_item', {'item': '5', 'price': 159}), ('PUT', '/api/v2/item_upload/items/5'))
        self.assertEqual(tools.chat_write_endpoint('respond_offer', {'transaction_id': 1, 'offer_request_id': 2, 'accept': False}),
                         ('PUT', '/api/v2/transactions/1/offer_requests/2/reject'))
        for cap, args in (('edit_item', {'item': '5', 'photo_urls': ['x']}), ('send_message', {'item': '5', 'text': 'x'}),
                          ('delete_item', {'item': '5'}), ('respond_offer', {'transaction_id': 1, 'offer_request_id': 2, 'accept': 'yes'})):
            with self.assertRaises(ValueError):
                tools.chat_write_endpoint(cap, args)

    def test_lookup_posts_allowed_other_posts_refused(self):
        g = gw.build(seed(), None)
        g.guard.check('POST', 'https://www.vinted.pl/api/v2/offers/request_options')
        with self.assertRaises(gw.GatewayStop):
            g.guard.check('POST', 'https://www.vinted.pl/api/v2/items/5/delete')


if __name__ == '__main__':
    unittest.main()
