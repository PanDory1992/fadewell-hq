import json,base64,hashlib,unittest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from vinted_cached_session_probe import AAD,run,access_from_sealed
from vinted_read_adapter import Reply

def sealed(exp=1000,duplicate=False):
    token='fixture.'+base64.urlsafe_b64encode(json.dumps({'exp':exp}).encode()).decode().rstrip('=')+'.signature'
    data=f'access_token_web={token}; refresh_token_web=never-use; other=private'
    if duplicate:data+='; access_token_web=second'
    nonce=b'0'*12
    return base64.b64encode(nonce+AESGCM(hashlib.sha256(b'fixture-key').digest()).encrypt(nonce,data.encode(),AAD))
class CacheTests(unittest.TestCase):
    def test_only_access_credential(self):
        c=access_from_sealed(sealed(),'fixture-key',now=100)
        self.assertTrue(c.value.startswith('access_token_web='));self.assertNotIn('refresh_token',c.value);self.assertNotIn('other=',c.value)
    def test_unavailable_never_calls_transport(self):
        for blob,key in ((sealed(100),'fixture-key'),(sealed(150),'fixture-key'),(sealed(),'wrong-key'),(sealed(duplicate=True),'fixture-key'),(b'invalid','fixture-key')):
            report=run(blob,key,42,now=100,source_factory=lambda c:self.fail('transport called'))
            self.assertEqual(report['result'],'cache_unavailable_or_expired')
    def test_verified_identity_once(self):
        calls=[]
        class Fixture:
            def identity(self):calls.append(1);return Reply(200,{'user':{'id':42,'name':'private'}})
        report=run(sealed(),'fixture-key',42,now=100,source_factory=lambda c:Fixture())
        self.assertTrue(report['authenticated_identity_verified']);self.assertEqual(calls,[1]);self.assertNotIn('private',json.dumps(report))
    def test_denial_once(self):
        calls=[]
        class Fixture:
            def identity(self):calls.append(1);return Reply(403,None)
        report=run(sealed(),'fixture-key',42,now=100,source_factory=lambda c:Fixture())
        self.assertEqual(report['http_status'],403);self.assertEqual(calls,[1])
if __name__=='__main__':unittest.main()
