"""Offline tests for the HQ one-click relist (no network, no Vinted)."""
import tempfile
import unittest

from vinted_mcp import http as up_http

import vinted_relist as rl
import vinted_upstream_gateway as gw

OLD = '7000000001'


class R:
    def __init__(self, status=200, data=None):
        self.status, self.data = status, data or {}

    @property
    def ok(self):
        return 200 <= self.status < 300 and not (isinstance(self.data, dict) and self.data.get('code') not in (None, 0))

    @property
    def error_reason(self):
        return '' if self.ok else str(self.data.get('message') or self.status)


def listing(**extra):
    item = {
        'id': int(OLD), 'title': "Levi's 501 W32 L32", 'description': 'Opis', 'price': {'amount': '149.0', 'currency_code': 'PLN'},
        'catalog_id': 257, 'brand_id': 10, 'brand_dto': {'title': "Levi's"}, 'size_id': 1204, 'color1_id': 9,
        'package_size_id': 2, 'measurement_width': 41, 'measurement_length': 104,
        'item_attributes': [{'code': 'condition', 'ids': [2]}, {'code': 'material', 'ids': [44]}],
        'photos': [{'full_size_url': 'https://images1.vinted.net/a.jpg'}, {'full_size_url': 'https://images1.vinted.net/b.jpg'}],
    }
    item.update(extra)
    return item


class FakeClient:
    """Records calls; checks the guard opened exactly the write each call needs."""

    def __init__(self, guard, cur=None, gone_after=0, delete=None, publish=None, draft=None, wardrobe=None):
        self.guard, self.cur, self.calls = guard, cur or listing(), []
        self.deleted = False
        self.gone_after = gone_after
        self.delete_r = delete or R(200, {'code': 0})
        self.publish_r = publish or R(200, {'item': {'id': 7000000002, 'title': "Levi's 501 W32 L32", 'price': {'amount': '149.0'},
                                                     'photos': [{'url': 'https://images1.vinted.net/n.jpg'}]}})
        self.draft_r = draft or R(200, {'draft': {'id': 7000000003}, 'code': 0})
        self.wardrobe = wardrobe or []

    def item_draft(self, iid):
        self.calls.append(('read', iid))
        if self.deleted:
            if self.gone_after <= 0:
                return R(404, {'code': 104, 'message_code': 'not_found'})
            self.gone_after -= 1
        return R(200, {'item': self.cur})

    def delete_item(self, iid):
        assert ('POST', f'/api/v2/items/{iid}/delete') in self.guard.allowed_writes
        self.calls.append(('delete', iid))
        if isinstance(self.delete_r, Exception):
            raise self.delete_r
        if self.delete_r.ok:
            self.deleted = True
        return self.delete_r

    def publish(self, *, photo_paths, draft=False, **fields):
        assert rl.PHOTOS in self.guard.allowed_writes
        assert (rl.DRAFT if draft else rl.PUBLISH) in self.guard.allowed_writes
        assert ('POST', f'/api/v2/items/{OLD}/delete') not in self.guard.allowed_writes
        self.calls.append(('draft' if draft else 'publish', len(photo_paths), fields))
        r = self.draft_r if draft else self.publish_r
        if isinstance(r, Exception):
            raise r
        return r

    def my_id(self):
        return 1

    def user_items(self, me, page=1, per_page=96):
        self.calls.append(('wardrobe', page))
        return R(200, {'items': self.wardrobe})


class Store:
    def __init__(self):
        self.objects, self.saves, self.rpcs = {}, [], []

    def get(self, key):
        return self.objects[key], 'image/jpeg'

    def put(self, key, data, ctype):
        self.objects[key] = data

    def save(self, job_id, patch):
        self.saves.append(dict(patch))

    def rpc(self, name, body):
        self.rpcs.append((name, body))
        return {'ok': True}


def fetch(url):
    return b'jpeg-bytes', 'image/jpeg'


def job(**extra):
    row = {'id': 'job-1', 'item_id': 'DEN-100', 'old_vinted_item_id': OLD, 'state': 'RUNNING', 'mode': 'DRAFT',
           'photo_source': 'CURRENT', 'photo_paths': [], 'steps': [], 'publish_only': False, 'deleted_at': None}
    row.update(extra)
    return row


def run(client, store, row):
    photos = rl.Photos(store.get, store.put, fetch, tempfile.mkdtemp())
    return rl.run_execute(client, client.guard, row, save=store.save, rpc=store.rpc, photos=photos, sleep=lambda s: None)


def merged(store):
    out = {}
    for s in store.saves:
        out.update(s)
    return out


class GuardTest(unittest.TestCase):
    def test_writes_closed_unless_opened_for_one_step(self):
        g = gw.Guard(budget=10)
        url = f'https://www.vinted.pl/api/v2/items/{OLD}/delete'
        with self.assertRaises(gw.GatewayStop):
            g.check('POST', url)
        with rl.opened(g, rl.delete_path(OLD)):
            g.check('POST', url)
            with self.assertRaises(gw.GatewayStop):
                g.check('POST', 'https://www.vinted.pl/api/v2/items/123/delete')
            with self.assertRaises(gw.GatewayStop):
                g.check('POST', 'https://www.vinted.pl/api/v2/item_upload/items')
        with self.assertRaises(gw.GatewayStop):
            g.check('POST', url)
        self.assertEqual(g.allowed_writes, frozenset())


class PreviewTest(unittest.TestCase):
    def test_preview_keeps_measurements_and_currency(self):
        store, client = Store(), FakeClient(gw.Guard(budget=10))
        out = rl.run_preview(client, job(state='PREVIEW_QUEUED'), store.save)
        self.assertEqual(out['state'], 'PREVIEW_READY')
        fields = merged(store)['preview']['fields']
        self.assertEqual((fields['measurement_width'], fields['measurement_length'], fields['currency']), (41, 104, 'PLN'))
        self.assertEqual(fields['condition'], 2)
        self.assertEqual(fields['attributes'], {'material': [44]})
        self.assertEqual([c[0] for c in client.calls], ['read'])

    def test_listing_with_vinted_alert_is_refused(self):
        store, client = Store(), FakeClient(gw.Guard(budget=10), cur=listing(item_alert={'item_alert_type': 'delayed_publication'}))
        self.assertEqual(rl.run_preview(client, job(state='PREVIEW_QUEUED'), store.save)['state'], 'PREVIEW_FAILED')
        store, client = Store(), FakeClient(gw.Guard(budget=10), cur=listing(item_alert=None))
        self.assertEqual(rl.run_preview(client, job(state='PREVIEW_QUEUED'), store.save)['state'], 'PREVIEW_READY')

    def test_reserved_listing_is_refused(self):
        store, client = Store(), FakeClient(gw.Guard(budget=10), cur=listing(is_reserved=True))
        self.assertEqual(rl.run_preview(client, job(state='PREVIEW_QUEUED'), store.save)['state'], 'PREVIEW_FAILED')


class DraftModeTest(unittest.TestCase):
    def test_draft_first_then_delete(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50))
        out = run(client, store, job())
        self.assertEqual(out, {'state': 'DRAFT_READY', 'error': None})
        order = [c[0] for c in client.calls]
        self.assertLess(order.index('draft'), order.index('delete'))
        self.assertNotIn('publish', order)
        m = merged(store)
        self.assertEqual(m['draft_vinted_item_id'], '7000000003')
        self.assertEqual(m['backup']['photo_paths'], ['job-1/backup/00.jpg', 'job-1/backup/01.jpg'])
        self.assertIn('job-1/backup/00.jpg', store.objects)
        self.assertEqual(store.rpcs, [])

    def test_draft_failure_touches_nothing(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50), draft=R(200, {'code': 99, 'message': 'validation_error'}))
        self.assertEqual(run(client, store, job())['state'], 'FAILED')
        self.assertNotIn('delete', [c[0] for c in client.calls])

    def test_delete_refused_keeps_draft_with_warning(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50), delete=R(403, {'code': 106, 'message': 'access_denied'}))
        out = run(client, store, job())
        self.assertEqual(out['state'], 'DRAFT_READY')
        self.assertIn('Usuń je ręcznie', out['error'])


class PublishModeTest(unittest.TestCase):
    def test_delete_wait_publish_link(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50), gone_after=1)
        out = run(client, store, job(mode='PUBLISH'))
        self.assertEqual(out['state'], 'DONE')
        order = [c[0] for c in client.calls]
        self.assertEqual(order[:2], ['read', 'delete'])
        self.assertLess(order.index('delete'), order.index('publish'))
        self.assertEqual(store.rpcs[0][0], 'link_hq_owner_relist')
        self.assertEqual(store.rpcs[0][1]['p_new_id'], '7000000002')
        published = [c for c in client.calls if c[0] == 'publish'][0][2]
        self.assertEqual(published['measurement_width'], 41)

    def test_new_photos_come_from_hq(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50))
        store.objects.update({'job-1/a.jpg': b'1', 'job-1/b.jpg': b'2', 'job-1/c.jpg': b'3'})
        run(client, store, job(mode='PUBLISH', photo_source='NEW', photo_paths=['job-1/a.jpg', 'job-1/b.jpg', 'job-1/c.jpg']))
        self.assertEqual([c[1] for c in client.calls if c[0] == 'publish'], [3])

    def test_unknown_delete_never_publishes(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50), delete=up_http.UnknownOutcomeError('cut'))
        out = run(client, store, job(mode='PUBLISH'))
        self.assertEqual(out['state'], 'NEEDS_CHECK')
        self.assertNotIn('publish', [c[0] for c in client.calls])

    def test_failed_publish_after_delete_is_recoverable(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50), publish=R(200, {'code': 99, 'message': 'validation_error'}))
        out = run(client, store, job(mode='PUBLISH'))
        self.assertEqual(out['state'], 'FAILED')
        m = merged(store)
        self.assertIsNotNone(m['deleted_at'])
        self.assertEqual(len(m['backup']['photo_paths']), 2)


class RetryTest(unittest.TestCase):
    def backup(self):
        return {'fields': rl.fields_from_draft(listing()), 'photo_paths': ['job-1/backup/00.jpg']}

    def test_old_still_there_publishes_nothing(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50))
        out = run(client, store, job(mode='PUBLISH', publish_only=True, backup=self.backup()))
        self.assertEqual(out['state'], 'FAILED')
        self.assertEqual([c[0] for c in client.calls], ['read'])

    def test_lost_answer_copy_is_linked_not_republished(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50), wardrobe=[{'id': 7000000009, 'title': "Levi's 501 W32 L32"}])
        client.deleted = True
        out = run(client, store, job(mode='PUBLISH', publish_only=True, backup=self.backup()))
        self.assertEqual(out['state'], 'DONE')
        self.assertNotIn('publish', [c[0] for c in client.calls])
        self.assertNotIn('delete', [c[0] for c in client.calls])
        self.assertEqual(store.rpcs[0][1]['p_new_id'], '7000000009')

    def test_retry_republishes_from_hq_copy(self):
        store, client = Store(), FakeClient(gw.Guard(budget=50))
        store.objects['job-1/backup/00.jpg'] = b'x'
        client.deleted = True
        out = run(client, store, job(mode='PUBLISH', publish_only=True, backup=self.backup()))
        self.assertEqual(out['state'], 'DONE')
        self.assertNotIn('delete', [c[0] for c in client.calls])


if __name__ == '__main__':
    unittest.main()


class DraftCheckTest(unittest.TestCase):
    def check(self, cur=None, gone=False):
        client = FakeClient(gw.Guard(budget=10), cur=cur)
        client.deleted = gone
        store = Store()
        row = job(state='DRAFT_READY', draft_vinted_item_id='7000000003')
        out = rl.run_draft_check(client, row, save=store.save, rpc=store.rpc)
        return out, store, client

    def test_published_draft_is_linked_with_one_read(self):
        out, store, client = self.check(listing(id=7000000003, is_draft=False))
        self.assertEqual(out['state'], 'DONE')
        self.assertEqual(client.calls, [('read', 7000000003)])
        self.assertEqual(store.rpcs[0][0], 'link_hq_owner_relist')
        self.assertEqual(store.rpcs[0][1]['p_new_id'], '7000000003')

    def test_still_a_draft_keeps_waiting(self):
        out, store, _ = self.check(listing(id=7000000003, is_draft=True))
        self.assertEqual(out['state'], 'DRAFT_READY')
        self.assertEqual(store.rpcs, [])
        self.assertIn('szkic', merged(store)['steps'][-1]['note'])

    def test_gone_draft_is_never_guessed(self):
        out, store, _ = self.check(gone=True)
        self.assertEqual(out['state'], 'DRAFT_READY')
        self.assertEqual(store.rpcs, [])
