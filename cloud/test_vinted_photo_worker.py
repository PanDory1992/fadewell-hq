import unittest
from io import BytesIO
from PIL import Image
from vinted_photo_worker import ImageReply,run_photo,inspect_image
from vinted_photo_contract import Receipt,ListingPhotos

URL='https://images1.vinted.net/sample/one.png'
URL2='https://images1.vinted.net/sample/two.png'
JOB='12345678-1234-1234-1234-123456789abc'
TOKEN='87654321-4321-4321-4321-cba987654321'

def png(color='red'):
    out=BytesIO();Image.new('RGB',(16,16),color).save(out,format='PNG');return out.getvalue()

class Harness:
    def __init__(self,replies,stage=True):self.replies=list(replies);self.stage=stage;self.calls=[];self.uploads=[]
    def rpc(self,name,params):
        self.calls.append((name,params))
        if name=='hq_vg2_claim':
            assert params['p_work_key']=='photo:123'
            return {'id':JOB,'token':TOKEN,'scope':'scope','capability':'get_transaction','work_key':'photo:123'}
        if name=='hq_vg2_permit_read':return True
        if name=='hq_vg2_stage_photos':return self.stage
        if name=='hq_vg2_finish':return True
        raise AssertionError(name)
    def get(self,url,max_bytes):self.calls.append(('get',url));return self.replies.pop(0)
    def put_verified(self,key,body,mime,digest):self.uploads.append((key,body,mime,digest))
    def run(self,enabled=True):return run_photo(self.rpc,self,self,'scope',Receipt('123',('DEN-1',),('title',)),'123',('5',),(ListingPhotos('5','title',(URL,URL2)),),enabled=enabled)

class PhotoWorkerTests(unittest.TestCase):
    def test_complete_real_decode_and_private_manifest(self):
        h=Harness([ImageReply(200,'image/png',png(),URL),ImageReply(200,'image/png',png('blue'),URL2)])
        self.assertEqual(h.run().count,2);self.assertEqual(len(h.uploads),2)
        self.assertEqual(h.calls[-1][0],'hq_vg2_stage_photos');self.assertEqual(h.calls[-1][1]['p_den_ids'],['DEN-1'])
    def test_duplicate_content_dedup(self):
        h=Harness([ImageReply(200,'image/png',png(),URL),ImageReply(200,'image/png',png(),URL2)])
        self.assertEqual(h.run().count,1);self.assertEqual(len(h.uploads),1)
    def test_second_photo_403_no_upload(self):
        h=Harness([ImageReply(200,'image/png',png(),URL),ImageReply(403,'text/html',b'denied',URL2)])
        self.assertEqual(h.run().state,'failed');self.assertEqual(h.uploads,[]);self.assertEqual(h.calls[-1][1]['p_http_status'],403)
    def test_corrupt_or_wrong_mime(self):
        for reply in (ImageReply(200,'image/png',b'not an image',URL),ImageReply(200,'image/jpeg',png(),URL),ImageReply(200,'image/png',png(),URL2)):
            with self.subTest(reply=reply):
                with self.assertRaises(ValueError):inspect_image(reply,URL)
    def test_disabled_no_activity(self):
        h=Harness([]);self.assertEqual(h.run(False).state,'disabled');self.assertEqual(h.calls,[])
    def test_stale_stage_does_not_claim_success(self):
        h=Harness([ImageReply(200,'image/png',png(),URL),ImageReply(200,'image/png',png('blue'),URL2)],stage=False)
        self.assertEqual(h.run().state,'fence_lost')

if __name__=='__main__':unittest.main()
