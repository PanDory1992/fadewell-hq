"""Read sources backed by the upstream client, for the existing Gateway workers.

``UpstreamWardrobeSource`` satisfies ``vinted_read_adapter.WardrobeSource``:
it returns the raw ``/wardrobe/<id>/items`` envelope (items + pagination) that
``collect`` validates. Paging is anchored with Vinted's ``time`` value, as the
legacy collector does, so pages belong to one consistent listing order.
"""
from __future__ import annotations

import time
from typing import Optional

from vinted_read_adapter import ReadFailed, Reply
from vinted_upstream_gateway import Gateway, GatewayStop, up_http

PER_PAGE = 96


def _retry_after(headers: dict) -> Optional[int]:
    value = up_http._retry_after(headers or {})
    return int(value) if value is not None else None


class UpstreamWardrobeSource:
    def __init__(self, gateway: Gateway, *, per_page: int = PER_PAGE):
        self.gateway = gateway
        self.per_page = per_page
        self.anchor: object = int(time.time())

    def page(self, seller_id: int, number: int) -> Reply:
        params = {'page': number, 'per_page': self.per_page, 'order': 'newest_first', 'time': self.anchor}
        try:
            response = self.gateway.client.get('core', f'/wardrobe/{int(seller_id)}/items', params)
        except GatewayStop:
            raise ReadFailed(403 if self.gateway.guard.denied else None) from None
        except up_http.TransportError:
            raise ReadFailed(None) from None
        body = response.data
        if response.status == 200 and isinstance(body, dict) and isinstance(body.get('pagination'), dict):
            self.anchor = body['pagination'].get('time') or self.anchor
        return Reply(response.status, body, _retry_after(response.headers))


class UpstreamPurchaseSource:
    """Private transaction read for the purchase-photo plan (``single_photo_plan``)."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway

    def transaction(self, transaction_id: int) -> Reply:
        try:
            response = self.gateway.client.transaction(int(transaction_id))
        except GatewayStop:
            raise ReadFailed(403 if self.gateway.guard.denied else None) from None
        except up_http.TransportError:
            raise ReadFailed(None) from None
        return Reply(response.status, response.data, _retry_after(response.headers))
