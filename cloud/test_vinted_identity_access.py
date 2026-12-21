import json
import unittest
from vinted_identity_probe import verify
from vinted_authorized_web import AuthorizedWardrobeSource, ReadCredential
from vinted_read_adapter import Reply, ReadFailed
from test_vinted_authorized_web import Opener
from vinted_access_policy import scope,permitted,Access
from vinted_gateway_v2 import CAPABILITIES, Kind

class IdentityTests(unittest.TestCase):
    def test_exact_endpoint(self):
        o=Opener(body=b'{"user":{"id":42,"login":"private-name"}}')
        s=AuthorizedWardrobeSource(ReadCredential('Authorization','Bearer fixture-only'),o)
        r=verify(s,42)
        self.assertTrue(r['authenticated_identity_verified']); self.assertEqual(len(o.calls),1)
        self.assertEqual(o.calls[0][0].full_url,'https://www.vinted.pl/api/v2/users/current')
        self.assertEqual(o.calls[0][0].get_method(),'GET')
        self.assertNotIn('private-name',json.dumps(r))
    def test_wrong_identity_or_schema(self):
        for body in (b'{"user":{"id":43}}',b'{"user":{"id":"42"}}',b'{"id":42}',b'{"user":{"id":true}}'):
            o=Opener(body=body);s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
            self.assertFalse(verify(s,42)['authenticated_identity_verified']);self.assertEqual(len(o.calls),1)
    def test_denial_once(self):
        for code in (401,403,429,500):
            o=Opener(status=code);s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
            r=verify(s,42);self.assertEqual(r['http_status'],code);self.assertFalse(r['authenticated_identity_verified']);self.assertEqual(len(o.calls),1)
    def test_invalid_expected_id_no_call(self):
        o=Opener();s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
        self.assertEqual(verify(s,True)['result'],'configuration_required'); self.assertEqual(o.calls,[])

class AccessTests(unittest.TestCase):
    def test_all_capabilities_classified(self):
        self.assertEqual(len(CAPABILITIES),60)
        for c,k in CAPABILITIES.items():
            self.assertIsInstance(scope(c),Access)
            if k is not Kind.READ:self.assertEqual(scope(c),Access.DISABLED)
    def test_public_and_private_distinct(self):
        self.assertEqual(scope('seller_items'),Access.PUBLIC)
        for c in ('my_items','list_purchases','get_transaction','whoami','wallet'):
            self.assertEqual(scope(c),Access.ACCOUNT)
    def test_permission_and_identity(self):
        flags=dict(owner_verified=True,provider_denied=False,public_approved=True,account_approved=True,identity_verified=False)
        self.assertTrue(permitted('seller_items',**flags));self.assertFalse(permitted('my_items',**flags))
        self.assertTrue(permitted('my_items',**dict(flags,identity_verified=True)))
        self.assertFalse(permitted('seller_items',**dict(flags,public_approved=False)))
        self.assertFalse(permitted('seller_items',**dict(flags,provider_denied=True)))
        self.assertFalse(permitted('seller_items',**dict(flags,owner_verified=False)))
        self.assertFalse(permitted('publish_item',**dict(flags,identity_verified=True)))

if __name__ == '__main__':unittest.main()
