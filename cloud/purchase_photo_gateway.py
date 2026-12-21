"""Purchase-photo buyer reads through the Gateway account session.

Same interface and the same endpoints as ``purchase_photo_capture.Vinted``
(orders, transaction, listing, photo), but every Vinted request goes through
the pinned figurophobia/vinted-mcp client with the shared Gateway session
(Supabase store; upstream refreshes on 401 and the rotation is saved at once).
Selected with VINTED_TRANSPORT=gateway; the legacy class stays for rollback.
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlparse

import requests
from curl_cffi import requests as cffi

from purchase_photo_capture import ORDER_API, first_product_photos, listing_title, preloaded_orders
from vinted_gateway_http import GatewayHTTP, GatewayResponse
from vinted_upstream_gateway import ConfigError, Gateway, SupabaseStore, build

API_HEADERS = {"Accept": "application/json, text/plain, */*", "Platform": "web", "x-next-app": "marketplace-web"}


class GatewayBuyer:
    def __init__(self, gateway: Gateway, expected_user: int):
        self.gateway = gateway
        self.http = GatewayHTTP(gateway, frozenset({"platform", "x-next-app"}))
        me = gateway.client.get("core", "/users/current")
        if not me.ok:
            raise requests.HTTPError(f"{me.status} buyer session check", response=GatewayResponse.from_upstream(me))
        user = me.data.get("user") if isinstance(me.data, dict) else None
        if not isinstance(user, dict) or user.get("id") != expected_user:
            raise RuntimeError("Vinted buyer session belongs to another account")

    @classmethod
    def from_env(cls, force_refresh: bool = False) -> "GatewayBuyer":
        env = os.environ
        seed = env.get("VINTED_GATEWAY_SESSION_SEED", "")
        if not seed:
            raise RuntimeError("Vinted Gateway session is not configured")
        try:
            gateway = build(seed, store=SupabaseStore.from_env(dict(env)),
                            budget=int(env.get("HQ_VG2_BUDGET") or "150"), pace_s=float(env.get("HQ_VG2_PACE_S") or "2.0"))
        except ConfigError as error:
            raise RuntimeError(f"Vinted Gateway session invalid: {error}") from None
        if force_refresh:
            gateway.client.refresh()
        return cls(gateway, int(env.get("VINTED_USER_ID", "271911480")))

    def cookie_header(self) -> str:
        return ""  # the Gateway persists its own session

    def orders(self):
        found = []
        for page in range(1, 6):
            response = self.http.get(ORDER_API, params={"page": page, "per_page": 20, "type": "purchased"}, headers=API_HEADERS)
            if response.status_code in (401, 403) and page == 1:
                fallback = self.http.get("https://www.vinted.pl/my_orders?order_type=purchased",
                                         headers={"Accept": "text/html,application/xhtml+xml"})
                fallback.raise_for_status()
                recent = preloaded_orders(fallback.text)
                if not recent:
                    raise RuntimeError("Vinted buyer session cannot access order history")
                return recent
            response.raise_for_status()
            batch = response.json().get("my_orders", [])
            found.extend(batch)
            if len(batch) < 20:
                break
        return found

    def transaction(self, conversation_id):
        """Transaction (id, item_ids) for an order's conversation.

        Vinted moved conversations to UUID ids served by the messaging API
        (upstream ``Vinted.conversation``); the old /api/v2/conversations/<id>
        path answers 404 for them. Read the conversation there, then the
        transaction by id when the conversation does not embed item ids.
        """
        response = self.http.get(f"https://api.vinted.pl/messaging/main/conversations/{conversation_id}",
                                 headers={"Accept": "application/json"})
        if response.status_code == 404:
            response = self.http.get(f"https://www.vinted.pl/api/v2/conversations/{conversation_id}",
                                     headers={"Accept": "application/json"})
        response.raise_for_status()
        payload = response.json()
        conversation = payload.get("conversation") or payload
        transaction = conversation.get("transaction") or {}
        transaction_id = (conversation.get("data") or {}).get("transaction_id") or transaction.get("id")
        if transaction.get("item_ids") or not transaction_id:
            return transaction
        detail = self.http.get(f"https://www.vinted.pl/api/v2/transactions/{int(transaction_id)}",
                               headers={"Accept": "application/json"})
        detail.raise_for_status()
        body = detail.json()
        result = body.get("transaction") or body
        if not result.get("item_ids"):
            print(f"Transaction payload keys (no values): {sorted(result)[:40]}")
        return result

    def listing(self, listing_id):
        response = self.http.get(f"https://www.vinted.pl/items/{listing_id}", headers={"Accept": "text/html,application/xhtml+xml"})
        if response.status_code == 404:
            return "", []
        response.raise_for_status()
        page = response.text
        return listing_title(page), first_product_photos(page)

    def photo(self, url):
        parsed = urlparse(url)
        if parsed.scheme != "https" or not re.fullmatch(r"images\d*\.vinted\.net", parsed.hostname or ""):
            raise ValueError("Untrusted photo host")
        # CDN image: same browser fingerprint, no account cookies, no redirects.
        response = cffi.get(url, impersonate="chrome", timeout=30, allow_redirects=False)
        if response.status_code >= 400:
            raise requests.HTTPError(f"{response.status_code} photo", response=GatewayResponse(response.status_code, None, dict(response.headers), url))
        if response.status_code != 200:
            raise ValueError("Unexpected photo response")
        content = response.content
        mime = (response.headers.get("Content-Type") or "").split(";")[0].lower()
        if mime not in {"image/webp", "image/jpeg", "image/png"} or not 0 < len(content) <= 5_242_880:
            raise ValueError("Invalid source image")
        if mime == "image/webp" and not (content[:4] == b"RIFF" and content[8:12] == b"WEBP"):
            raise ValueError("Invalid WebP image")
        if mime == "image/jpeg" and content[:2] != b"\xff\xd8":
            raise ValueError("Invalid JPEG image")
        if mime == "image/png" and content[:4] != b"\x89PNG":
            raise ValueError("Invalid PNG image")
        return content, mime
