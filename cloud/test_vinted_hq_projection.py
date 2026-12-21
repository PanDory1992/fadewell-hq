import unittest
from datetime import datetime,timezone
from decimal import Decimal
from vinted_snapshot_contract import Listing,Snapshot
from vinted_hq_projection import project_wardrobe
from vinted_read_adapter import collect,Reply

def item(id,**kwargs):
    return Listing(id,42,Decimal('123.45'),'PLN','active',**kwargs)
def snapshot(*items):return Snapshot('capture',42,datetime(2026,12,21,tzinfo=timezone.utc),items)

class ProjectionTests(unittest.TestCase):
    def test_exact_columns_no_invented_counters(self):
        p=project_wardrobe(snapshot(item(1,title='Fixture',visible=True)),set(),expected_seller=42)
        self.assertEqual(p.rows[0]['title'],'Fixture');self.assertIsNone(p.rows[0]['views']);self.assertIsNone(p.rows[0]['favourites'])
        self.assertEqual(set(p.rows[0]),{'vinted_item_id','captured_at','title','price_pln','views','favourites','visible','photo_url','condition_label','source'})
    def test_rec_excluded(self):
        p=project_wardrobe(snapshot(item(1,visible=True),item(2,visible=True)),{'2'},expected_seller=42)
        self.assertEqual(p.exclusions,('2',));self.assertEqual(len(p.rows),1)
    def test_unknown_visibility_blocks_entire_projection(self):
        p=project_wardrobe(snapshot(item(1,visible=True),item(2)),set(),expected_seller=42)
        self.assertEqual(p.rows,());self.assertEqual(p.review,('2',))
    def test_wrong_account_rejected(self):
        with self.assertRaises(ValueError):project_wardrobe(snapshot(item(1)),set(),expected_seller=99)
    def test_hidden_not_sale(self):
        p=project_wardrobe(snapshot(item(1,visible=False)),set(),expected_seller=42)
        self.assertEqual(p.rows,());self.assertEqual(p.review,())
    def test_preserved_metadata_from_api_envelope(self):
        class Fixture:
            def page(self, seller,number):
                return Reply(200,{'items':[{'id':1,'user_id':42,'price':{'amount':'99.99','currency_code':'PLN'},'title':'fixture','view_count':0,'favourite_count':7,'is_visible':True,'status':{'title':'Bardzo dobry'},'photo':{'url':'https://images1.vinted.net/fixture/one.jpg'}}],'pagination':{'total_pages':1,'total_entries':1}})
        s=collect(Fixture(),42,datetime.now(timezone.utc));p=project_wardrobe(s,set(),expected_seller=42)
        self.assertEqual(p.rows[0]['views'],0);self.assertEqual(p.rows[0]['favourites'],7);self.assertEqual(p.rows[0]['condition_label'],'Bardzo dobry');self.assertTrue(p.rows[0]['photo_url'].endswith('one.jpg'))

if __name__=='__main__':unittest.main()
