"""Offline Gateway v2 foundation. No network, secrets, or production wiring.

Contract inventory derived from figurophobia/vinted-mcp at 8dd9623.
The upstream implementation is not imported or executed by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping

UPSTREAM_REVISION = "8dd96238c67c134cfd0fe96305264089b00b62ed"


class Kind(str, Enum):
    READ = "read"
    WRITE = "write"
    AUTOMATION = "automation"
    CHECKOUT = "checkout"


_NAMES = {
    Kind.READ: """session_status whoami search search_filters suggest list_categories
        suggest_category find_brand find_city listing_options get_item similar_items get_seller
        seller_items my_items list_favorites list_inbox get_conversation get_offer_status
        list_item_likers item_stats unread_count list_notifications list_purchases list_sales
        get_transaction wallet list_saved_searches get_offer_constraints""",
    Kind.WRITE: """set_favorite toggle_follow send_message send_offer respond_offer counter_offer
        offer_to_liker mark_conversation_read delete_message delete_conversation publish_item
        publish_draft update_draft edit_item pause_item reserve_item delete_item delete_draft
        save_search update_profile block_user set_holiday_mode set_bundle_discounts""",
    Kind.AUTOMATION: "message_all_likers listing_from_photos negotiate_offer relist_item",
    Kind.CHECKOUT: "pickup_points checkout_prepare checkout_pay checkout_status",
}
CAPABILITIES: Mapping[str, Kind] = MappingProxyType({
    name: kind for kind, names in _NAMES.items() for name in names.split()
})


class Health(str, Enum):
    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    AUTH_REQUIRED = "auth_required"
    ACCESS_DENIED = "access_denied"
    RATE_LIMITED = "rate_limited"
    TEMPORARY_ERROR = "temporary_error"
    INVALID_RESPONSE = "invalid_response"


@dataclass(frozen=True)
class Decision:
    health: Health
    blocks_scope: bool
    retry_read: bool
    retry_write: bool = False


def classify_response(status: int | None, *, valid_complete_read: bool = False) -> Decision:
    """Pure classification, not a retry engine; never trust HTTP 200 alone."""
    if status == 403:
        return Decision(Health.ACCESS_DENIED, True, False)
    if status == 401:
        return Decision(Health.AUTH_REQUIRED, True, False)
    if status == 429:
        return Decision(Health.RATE_LIMITED, True, False)
    if status is None or 500 <= status <= 599:
        return Decision(Health.TEMPORARY_ERROR, False, True)
    if 200 <= status <= 299 and valid_complete_read:
        return Decision(Health.HEALTHY, False, False)
    return Decision(Health.INVALID_RESPONSE, False, False)


@dataclass(frozen=True)
class ScopeState:
    """Immutable state for future durable, atomic per-scope storage.

    No automatic reset of a denied scope, not even on a stray success.
    Rate limiting also needs an explicit scheduler release after Retry-After.
    This local reducer is NOT a distributed lease or persistent breaker.
    """
    health: Health = Health.UNKNOWN
    blocked: bool = False

    def observe(self, decision: Decision) -> ScopeState:
        if self.blocked:
            return self
        return ScopeState(decision.health, decision.blocks_scope)


@dataclass(frozen=True)
class Preview:
    capability: str
    kind: Kind
    mode: str = "SANDBOX"
    executed: bool = False
    external_side_effects: bool = False
    result: str = "contract_preview_only"


def preview(capability: str, *, owner_verified: bool) -> Preview:
    """Catalog-only simulation, never claims real data or completed operation.

    owner_verified must originate from a trusted server auth boundary, never
    from caller payload. This function is not exposed as an endpoint.
    """
    if owner_verified is not True:
        raise PermissionError("owner authorization required")
    return Preview(capability, CAPABILITIES[capability])


def request_live(capability: str) -> None:
    """Fail closed until the authorized live adapter and policy are implemented."""
    if capability not in CAPABILITIES:
        raise KeyError(capability)
    raise PermissionError("live gateway not implemented or authorized")
