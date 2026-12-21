import unittest
from vinted_public_web import PublicSource
from vinted_public_images import PublicImages,public_address
from test_vinted_authorized_web import Opener

class PublicTests(unittest.TestCase):
    def test_no_auth_headers(self):
        o=Opener();s=PublicSource(approved=True,permit=lambda:True,opener=o)
        s.wardrobe(42);s.seller(42);s.search('501')
        self.assertEqual(len(o.calls),3)
        for req,_ in o.calls:
            self.assertEqual(req.get_method(),'GET');self.assertFalse(req.has_header('Cookie'));self.assertFalse(req.has_header('Authorization'))
    def test_block_after_denial(self):
        for status in (401,403,429):
            o=Opener(status);s=PublicSource(approved=True,permit=lambda:True,opener=o)
            self.assertEqual(s.wardrobe(42).status,status)
            with self.assertRaises(PermissionError):s.search('501')
            self.assertEqual(len(o.calls),1)
    def test_gate_before_network(self):
        o=Opener();s=PublicSource(approved=True,permit=lambda:False,opener=o)
        with self.assertRaises(PermissionError):s.wardrobe(42)
        self.assertEqual(o.calls,[])
        with self.assertRaises(PermissionError):PublicSource()

class ImageTests(unittest.TestCase):
    @staticmethod
    def resolver(address):return lambda *a,**k:[(0,0,0,'',(address,443))]
    def test_reject_private_ip(self):
        for ip in ('127.0.0.1','10.1.1.1','169.254.169.254','::1','192.0.2.1'):
            with self.assertRaises(ValueError):public_address('images1.vinted.net',self.resolver(ip))
    def test_fixed_get_no_cookies_no_redirect(self):
        calls=[]
        class R:
            status=302
            def getheader(self,*a):return None
        class C:
            def __init__(self,h,a):calls.append((h,a))
            def request(self,m,p,headers):calls.append((m,p,headers))
            def getresponse(self):return R()
            def close(self):calls.append('close')
        s=PublicImages(permit=lambda:True,connection=C,resolver=self.resolver('8.8.8.8'))
        result=s.get('https://images1.vinted.net/example.jpg',100)
        self.assertEqual(result.status,302);self.assertEqual(len(calls),3);self.assertEqual(calls[0],('images1.vinted.net','8.8.8.8'))
        self.assertNotIn('Cookie',calls[1][2]);self.assertNotIn('Authorization',calls[1][2])
    def test_no_arbitrary_host(self):
        s=PublicImages(permit=lambda:True,connection=lambda *a:self.fail('connection'),resolver=self.resolver('8.8.8.8'))
        with self.assertRaises(ValueError):s.get('https://example.com/image.jpg',100)
if __name__=='__main__':unittest.main()
