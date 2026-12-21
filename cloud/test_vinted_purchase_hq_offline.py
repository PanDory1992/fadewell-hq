import unittest
from vinted_purchase_read import single_photo_plan
from vinted_photo_contract import Receipt
from vinted_read_adapter import Reply,ReadFailed
from vinted_offline_catalog import from_hq_rows
from vinted_authorized_web import AuthorizedWardrobeSource,ReadCredential
from test_vinted_authorized_web import Opener

class PurchaseTests(unittest.TestCase):
    def setUp(self):self.receipt=Receipt('10',('DEN-1',),('example',));self.payload={'id':10,'buyer_id':42,'item_ids':[5],'item_photo':{'full_size_url':'https://images1.vinted.net/x.jpg'}}
    def test_exact_transaction_buyer_photo(self):
        p=single_photo_plan(Reply(200,{'transaction':self.payload}),self.receipt,expected_buyer=42)
        self.assertEqual(p[0].den_id,'DEN-1');self.assertEqual(p[0].listing_id,'5')
    def test_reject_ambiguous_evidence(self):
        for patch in ({'buyer_id':43},{'buyer_id':None},{'item_ids':[5,6]},{'id':11},{'buyer':{'id':43}},{'item_photo':{'full_size_url':'https://evil.example/x.jpg'}}):
            with self.assertRaises(ValueError):single_photo_plan(Reply(200,{'transaction':dict(self.payload,**patch)}),self.receipt,expected_buyer=42)
        with self.assertRaises(ReadFailed):single_photo_plan(Reply(403,None),self.receipt,expected_buyer=42)
    def test_fixed_private_get_with_gate(self):
        o=Opener();s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
        with self.assertRaises(PermissionError):s.transaction(10,identity_verified=False,permit=lambda:True)
        self.assertEqual(o.calls,[]);s.transaction(10,identity_verified=True,permit=lambda:True)
        self.assertEqual(o.calls[0][0].full_url,'https://www.vinted.pl/api/v2/transactions/10')
    def test_denial_latches_account_transport(self):
        o=Opener(403);s=AuthorizedWardrobeSource(ReadCredential('Cookie','fixture=1'),o)
        self.assertEqual(s.identity().status,403)
        with self.assertRaises(PermissionError):s.transaction(10,identity_verified=True,permit=lambda:True)
        self.assertEqual(len(o.calls),1)
class HQOfflineTests(unittest.TestCase):
    def test_authorized_observation_only(self):
        row={'vinted_item_id':'5','title':'Example','price_pln':'12.50','captured_at':'2026-12-01T10:00:00+00:00','visible':True}
        with self.assertRaises(PermissionError):from_hq_rows([row],seller_id=42,owner_verified=False)
        result=from_hq_rows([row],seller_id=42,owner_verified=True).get_item(5)
        self.assertFalse(result.is_live);self.assertEqual(result.records[0].observed_at.isoformat(),row['captured_at'])
        with self.assertRaises(ValueError):from_hq_rows([dict(row,visible=False)],seller_id=42,owner_verified=True)
if __name__=='__main__':unittest.main()
