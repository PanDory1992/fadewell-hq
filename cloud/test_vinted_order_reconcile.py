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

    def test_owner_scope_exclusions_are_read(self):
        excluded = rec.excluded_listing_ids()
        self.assertIn("8578229244", excluded)
        self.assertIn("7849353377", excluded)


if __name__ == "__main__":
    unittest.main()
