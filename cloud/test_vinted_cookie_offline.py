import json
import unittest
from datetime import datetime,timezone
from decimal import Decimal
from vinted_cookie_intake import approved_cookie,run
from vinted_authorized_web import configured_source
from vinted_read_adapter import Reply
from vinted_offline_catalog import Observation,OfflineCatalog

class CookieIntakeTests(unittest.TestCase):
    def test_only_access_cookie(self):
        c=approved_cookie('access_token_web=fixture-only');self.assertEqual(c.header,'Cookie')
        self.assertNotIn('fixture-only',repr(c))
        for value in ('refresh_token_web=fixture','access_token_web=x; refresh_token_web=y','access_token_web=x\r\nX: y','x=1','access_token_web='):
            with self.assertRaises(ValueError):approved_cookie(value)
    def test_one_identity_result_no_secret(self):
        calls=[]
        class Fixture:
            def identity(self):calls.append(True);return Reply(401,None)
        report=run(42,lambda:'access_token_web=fixture-only',lambda credential:Fixture())
        self.assertEqual(report['http_status'],401);self.assertEqual(len(calls),1);self.assertNotIn('fixture-only',json.dumps(report))
    def test_invalid_input_no_network(self):
        self.assertEqual(run(42,lambda:'bad',lambda c:self.fail('transport called'))['result'],'configuration_required_or_cancelled')
    def test_cloud_config_uses_same_cookie_policy(self):
        env={'HQ_VG2_AUTH_READ_ENABLED':'true','HQ_VG2_AUTH_MODE':'session_cookie','HQ_VG2_AUTH_SECRET':'access_token_web=fixture-only'}
        self.assertEqual(configured_source(env).credential.header,'Cookie')
        with self.assertRaises(ValueError):configured_source(dict(env,HQ_VG2_AUTH_SECRET='access_token_web=x; refresh_token_web=y'))
class OfflineTests(unittest.TestCase):
    def test_filter_no_current_claim(self):
        now=datetime.now(timezone.utc);c=OfflineCatalog([Observation(1,2,'Levis 501',Decimal('90'),'PLN',now),Observation(3,2,'Wrangler',Decimal('120'),'PLN',now)])
        r=c.search('levis',max_price=Decimal('100'));self.assertEqual([x.listing_id for x in r.records],[1]);self.assertFalse(r.is_live);self.assertFalse(r.marketplace_complete)
        self.assertEqual(c.get_item(99).records,());self.assertEqual(len(c.seller_items(2).records),2)
        self.assertIn('not evidence',r.note)
    def test_invalid_timestamp_or_duplicate(self):
        with self.assertRaises(ValueError):Observation(1,2,'x',Decimal('10'),'PLN',datetime.now())
        item=Observation(1,2,'x',Decimal('10'),'PLN',datetime.now(timezone.utc))
        with self.assertRaises(ValueError):OfflineCatalog([item,item])
if __name__=='__main__':unittest.main()
