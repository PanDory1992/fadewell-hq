import unittest
from urllib.error import HTTPError
from io import BytesIO
from vinted_authorized_web import AuthorizedWardrobeSource,ReadCredential,configured_source,MAX_BODY

class Response:
    status=200
    def __init__(self,url,body=b'{"items":[],"pagination":{"total_pages":1,"total_entries":0}}',mime='application/json'):
        self.url=url;self.body=body;self.headers={'Content-Type':mime}
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def geturl(self):return self.url
    def read(self,n):return self.body[:n]

class Opener:
    def __init__(self,status=200,body=None,mime='application/json'):self.calls=[];self.status=status;self.body=body;self.mime=mime
    def open(self,req,timeout):
        self.calls.append((req,timeout))
        if self.status!=200:raise HTTPError(req.full_url,self.status,'error',{'Retry-After':'180'},BytesIO(b'private error'))
        return Response(req.full_url,mime=self.mime,**({'body':self.body} if self.body is not None else {}))

class TransportTests(unittest.TestCase):
    def test_explicit_config_required(self):
        with self.assertRaises(PermissionError):configured_source({})
        with self.assertRaises(PermissionError):configured_source({'HQ_VG2_AUTH_READ_ENABLED':'true'})
    def test_authorized_read_only_url_and_anchor(self):
        o=Opener();s=AuthorizedWardrobeSource(ReadCredential('Authorization','Bearer fixture-only'),o,clock=lambda:123)
        self.assertEqual(s.page(42,1).status,200);s.page(42,2)
        for req,t in o.calls:
            self.assertTrue(req.full_url.startswith('https://www.vinted.pl/api/v2/wardrobe/42/items?'))
            self.assertIn('time=123',req.full_url);self.assertEqual(req.get_method(),'GET');self.assertEqual(t,10)
        self.assertNotIn('fixture-only',repr(s.credential))
        with self.assertRaises(ValueError):s.page(43,1)
    def test_403_no_retry(self):
        o=Opener(403);s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
        result=s.page(42,1);self.assertEqual(result.status,403);self.assertIsNone(result.body);self.assertEqual(len(o.calls),1)
    def test_429_header(self):
        o=Opener(429);s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
        self.assertEqual(s.page(42,1).retry_after,180);self.assertEqual(len(o.calls),1)
    def test_invalid_body_and_header(self):
        for o in (Opener(body=b'x'*(MAX_BODY+1)),Opener(mime='text/html')):
            with self.subTest(o=o),self.assertRaises(ValueError):AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o).page(42,1)
        with self.assertRaises(ValueError):ReadCredential('Cookie','x\r\nInjected: yes')

if __name__=='__main__':unittest.main()
