from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import unittest

from vinted_snapshot_contract import Listing, Page, stage_snapshot


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.item = Listing(1, 42, Decimal("99.99"), "PLN", "active")
        self.page = Page("capture-1", 1, 1, 1, (self.item,))
        self.now = datetime.now(timezone.utc)

    def stage(self, *pages):
        return stage_snapshot(pages, seller_id=42, captured_at=self.now)

    def test_complete(self):
        self.assertEqual(self.stage(self.page).listings, (self.item,))

    def test_complete_explicit_zero(self):
        self.assertEqual(self.stage(replace(self.page, total_items=0, items=())).listings, ())

    def test_partial_refused(self):
        for pages in ((), (replace(self.page, total_pages=2),),
                      (replace(self.page, total_items=2),), (replace(self.page, items=()),)):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.stage(*pages)

    def test_duplicate_refused(self):
        with self.assertRaises(ValueError):
            self.stage(replace(self.page, total_items=2, items=(self.item, self.item)))

    def test_mixed_capture_refused(self):
        first = replace(self.page, total_pages=2, total_items=2)
        second = replace(first, capture_id="other", number=2, items=(replace(self.item, id=2),))
        with self.assertRaises(ValueError):
            self.stage(first, second)

    def test_foreign_or_invalid_data_refused(self):
        for item in (replace(self.item, seller_id=43), replace(self.item, currency="EUR"),
                     replace(self.item, price=Decimal("NaN")), replace(self.item, price=Decimal("-1")),
                     replace(self.item, status="invalid")):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.stage(replace(self.page, items=(item,)))

    def test_status_is_preserved(self):
        for status in ("hidden", "reserved", "draft", "under_review", "unknown", "sold"):
            item = replace(self.item, status=status)
            self.assertEqual(self.stage(replace(self.page, items=(item,))).listings[0].status, status)


if __name__ == "__main__":
    unittest.main()
