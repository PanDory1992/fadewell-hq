import json
import unittest
from vinted_gateway_probe import probe
from vinted_read_adapter import Reply, ReadFailed
from test_vinted_read_adapter import raw, page

class Source:
    def __init__(self,reply):self.reply=reply;self.calls=[]
    def page(self,seller,number):
        self.calls.append((seller,number))
        if isinstance(self.reply,Exception):raise self.reply
        return self.reply

class ProbeTests(unittest.TestCase):
    def test_page_only_not_identity_or_complete(self):
        s=Source(page([raw()],2,200));r=probe(s,42)
        self.assertEqual(r['result'],'wardrobe_page_read')
        self.assertTrue(r['listing_scope_verified'])
        self.assertFalse(r['authenticated_identity_verified'])
        self.assertFalse(r['complete_snapshot_verified'])
        self.assertEqual(s.calls,[(42,1)])
    def test_empty_not_identity(self):
        r=probe(Source(page([],1,0)),42)
        self.assertTrue(r['schema_valid']);self.assertFalse(r['listing_scope_verified'])
    def test_denial_no_retries_or_data_leak(self):
        for status in (401,403,429,500):
            s=Source(Reply(status,'private-token'));r=probe(s,42)
            self.assertEqual(r['http_status'],status);self.assertEqual(len(s.calls),1)
            self.assertNotIn('private-token',json.dumps(r))
    def test_invalid_scope_and_schema(self):
        for reply in (page([raw(user_id=99)]),page([raw(),raw()],1,2),page([],1,1),Reply(200,{})):
            self.assertFalse(probe(Source(reply),42)['schema_valid'])
    def test_network_and_invalid_response(self):
        for err in (ReadFailed(None),ValueError('private-token')):
            s=Source(err);r=probe(s,42)
            self.assertFalse(r['schema_valid']);self.assertNotIn('private-token',json.dumps(r));self.assertEqual(len(s.calls),1)

if __name__=='__main__':unittest.main()
