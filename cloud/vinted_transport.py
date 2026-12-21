"""One switch for how the HQ collectors reach Vinted.

VINTED_TRANSPORT=gateway  -> pinned figurophobia/vinted-mcp client (curl_cffi)
                             behind the Gateway guard, anonymous (public data).
VINTED_TRANSPORT=legacy   -> the previous cloudscraper session (rollback).
Production workflows set it from the repository variable VINTED_TRANSPORT,
defaulting to gateway; setting that variable to "legacy" is the rollback.
"""
import os

import cloudscraper


def transport_name() -> str:
    return (os.environ.get('VINTED_TRANSPORT') or 'legacy').strip().lower()


def vinted_session(budget: int = 40):
    if transport_name() == 'gateway':
        from vinted_gateway_http import GatewayHTTP
        from vinted_upstream_gateway import build_anonymous
        pace = float(os.environ.get('HQ_VG2_PACE_S') or '2.0')
        print(f'Vinted transport: gateway (figurophobia/vinted-mcp, anonymous, budget {budget}, pace {pace}s)')
        return GatewayHTTP(build_anonymous(budget=budget, pace_s=pace))
    print('Vinted transport: legacy cloudscraper')
    return cloudscraper.create_scraper()
