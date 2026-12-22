import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("SUPABASE_URL", "https://db.example")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "secret")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vinted_account_wardrobe as acc

OWNER = 271911480


def page(items, total_pages=1, total=None, ok=True):
    return SimpleNamespace(ok=ok, data={"items": items, "pagination": {
        "total_pages": total_pages, "total_entries": total if total is not None else len(items), "time": 1}})


class AccountWardrobeTests(unittest.TestCase):
    def test_only_listings_a_buyer_can_see_are_kept(self):
        self.assertTrue(acc.buyer_visible({"id": 1}))
        self.assertTrue(acc.buyer_visible({"id": 1, "is_reserved": True}))
        for flag in acc.HIDDEN_FROM_BUYERS:
            self.assertFalse(acc.buyer_visible({"id": 1, flag: True}))

    def test_complete_multi_page_read(self):
        pages = {1: page([{"id": 1, "user_id": OWNER}], 2, 2), 2: page([{"id": 2, "user_id": OWNER}], 2, 2)}
        read = acc.read_pages(lambda p, a: pages[p], OWNER)
        self.assertEqual(sorted(read["items"]), [1, 2])

    def test_partial_or_failed_read_is_rejected(self):
        self.assertIsNone(acc.read_pages(lambda p, a: page([{"id": 1, "user_id": OWNER}], 1, 3), OWNER))
        self.assertIsNone(acc.read_pages(lambda p, a: page([], ok=False), OWNER))
        pages = {1: page([{"id": 1, "user_id": OWNER}], 2, 2), 2: page([], 3, 2)}
        self.assertIsNone(acc.read_pages(lambda p, a: pages[p], OWNER))

    def test_mixed_seller_response_is_refused(self):
        with self.assertRaises(RuntimeError):
            acc.read_pages(lambda p, a: page([{"id": 1, "user_id": 5}]), OWNER)

    def test_switches(self):
        base = {"SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        self.assertTrue(acc.enabled(base))
        self.assertFalse(acc.enabled({**base, "VINTED_TRANSPORT": "legacy"}))
        self.assertFalse(acc.enabled({**base, "HQ_VG2_ACCOUNT_READ": "false"}))
        self.assertFalse(acc.enabled({}))

    def test_session_problem_falls_back_to_public_read(self):
        with patch("vinted_upstream_gateway.build", side_effect=OSError("no session")):
            self.assertIsNone(acc.account_items_or_none(OWNER, {"SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k"}))

    def test_account_read_returns_visible_listings_with_statistics(self):
        items = [{"id": 1, "user_id": OWNER, "view_count": 41, "favourite_count": 3},
                 {"id": 2, "user_id": OWNER, "is_closed": True},
                 {"id": 3, "user_id": OWNER, "is_hidden": True}]
        gateway = SimpleNamespace(client=SimpleNamespace(get=lambda *a, **k: page(items)),
                                  guard=SimpleNamespace(attempts=1, statuses=[200]))
        with patch("vinted_upstream_gateway.build", return_value=gateway), \
             patch("vinted_account_wardrobe.persist_states") as persist:
            visible = acc.account_items_or_none(OWNER, {"SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k"})
        self.assertEqual([(i["id"], i["view_count"]) for i in visible], [(1, 41)])
        self.assertEqual(len(list(persist.call_args.args[1])), 3)  # every listing, visible or not

    def test_listing_states(self):
        self.assertEqual(acc.listing_state({"is_closed": True, "is_hidden": True}), "CLOSED")
        self.assertEqual(acc.listing_state({"is_hidden": True}), "HIDDEN")
        self.assertEqual(acc.listing_state({"is_draft": True}), "DRAFT")
        self.assertEqual(acc.listing_state({"is_processing": True}), "UNDER_REVIEW")
        self.assertEqual(acc.listing_state({"is_reserved": True}), "RESERVED")
        self.assertEqual(acc.listing_state({}), "ACTIVE")
        rows = acc.state_rows([{"id": 5, "title": "T", "price": {"amount": "99.0"}, "is_closed": True}])
        self.assertEqual(rows, [{"vinted_item_id": "5", "state": "CLOSED", "title": "T", "price_pln": 99.0,
                                 "flags": {"is_closed": True}}])

    def test_collector_prefers_account_read_and_falls_back(self):
        import vinted_snapshot_sync as sync
        with patch("vinted_account_wardrobe.account_items_or_none", return_value=[{"id": 9}]), \
             patch.object(sync, "fetch_items", side_effect=AssertionError("public read not needed")):
            self.assertEqual(list(sync.collector_items()), [{"id": 9}])
        with patch("vinted_account_wardrobe.account_items_or_none", return_value=None), \
             patch.object(sync, "fetch_items", return_value=[{"id": 7}]):
            self.assertEqual(list(sync.collector_items()), [{"id": 7}])


if __name__ == "__main__":
    unittest.main()
