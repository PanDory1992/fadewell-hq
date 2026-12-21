"""One identity read through the pinned upstream client: GET /api/v2/users/current.

Exit codes: 0 identity verified, 1 read failed (redacted reason), 2 not
configured (no network request made). Prints a redacted JSON report only:
no cookies, tokens, login name or profile fields.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from vinted_upstream_gateway import UPSTREAM_SHA, ConfigError, GatewayStop, SupabaseStore, build, up_http


def classify(gateway, response) -> str:
    if response.status == 401:
        if gateway.client.http.on_unauthorized is None:
            return 'session_expired_shared_browser_source'
        if gateway.client.last_refresh_rejected:
            return 'session_revoked_relogin_required'
        return 'session_rejected'
    if response.blocked or response.status == 403:
        return 'access_denied'
    if response.status == 429:
        return 'rate_limited'
    return 'unexpected_status'


def run(env: dict) -> tuple[int, dict]:
    report: dict = {'upstream': UPSTREAM_SHA, 'capability': 'whoami'}
    if env.get('HQ_VG2_UPSTREAM_ENABLED') != 'true':
        return 2, {**report, 'outcome': 'disabled'}
    try:
        expected = int(env.get('VINTED_USER_ID', ''))
    except ValueError:
        return 2, {**report, 'outcome': 'config_error', 'reason': 'user_id_missing'}
    sealed = Path(env['HQ_VG2_SESSION_FILE']) if env.get('HQ_VG2_SESSION_FILE') else None
    try:
        gateway = build(env.get('VINTED_GATEWAY_SESSION_SEED', ''), sealed, store=SupabaseStore.from_env(env), budget=4,
                        allow_shared_refresh=env.get('HQ_VG2_SEED_DEDICATED') == 'true')
    except ConfigError as exc:
        return 2, {**report, 'outcome': 'config_error', 'reason': str(exc)}
    report.update(seed_source=gateway.state.source, state_origin=gateway.state.origin)
    outcome = 'unexpected_status'
    status = None
    if env.get('HQ_VG2_FORCE_REFRESH') == 'true':
        try:
            report['forced_refresh_ok'] = gateway.client.refresh()
        except GatewayStop as exc:
            report['forced_refresh_ok'] = False
            report['forced_refresh_stop'] = exc.reason
        if not report['forced_refresh_ok']:
            report['forced_refresh_rejected'] = gateway.client.last_refresh_rejected
    try:
        response = gateway.client.get('core', '/users/current')
    except GatewayStop as exc:
        outcome = 'stopped_' + exc.reason
    except up_http.TransportError:
        outcome = 'network_error'
    else:
        status = response.status
        if response.ok:
            user = response.data.get('user') if isinstance(response.data, dict) else None
            user_id = user.get('id') if isinstance(user, dict) else None
            outcome = 'verified' if type(user_id) is int and user_id == expected else 'identity_mismatch'
        else:
            outcome = classify(gateway, response)
    report.update(outcome=outcome, final_status=status, attempts=gateway.guard.attempts,
                  refreshes=gateway.guard.refreshes, statuses=gateway.guard.statuses,
                  denied_latched=gateway.guard.denied, session_store='supabase' if env.get('SUPABASE_URL') else 'file',
                  persist_error=gateway.persist_error, **gateway.cookie_claims())
    if gateway.persist_error:
        return 1, {**report, 'outcome': 'session_not_persisted'}
    return (0 if outcome == 'verified' else 1), report


def main() -> int:
    code, report = run(dict(os.environ))
    line = json.dumps(report, sort_keys=True)
    print(line)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('### Gateway v2 upstream identity\n\n```json\n' + line + '\n```\n')
    return code


if __name__ == '__main__':
    sys.exit(main())
