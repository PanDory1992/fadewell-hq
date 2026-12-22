import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("SUPABASE_URL", "https://db.example")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "secret")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vinted_order_reconcile as rec


def resp(data, ok=True, status=200):
    return SimpleNamespace(ok=ok, data=data, status=status)


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def request(self, method, url, params=None, headers=None):
        self.calls.append(params)
        return self.pages[(params["type"], params["page"])]


class OrderReconcileTests(unittest.TestCase):
    def test_observation_keeps_only_facts(self):
        obs = rec.observation({"transaction_id": 5, "date": "2026-12-14T06:15:30Z", "title": "Levi's 501",
                               "price": {"amount": "82.46", "currency_code": "PLN"},
                               "transaction_user_status": "completed", "conversation_id": "x"}, "sold")
        self.assertEqual(obs, {"transaction_id": "5", "kind": "sold", "order_date": "2026-12-14T06:15:30Z",
                               "user_status": "completed", "title": "Levi's 501", "amount": 82.46, "currency": "PLN"})

    def test_orders_stop_at_lookback(self):
        full = [{"transaction_id": i, "date": "2026-12-01T00:00:00Z"} for i in range(19)] + \
               [{"transaction_id": 99, "date": "2026-01-01T00:00:00Z"}]
        http = FakeHttp({("sold", 1): resp({"my_orders": full})})
        rows = rec.read_orders(SimpleNamespace(client=SimpleNamespace(http=http)), "sold",
                               datetime(2026, 10, 1, tzinfo=timezone.utc))
        self.assertEqual(len(rows), 19)
        self.assertEqual(len(http.calls), 1)

    def test_failed_order_page_is_an_error(self):
        http = FakeHttp({("sold", 1): resp({}, ok=False, status=403)})
        with self.assertRaises(RuntimeError):
            rec.read_orders(SimpleNamespace(client=SimpleNamespace(http=http)), "sold",
                            datetime(2026, 10, 1, tzinfo=timezone.utc))

    def test_sale_resolves_to_every_listing_in_a_bundle(self):
        single = resp({"transaction": {"item_id": 8578229244, "order": {"item_ids": []}}})
        bundle = resp({"transaction": {"item_id": 1, "order": {"item_ids": [1, 2]}}})
        for payload, expected in ((single, ["8578229244"]), (bundle, ["1", "2"]), (resp({}, ok=False), None)):
            gateway = SimpleNamespace(client=SimpleNamespace(get=lambda *a, p=payload: p))
            self.assertEqual(rec.resolve_items(gateway, "25260425347"), expected)

    def test_transaction_fact_sheet_keeps_no_personal_data(self):
        tx = {"item_id": 7806266865, "buyer": {"login": "x"}, "seller": {"login": "y"},
              "offer": {"price": {"amount": "12.23"}}, "service_fee": {"amount": "3.51"},
              "total_amount_without_tax": {"amount": "15.74"}, "user_side": "buyer",
              "order": {"item_ids": [7806266865], "item_count": 1, "items": [
                  {"id": 7806266865, "title": "Levi's 501", "price": {"amount": "12.25"}, "catalog_id": 4878, "photos": [{}]}]}}
        d = rec.detail_lite(tx)
        self.assertEqual(d["item_ids"], ["7806266865"])
        self.assertEqual(d["items"], [{"id": "7806266865", "title": "Levi's 501", "price": {"amount": 12.25}, "catalog_id": 4878}])
        self.assertEqual((d["offer_price"], d["service_fee"], d["total_without_tax"]), (12.23, 3.51, 15.74))
        self.assertNotIn("'x'", str(d))
        self.assertNotIn("photos", str(d))

    def test_catalog_classification_uses_storefront_rules(self):
        flat = rec.flatten_catalog([{"id": 1, "title": "Mężczyźni", "catalogs": [
            {"id": 2, "title": "Jeansy", "catalogs": [{"id": 3, "title": "Proste"}]},
            {"id": 4, "title": "Spodnie", "catalogs": [{"id": 5, "title": "Szorty"}]}]},
            {"id": 6, "title": "Kobiety", "catalogs": [{"id": 7, "title": "Spodnie i legginsy", "catalogs": [{"id": 8, "title": "Legginsy"}]}]}])
        kinds = {row["catalog_id"]: rec.classify(row["path"]) for row in flat}
        self.assertEqual(kinds[3], "JEANS")
        self.assertEqual(kinds[4], "TROUSERS")
        self.assertIsNone(kinds[5])
        self.assertIsNone(kinds[8])
        self.assertIsNone(kinds[1])

    def test_only_new_or_unresolved_transactions_are_read(self):
        new_sale = {"kind": "sold", "order_date": "2026-12-23T10:00:00Z", "user_status": "waiting"}
        old_sale = {"kind": "sold", "order_date": "2026-11-01T10:00:00Z", "user_status": "completed"}
        new_buy = {"kind": "purchased", "order_date": "2026-12-23T10:00:00Z", "user_status": "waiting"}
        failed_buy = {"kind": "purchased", "order_date": "2026-12-23T10:00:00Z", "user_status": "failed"}
        self.assertTrue(rec.needs_detail(new_sale, {}))
        self.assertTrue(rec.needs_detail(old_sale, {}))
        self.assertFalse(rec.needs_detail(old_sale, {"item_ids": ["1"]}))
        self.assertTrue(rec.needs_detail(new_buy, {}))
        self.assertFalse(rec.needs_detail(failed_buy, {}))
        self.assertFalse(rec.needs_detail(new_buy, {"detail_fetched_at": "x"}))
        self.assertFalse(rec.needs_detail(new_buy, {"resolve_attempts": 3}))

    def test_wallet_balance_only(self):
        gateway = SimpleNamespace(client=SimpleNamespace(get=lambda api, path: resp(
            {"main": {"amount": "138.21", "currency_code": "PLN"}, "escrow": {"amount": "638.84", "currency_code": "PLN"}})))
        self.assertEqual(rec.read_wallet(gateway), {"available": 138.21, "escrow": 638.84, "currency": "PLN"})
        gateway = SimpleNamespace(client=SimpleNamespace(get=lambda api, path: resp({}, ok=False)))
        self.assertIsNone(rec.read_wallet(gateway))

    def test_owner_scope_exclusions_are_read(self):
        excluded = rec.excluded_listing_ids()
        self.assertNotIn("8578229244", excluded)  # Wrangler became DEN-368 (owner decision 22.12)
        self.assertIn("7849353377", excluded)


if __name__ == "__main__":
    unittest.main()
