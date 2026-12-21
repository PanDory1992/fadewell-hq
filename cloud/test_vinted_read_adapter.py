from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
import json
import unittest

from vinted_gateway_v2 import CAPABILITIES, UPSTREAM_REVISION
from vinted_queue_contract import Queue
from vinted_read_adapter import Reply, collect, run_fixture_job


def raw(id=1, **overrides):
    return {'id':id,'user_id':42,'price':{'amount':'99.99','currency_code':'PLN'},
            'is_closed':False,'is_draft':False,'is_reserved':False,'is_hidden':False,'is_processing':False,**overrides}


def page(items, pages=1, total=1):
    return Reply(200,{'items':items,'pagination':{'total_pages':pages,'total_entries':total}})


class FixtureSource:
    def __init__(self,*responses):
        self.responses=responses
        self.calls=[]
    def page(self,seller_id,number):
        self.calls.append((seller_id,number))
        return self.responses[number-1]


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.q=Queue(str(Path(self.tmp.name)/'q.sqlite'))
        self.now=datetime.now(timezone.utc)
    def tearDown(self):
        self.q.close()
        self.tmp.cleanup()
    def run_job(self, source):
        self.q.enqueue('account','my_items','wardrobe','manual-1',100)
        return run_fixture_job(self.q,source,'account',42,self.now,lambda:101)
    def test_paginated_snapshot(self):
        s=FixtureSource(page([raw()],2,2),page([raw(2,is_hidden=True)],2,2))
        result=self.run_job(s)
        self.assertEqual([x.status for x in result.listings],['active','hidden'])
        self.assertEqual(s.calls,[(42,1),(42,2)])
        self.assertEqual(self.q.health('account')['health'],'healthy')
    def test_later_page_denial_stops_and_blocks_photo(self):
        s=FixtureSource(page([raw()],3,3),Reply(403,'synthetic denial'),page([raw(3)],3,3))
        self.assertIsNone(self.run_job(s))
        self.assertEqual(len(s.calls),2)
        self.q.enqueue('account','get_transaction','photo','photo-1',102)
        self.assertIsNone(self.q.claim('account',103))
        self.assertEqual(self.q.health('account')['health'],'access_denied')
    def test_unstable_counts_not_published(self):
        s=FixtureSource(page([raw()],2,2),page([raw(2)],2,3))
        self.assertIsNone(self.run_job(s))
        self.assertIsNone(self.q.health('account')['last_success'])
    def test_closed_not_sold(self):
        s=FixtureSource(page([raw(is_closed=True)]))
        self.assertEqual(collect(s,42,self.now).listings[0].status,'unknown')
    def test_wrong_seller_conflicting_identity(self):
        s=FixtureSource(page([raw(user={'id':43})]))
        self.assertIsNone(self.run_job(s))
    def test_missing_pagination(self):
        self.assertIsNone(self.run_job(FixtureSource(Reply(200,{'items':[]}))))
    def test_all_60_signatures_present_and_disabled(self):
        manifest=json.loads(Path(__file__).with_name('vinted_capabilities.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['upstream_revision'],UPSTREAM_REVISION)
        rows=manifest['capabilities']
        self.assertEqual(len(rows),60)
        self.assertEqual({x['name']:x['kind'] for x in rows},{x:y.value for x,y in CAPABILITIES.items()})
        self.assertTrue(all('signature' in x and not x['live'] for x in rows))


if __name__ == '__main__':
    unittest.main()
