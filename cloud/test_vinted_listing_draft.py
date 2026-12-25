import tempfile
import unittest

import vinted_listing_draft as ld
import vinted_upstream_gateway as gw
from test_vinted_relist import R, FakeClient, Store, listing, merged

FIELDS = {'title': "Levi's - 501 - Button Fly Jeans - Mid Blue - W32 L32", 'description': 'Opis pary', 'price': 179,
          'catalog_id': 1819, 'condition': 2, 'brand_id': 10, 'brand': "Levi's", 'color_ids': [9, 26], 'package_size_id': 2,
          'attributes': {'size': [1640], 'material': [44, 303]}}


def row(**extra):
    out = {'id': 'draft-1', 'item_id': 'DEN-400', 'state': 'RUNNING', 'fields': dict(FIELDS), 'photo_keys': ['draft-1/00.jpg', 'draft-1/01.jpg'],
           'steps': []}
    out.update(extra)
    return out


def storage(key):
    return b'jpeg', 'image/jpeg'


class CleanFieldsTest(unittest.TestCase):
    def test_confirmed_fields_pass(self):
        out = ld.clean_fields(FIELDS)
        self.assertEqual(out['price'], 179.0)
        self.assertEqual(out['currency'], 'PLN')

    def test_unknown_or_missing_fields_refused(self):
        with self.assertRaises(ValueError):
            ld.clean_fields({**FIELDS, 'photo_urls': ['x']})
        for key in ('title', 'price', 'catalog_id', 'condition', 'package_size_id'):
            bad = dict(FIELDS)
            bad.pop(key)
            with self.assertRaises(ValueError):
                ld.clean_fields(bad)


class CreateTest(unittest.TestCase):
    def test_creates_one_draft_with_photos_and_fields(self):
        client, store = FakeClient(gw.Guard(budget=10)), Store()
        out = ld.run_create(client, client.guard, row(), save=store.save, storage_get=storage, workdir=tempfile.mkdtemp())
        self.assertEqual(out['state'], 'DRAFT_READY')
        self.assertEqual(merged(store)['draft_vinted_item_id'], '7000000003')
        self.assertEqual([c[0] for c in client.calls], ['draft'])
        self.assertEqual(client.calls[0][1], 2)
        self.assertNotIn('photo_urls', client.calls[0][2])
        self.assertEqual(client.guard.allowed_writes, frozenset())

    def test_bad_fields_send_nothing(self):
        client, store = FakeClient(gw.Guard(budget=10)), Store()
        out = ld.run_create(client, client.guard, row(fields={**FIELDS, 'price': 0}), save=store.save, storage_get=storage,
                            workdir=tempfile.mkdtemp())
        self.assertEqual(out['state'], 'FAILED')
        self.assertEqual(client.calls, [])

    def test_server_error_asks_to_check_drafts(self):
        client, store = FakeClient(gw.Guard(budget=10), draft=R(520, None)), Store()
        out = ld.run_create(client, client.guard, row(), save=store.save, storage_get=storage, workdir=tempfile.mkdtemp())
        self.assertEqual(out['state'], 'FAILED')
        self.assertIn('zajrzyj do szkiców', merged(store)['error'])

    def test_refused_draft_fails(self):
        client, store = FakeClient(gw.Guard(budget=10), draft=R(400, {'code': 99, 'message': 'invalid'})), Store()
        out = ld.run_create(client, client.guard, row(), save=store.save, storage_get=storage, workdir=tempfile.mkdtemp())
        self.assertEqual(out['state'], 'FAILED')


class CheckTest(unittest.TestCase):
    def check(self, cur):
        client, store = FakeClient(gw.Guard(budget=10), cur=cur), Store()
        out = ld.run_check(client, row(state='DRAFT_READY', draft_vinted_item_id='7000000003'), save=store.save, rpc=store.rpc)
        return out, store, client

    def test_published_links_den_and_keeps_text(self):
        out, store, client = self.check(listing(id=7000000003, is_draft=False, description='Final text'))
        self.assertEqual(out['state'], 'DONE')
        self.assertEqual(client.calls, [('read', 7000000003)])
        name, body = store.rpcs[0]
        self.assertEqual(name, 'link_hq_listing_draft')
        self.assertEqual(body['p_new_id'], '7000000003')
        self.assertEqual(body['p_published']['description'], 'Final text')

    def test_still_draft_waits(self):
        out, store, _ = self.check(listing(id=7000000003, is_draft=True))
        self.assertEqual(out['state'], 'DRAFT_READY')
        self.assertEqual(store.rpcs, [])


if __name__ == '__main__':
    unittest.main()
