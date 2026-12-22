"""How the HQ collectors reach Vinted: one path only.

Every collector uses the pinned figurophobia/vinted-mcp client (curl_cffi)
behind the Gateway guard. Public reads (Storefront, the snapshot's public
part) go through an anonymous Gateway; account reads use the shared account
session. The old cloudscraper path and its VINTED_TRANSPORT=legacy rollback
were removed on 22.12.2026.
"""
import os


def transport_name() -> str:
    return 'gateway'


def vinted_session(budget: int = 40):
    from vinted_gateway_http import GatewayHTTP
    from vinted_upstream_gateway import build_anonymous
    pace = float(os.environ.get('HQ_VG2_PACE_S') or '2.0')
    print(f'Vinted transport: gateway (figurophobia/vinted-mcp, anonymous, budget {budget}, pace {pace}s)')
    return GatewayHTTP(build_anonymous(budget=budget, pace_s=pace))
