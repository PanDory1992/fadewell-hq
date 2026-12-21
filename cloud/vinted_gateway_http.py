"""requests-compatible face of the Gateway, for the existing HQ collectors.

The collectors (wardrobe snapshot, storefront, purchase photos) keep their
publishing logic unchanged and only swap the object they call ``session.get``
on. Every request then goes through the pinned upstream transport and the
Gateway guard. Browser-identity headers from the old code (User-Agent etc.)
are dropped so upstream's curl_cffi fingerprint stays consistent; only
``Accept`` is passed through.
"""
from __future__ import annotations

import json
from typing import Any, Optional

import requests
from requests.structures import CaseInsensitiveDict

from vinted_upstream_gateway import Gateway, GatewayStop, up_http

PASS_HEADERS = {'accept'}


class GatewayResponse:
    def __init__(self, status: int, data: Any = None, headers: Optional[dict] = None, url: str = ''):
        self.status_code = status
        self._data = data
        self.headers = CaseInsensitiveDict(headers or {})
        self.url = url
        self.reason = ''

    @classmethod
    def from_upstream(cls, r: up_http.Response) -> 'GatewayResponse':
        return cls(r.status, r.data, r.headers, r.url)

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    @property
    def text(self) -> str:
        if isinstance(self._data, str):
            return self._data
        return '' if self._data is None else json.dumps(self._data)

    def json(self) -> Any:
        if isinstance(self._data, str):
            return json.loads(self._data)
        return self._data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f'{self.status_code} Error for url: {self.url}', response=self)


class GatewayHTTP:
    """Drop-in for ``requests.Session``/``cloudscraper`` in read-only collectors."""

    def __init__(self, gateway: Gateway, pass_headers: frozenset = frozenset()):
        self.gateway = gateway
        self.pass_headers = PASS_HEADERS | {h.lower() for h in pass_headers}

    def get(self, url: str, params: Optional[dict] = None, headers: Optional[dict] = None, timeout: Any = None,
            **_: Any) -> GatewayResponse:
        passed = {k: v for k, v in (headers or {}).items() if k.lower() in self.pass_headers} or None
        try:
            r = self.gateway.client.http.request('GET', url, params=params, headers=passed)
        except GatewayStop as exc:
            if exc.reason == 'denied_latched':
                return GatewayResponse(403, 'gateway: stopped after an earlier 403', {}, url)
            if exc.reason == 'budget_exhausted':
                return GatewayResponse(429, 'gateway: request budget exhausted', {'Retry-After': '900'}, url)
            raise ValueError(f'gateway refused request: {exc.reason}') from None
        except up_http.TransportError as exc:
            raise requests.ConnectionError(str(exc)) from None
        return GatewayResponse.from_upstream(r)
