"""Safety tests for Vinted snapshot pagination."""
import os
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "test-key")
sys.modules.setdefault("cloudscraper", SimpleNamespace(create_scraper=lambda: None))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vinted_snapshot_sync as sync


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class Session:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.calls = []

    def get(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        try:
            return Response(next(self.pages))
        except StopIteration as error:
            raise AssertionError("Unexpected extra Vinted request") from error


class RequestsResponse(Response):
    pass


def item(item_id):
    return {"id": item_id, "user": {"id": sync.USER_ID}}


class SnapshotPaginationTests(unittest.TestCase):
    def test_retry_uses_40_minute_freshness_gate(self):
        response = RequestsResponse({"accepted": False, "reason": "fresh"})
        with patch.object(sync, "COLLECTOR_MODE", "retry"), patch.object(sync, "COLLECTOR_SOURCE", "GITHUB_GATEWAY_RETRY"), patch.object(sync.requests, "post", return_value=response) as post:
            result = sync.begin_collector_run()
        self.assertFalse(result["accepted"])
        self.assertEqual(post.call_args.kwargs["json"]["p_stale_after_minutes"], 40)
        self.assertFalse(post.call_args.kwargs["json"]["p_force"])

    def test_scheduled_run_neither_forces_nor_gates(self):
        response = RequestsResponse({"accepted": True, "run_id": "test"})
        with patch.object(sync, "COLLECTOR_MODE", "scheduled"), patch.object(sync.requests, "post", return_value=response) as post:
            sync.begin_collector_run()
        self.assertEqual(post.call_args.kwargs["json"]["p_stale_after_minutes"], 0)
        self.assertFalse(post.call_args.kwargs["json"]["p_force"])

    def test_manual_run_forces_freshness_but_still_uses_database_lease(self):
        response = RequestsResponse({"accepted": True, "run_id": "test"})
        with patch.object(sync, "COLLECTOR_MODE", "manual"), patch.object(sync.requests, "post", return_value=response) as post:
            sync.begin_collector_run()
        self.assertEqual(post.call_args.kwargs["json"]["p_stale_after_minutes"], 0)
        self.assertTrue(post.call_args.kwargs["json"]["p_force"])

    def test_condition_label_preserves_catalog_label(self):
        self.assertEqual(sync.condition_label({"status": "Very good"}), "Very good")
        self.assertEqual(sync.condition_label({"status": {"title": "New with tags"}}), "New with tags")
        self.assertIsNone(sync.condition_label({}))

    def test_fetches_every_advertised_page(self):
        session = Session([
            {},
            {"items": [item(1)], "pagination": {"total_pages": 2, "total_entries": 2, "time": "anchor"}},
            {"items": [item(2)], "pagination": {"total_pages": 2, "total_entries": 2, "time": "anchor"}},
        ])
        self.assertEqual([row["id"] for row in sync.fetch_items(session)], [1, 2])
        catalog_url, catalog_kwargs = session.calls[1]
        self.assertEqual(catalog_url[0], f"https://www.vinted.pl/api/v2/wardrobe/{sync.USER_ID}/items")
        self.assertNotIn("user_ids[]", catalog_kwargs["params"])

    def test_accepts_incomplete_advertised_total(self):
        session = Session([
            {},
            {"items": [item(1)], "pagination": {"total_pages": 1, "total_entries": 3}},
        ])
        self.assertEqual([row["id"] for row in sync.fetch_items(session, max_passes=1)], [1])

    def test_accepts_one_item_catalog_gap(self):
        session = Session([
            {},
            {"items": [item(1)], "pagination": {"total_pages": 1, "total_entries": 2}},
        ])
        self.assertEqual([row["id"] for row in sync.fetch_items(session, max_passes=1)], [1])

    def test_recovers_duplicates_across_catalog_passes(self):
        session = Session([
            {},
            {"items": [item(1), item(2)], "pagination": {"total_pages": 2, "total_entries": 3, "time": "a"}},
            {"items": [item(2)], "pagination": {"total_pages": 2, "total_entries": 3, "time": "a"}},
            {"items": [item(1), item(2)], "pagination": {"total_pages": 2, "total_entries": 3, "time": "b"}},
            {"items": [item(3)], "pagination": {"total_pages": 2, "total_entries": 3, "time": "b"}},
        ])
        with patch.object(sync.time, "sleep"):
            self.assertEqual({row["id"] for row in sync.fetch_items(session, max_passes=2)}, {1, 2, 3})

    def test_relist_payload_uses_the_jsonb_rpc_argument(self):
        match = {"item": {"item_id": "DEN-064", "vinted_item_id": "8717257628"}, "score": 107, "reasons": ["exact relist evidence"]}
        listing = {"id": "9405604352", "title": "Lee 101 Rider W30 L32", "price": {"amount": "239.00"}}
        response = SimpleNamespace(raise_for_status=lambda: None)
        with patch.object(sync.requests, "post", return_value=response) as post:
            sync.auto_link(match, listing)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["p"]["item_id"], "DEN-064")
        self.assertEqual(payload["p"]["new_vinted_item_id"], "9405604352")

    def test_relist_uses_atomic_lineage_rpc(self):
        match = {"item": {"item_id": "DEN-064", "vinted_item_id": "8717257628"}, "score": 107, "reasons": ["exact relist evidence"]}
        listing = {"id": "9405604352", "title": "Lee 101 Rider W30 L32", "price": {"amount": "239.00"}}
        response = SimpleNamespace(raise_for_status=lambda: None)
        with patch.object(sync, "ACTIVE_VINTED_IDS", ["9405604352"]), patch.object(sync.requests, "post", return_value=response) as post:
            sync.auto_link(match, listing)
        self.assertIn("apply_hq_system_relist", post.call_args.args[0])
        self.assertEqual(post.call_args.kwargs["json"]["p"]["old_vinted_item_id"], "8717257628")

    def test_unresolved_listing_is_rechecked_after_its_first_snapshot(self):
        listings = [{"id": "9494323317"}, {"id": "9405604352"}]
        self.assertEqual(sync.unresolved_live_listings(listings, {"9405604352"}), [{"id": "9494323317"}])

    def test_hq_listing_drafts_are_never_title_matched(self):
        rows = [{"draft_vinted_item_id": 7000000003, "item_id": "DEN-400"}]
        with patch.object(sync.requests, "get", return_value=Response(rows)) as get:
            self.assertEqual(sync.listing_draft_claims(), {"7000000003": "DEN-400"})
        self.assertIn("hq_listing_drafts", get.call_args.args[0])
        with patch.object(sync.requests, "get", side_effect=sync.requests.ConnectionError("down")):
            self.assertIsNone(sync.listing_draft_claims())

    def test_live_metadata_refresh_uses_service_rpc(self):
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: 1)
        with patch.object(sync.requests, "post", return_value=response) as post:
            sync.sync_live_listing_metadata([{"vinted_item_id": "8761980027", "title": "Wrangler", "price_pln": 129, "photo_url": "https://photo"}])
        self.assertIn("sync_hq_live_listing_metadata", post.call_args.args[0])

    def test_known_den_listing_ids_combines_current_and_lineage(self):
        responses = [RequestsResponse([{"vinted_item_id": "1"}]), RequestsResponse([{"vinted_item_id": "2"}])]
        with patch.object(sync.requests, "get", side_effect=responses):
            self.assertEqual(sync.known_den_listing_ids(), {"1", "2"})

    def test_relist_candidates_exclude_owner_hidden_items(self):
        response = RequestsResponse([])
        with patch.object(sync.requests, "get", return_value=response) as get:
            sync.eligible_relist_items({"9719056890"})
        self.assertEqual(get.call_args.kwargs["params"]["storefront_hidden"], "eq.false")
        self.assertIn("manual_title", get.call_args.kwargs["params"]["select"])

    def test_auto_link_records_the_title_before_vinted(self):
        match = {"item": {"item_id": "DEN-237", "name": "Levis 505 32/32 TR Nice Whiskering Cotton"}, "score": 106, "reasons": ["zgodny model 505"]}
        listing = {"id": "9720315530", "title": "Levi’s 505 Regular Straight Zip Fly Jeans W32 L32", "price": {"amount": "179.00"}}
        response = SimpleNamespace(raise_for_status=lambda: None)
        with patch.object(sync.requests, "post", return_value=response) as post:
            sync.auto_link(match, listing)
        note = post.call_args.kwargs["json"]["p"]["note"]
        self.assertIn("tytuł w Ledger przed Vinted", note)
        self.assertIn("Levis 505 32/32 TR Nice Whiskering Cotton", note)


if __name__ == "__main__":
    unittest.main()
