import unittest
from datetime import datetime,timezone
from decimal import Decimal
from vinted_offline_catalog import Observation,OfflineCatalog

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
