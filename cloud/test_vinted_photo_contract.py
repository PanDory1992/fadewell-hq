import unittest
from vinted_photo_contract import ListingPhotos, Receipt, stage_photo_plan


def photo(n):
    return f'https://images1.vinted.net/fixture/{n}.jpg'


class PhotoContractTests(unittest.TestCase):
    def test_limit_and_deduplication(self):
        r=Receipt('123',('DEN-1',),('title',))
        plan=stage_photo_plan(r,'123',('5',),(ListingPhotos('5','title',(photo(1),photo(1),photo(2),photo(3),photo(4))),))
        self.assertEqual(plan[0].urls,(photo(1),photo(2),photo(3)))
    def test_reversed_bundle_no_positional_link(self):
        r=Receipt('123',('DEN-1','DEN-2'),('Levi 501','Lee 200'))
        plan=stage_photo_plan(r,'123',('5','6'),(ListingPhotos('5','Lee 200',(photo(1),)),ListingPhotos('6','Levi 501',(photo(2),))))
        self.assertEqual([(x.listing_id,x.den_id) for x in plan],[('5','DEN-2'),('6','DEN-1')])
    def test_duplicate_titles_require_review(self):
        r=Receipt('123',('DEN-1','DEN-2'),('same','same'))
        with self.assertRaises(ValueError):
            stage_photo_plan(r,'123',('5','6'),(ListingPhotos('5','same',(photo(1),)),ListingPhotos('6','same',(photo(2),))))
    def test_wrong_transaction(self):
        with self.assertRaises(ValueError):
            stage_photo_plan(Receipt('123',('DEN-1',),('title',)),'456',('5',),(ListingPhotos('5','title',(photo(1),)),))
    def test_foreign_urls_and_no_photos_fail(self):
        r=Receipt('123',('DEN-1',),('title',))
        for urls in ((),('https://images1.vinted.net.evil.example/a.jpg',),('http://images1.vinted.net/a.jpg',),('https://evil@images1.vinted.net/a.jpg',),('https://images1.vinted.net:8080/a.jpg',)):
            with self.subTest(urls=urls),self.assertRaises(ValueError):
                stage_photo_plan(r,'123',('5',),(ListingPhotos('5','title',urls),))


if __name__ == '__main__':
    unittest.main()
