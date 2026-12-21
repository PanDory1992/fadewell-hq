import unittest
from collections import Counter

from vinted_gateway_v2 import (
    CAPABILITIES, Health, Kind, ScopeState, classify_response, preview, request_live,
)


class GatewayFoundationTests(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(len(CAPABILITIES), 60)
        self.assertEqual(Counter(CAPABILITIES.values()), {
            Kind.READ: 29, Kind.WRITE: 23, Kind.AUTOMATION: 4, Kind.CHECKOUT: 4,
        })

    def test_every_capability_preview_has_no_effect(self):
        for name, kind in CAPABILITIES.items():
            with self.subTest(name=name):
                result = preview(name, owner_verified=True)
                self.assertEqual(result.kind, kind)
                self.assertEqual(result.mode, "SANDBOX")
                self.assertFalse(result.executed)
                self.assertFalse(result.external_side_effects)

    def test_every_capability_live_is_disabled(self):
        for name in CAPABILITIES:
            with self.subTest(name=name), self.assertRaises(PermissionError):
                request_live(name)

    def test_owner_required(self):
        for value in (False, None, 1, "true"):
            with self.subTest(value=value), self.assertRaises(PermissionError):
                preview("my_items", owner_verified=value)

    def test_unknown_capability(self):
        with self.assertRaises(KeyError):
            preview("arbitrary_url", owner_verified=True)
        with self.assertRaises(KeyError):
            request_live("arbitrary_url")

    def test_catalog_immutable(self):
        with self.assertRaises(TypeError):
            CAPABILITIES["other"] = Kind.READ

    def test_classification(self):
        cases = [(401, Health.AUTH_REQUIRED, True, False),
                 (403, Health.ACCESS_DENIED, True, False),
                 (429, Health.RATE_LIMITED, True, False),
                 (503, Health.TEMPORARY_ERROR, False, True),
                 (None, Health.TEMPORARY_ERROR, False, True),
                 (200, Health.INVALID_RESPONSE, False, False),
                 (302, Health.INVALID_RESPONSE, False, False),
                 (404, Health.INVALID_RESPONSE, False, False)]
        for status, health, block, retry in cases:
            with self.subTest(status=status):
                decision = classify_response(status)
                self.assertEqual((decision.health, decision.blocks_scope, decision.retry_read),
                                 (health, block, retry))
                self.assertFalse(decision.retry_write)

    def test_no_false_green(self):
        self.assertEqual(classify_response(200).health, Health.INVALID_RESPONSE)
        self.assertEqual(classify_response(200, valid_complete_read=True).health, Health.HEALTHY)
        self.assertEqual(classify_response(403, valid_complete_read=True).health, Health.ACCESS_DENIED)

    def test_access_denial_latches(self):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                blocked = ScopeState().observe(classify_response(code))
                self.assertTrue(blocked.blocked)
                self.assertEqual(blocked.observe(classify_response(200, valid_complete_read=True)), blocked)
                self.assertEqual(blocked.observe(classify_response(503)), blocked)

    def test_temporary_error_does_not_latch(self):
        state = ScopeState().observe(classify_response(503))
        self.assertFalse(state.blocked)
        self.assertEqual(state.observe(classify_response(200, valid_complete_read=True)).health, Health.HEALTHY)


if __name__ == "__main__":
    unittest.main()
