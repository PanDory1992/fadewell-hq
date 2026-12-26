"""Gateway v2 transport: the pinned figurophobia/vinted-mcp client, used as is.

Upstream (MIT, (c) figurophobia) is the only code that talks to Vinted:
curl_cffi transport, headers, CSRF, pacing, 401 -> refresh -> replay. This
module adds only what a server-side, multi-run worker needs around it:

* Login stays upstream's: ``vinted login --wizard --domain pl`` on the owner's
  computer writes ``session.json``. Its content is the seed secret
  ``VINTED_GATEWAY_SESSION_SEED`` (upstream session JSON, or any cookie text
  that upstream ``parse_cookie_text`` accepts).
* Vinted rotates the refresh token on every refresh and revokes the session
  when a rotated token is replayed. So after the first run the newest tokens
  live in a sealed state file (AES-GCM, key derived from the seed) that is
  written immediately from upstream's ``persist_fn``. One writer only: every
  workflow using this session shares one concurrency group.
* Re-seeding (a new upstream login) changes the key, so an old sealed state can
  no longer be opened and the fresh seed wins automatically.
* Only browser-shared sources are refused a refresh, exactly as upstream
  ``cmd_login`` does: refreshing a session the everyday browser also refreshes
  revokes it for both. Wizard sessions are independent and may refresh. A
  cookie export from a separate login that is never reused (private window,
  closed) is equally independent; the owner declares it with
  ``HQ_VG2_SEED_DEDICATED=true``.
* Read-only guard at the network boundary: GET, plus the upstream token
  refresh POST, to vinted.pl hosts only. The one exception is the owner's
  one-click relist, which opens exactly one write endpoint per step. A per-run attempt budget and a latch
  that stops all further traffic after an anti-bot 403 (no retry loop).

Nothing here prints cookies, tokens, or profile data.
"""
from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

UPSTREAM_REPO = 'figurophobia/vinted-mcp'
UPSTREAM_SHA = '8dd96238c67c134cfd0fe96305264089b00b62ed'
DOMAIN = 'pl'
ALLOWED_HOSTS = frozenset({'www.vinted.pl', 'api.vinted.pl'})
REFRESH_PATH = '/web/api/auth/refresh'
#: POST endpoints that only look data up (used by upstream read tools
#: listing_options and get_offer_constraints); they change nothing.
READ_ONLY_POSTS = frozenset({'/api/v2/item_upload/attributes', '/api/v2/offers/request_options'})
SEAL_AAD = b'fadewell-vg2-upstream-session-v1'
DEFAULT_PACE_S = 3.0
DEFAULT_BUDGET = 8

os.environ.setdefault('VINTED_DOMAIN', DOMAIN)

from vinted_mcp import config as up_config  # noqa: E402  (domain env must be set first)
from vinted_mcp import http as up_http  # noqa: E402
from vinted_mcp import session as up_session  # noqa: E402
from vinted_mcp.client import Vinted  # noqa: E402


class GatewayStop(Exception):
    """Raised before any network call that the gateway policy forbids.

    Not a ``CurlError``: upstream never retries it.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class VintedPaused(Exception):
    """The owner's hot button is on: no HQ traffic on the Vinted account."""


class ConfigError(Exception):
    pass


# --- session state -----------------------------------------------------------


@dataclass
class SessionState:
    cookies: dict[str, str]
    source: str
    origin: str  # 'seed' or 'sealed'

    @property
    def refresh_iat(self) -> int:
        return up_session._issued(self.cookies.get('refresh_token_web'))


def parse_seed(text: str) -> SessionState:
    """Accept upstream ``session.json`` or any upstream-parsable cookie text."""
    if not isinstance(text, str) or not text.strip():
        raise ConfigError('seed_missing')
    raw = text.strip()
    source = 'cookies'
    cookies: dict[str, str] = {}
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get('cookies'), dict):
        domain = data.get('domain')
        if domain not in (None, DOMAIN):
            raise ConfigError('seed_wrong_domain')
        cookies = {str(k): str(v) for k, v in data['cookies'].items()}
        source = str(data.get('source') or 'cookies')
    else:
        cookies = up_session.parse_cookie_text(raw)
    kept = up_session._keep(cookies)
    if not (kept.get('refresh_token_web') or kept.get('access_token_web')):
        raise ConfigError('seed_has_no_session_cookies')
    subject = (up_session._jwt(kept.get('access_token_web')).get('sub')
               or up_session._jwt(kept.get('refresh_token_web')).get('sub'))
    if not subject:
        raise ConfigError('seed_is_anonymous')
    return SessionState(kept, source, 'seed')


def _key(seed: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b'fadewell-gateway-v2',
                info=b'upstream-session-seal').derive(seed.strip().encode('utf-8'))


def seal(state: SessionState, seed: str) -> bytes:
    body = json.dumps({'v': 1, 'domain': DOMAIN, 'source': state.source, 'cookies': state.cookies,
                       'upstream': UPSTREAM_SHA, 'sealed_at': int(time.time())}).encode('utf-8')
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(_key(seed)).encrypt(nonce, body, SEAL_AAD))


def unseal(blob: bytes, seed: str) -> Optional[SessionState]:
    """Return the sealed state, or None if it belongs to another seed or is damaged."""
    try:
        raw = base64.b64decode(blob, validate=True)
        if len(raw) < 29:
            return None
        data = json.loads(AESGCM(_key(seed)).decrypt(raw[:12], raw[12:], SEAL_AAD))
    except (InvalidTag, ValueError, TypeError):
        return None
    if not isinstance(data, dict) or data.get('domain') != DOMAIN or not isinstance(data.get('cookies'), dict):
        return None
    return SessionState({str(k): str(v) for k, v in data['cookies'].items()}, str(data.get('source') or 'cookies'),
                        'sealed')


def write_sealed(path: Path, state: SessionState, seed: str) -> None:
    tmp = path.with_name(path.name + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(seal(state, seed))
    os.replace(tmp, path)


class SupabaseStore:
    """Shared sealed state in ``hq_vinted_gateway_session`` (service role only).

    Every Gateway worker (branch or main, any workflow) reads and writes the
    same row, so a token rotated by one run is what the next run uses. Saves
    are monotonic in the database: an older refresh token never wins.
    """

    def __init__(self, url: str, key: str, actor: str = 'gateway'):
        import requests
        self.requests = requests
        self.base = url.rstrip('/') + '/rest/v1'
        self.headers = {'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
        self.actor = actor

    @classmethod
    def from_env(cls, env: dict) -> Optional['SupabaseStore']:
        if env.get('SUPABASE_URL') and env.get('SUPABASE_SERVICE_ROLE_KEY'):
            return cls(env['SUPABASE_URL'], env['SUPABASE_SERVICE_ROLE_KEY'], env.get('GITHUB_RUN_ID') or 'gateway')
        return None

    def vinted_paused(self) -> bool:
        """Hot button state (hq_vinted_safety). A missing table means the switch is not installed yet."""
        r = self.requests.get(f'{self.base}/hq_vinted_safety', headers=self.headers,
                              params={'select': 'paused', 'id': 'eq.true'}, timeout=30)
        if r.status_code == 404:
            return False
        r.raise_for_status()
        rows = r.json()
        return bool(rows and rows[0].get('paused'))

    def load_session(self) -> Optional[SessionState]:
        """Current session from Supabase Vault (written by workers and by the HQ re-login)."""
        r = self.requests.post(f'{self.base}/rpc/get_hq_vinted_gateway_session', headers=self.headers, json={}, timeout=30)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or not isinstance(data.get('cookies'), dict) or data.get('domain', DOMAIN) != DOMAIN:
            return None
        cookies = up_session._keep({str(k): str(v) for k, v in data['cookies'].items()})
        if not (cookies.get('refresh_token_web') or cookies.get('access_token_web')):
            return None
        return SessionState(cookies, str(data.get('source') or 'wizard'), 'store')

    def save_session(self, state: SessionState, sealed: Optional[bytes] = None) -> bool:
        body = {'p_session': {'domain': DOMAIN, 'source': state.source, 'cookies': state.cookies, 'upstream': UPSTREAM_SHA},
                'p_refresh_iat': int(state.refresh_iat), 'p_by': str(self.actor),
                'p_sealed': sealed.decode('ascii') if sealed else None}
        last = None
        for attempt in range(3):
            try:
                r = self.requests.post(f'{self.base}/rpc/put_hq_vinted_gateway_session', headers=self.headers,
                                       json=body, timeout=30)
                r.raise_for_status()
                return bool(r.json())
            except Exception as exc:
                last = exc
                time.sleep(2 * (attempt + 1))
        raise OSError(f'session_store_save_failed: {type(last).__name__}')

    def load(self) -> Optional[bytes]:
        """Legacy sealed blob (key derived from the seed secret); read once for migration."""
        r = self.requests.get(f'{self.base}/hq_vinted_gateway_session', headers=self.headers,
                              params={'select': 'sealed', 'id': 'eq.primary'}, timeout=30)
        r.raise_for_status()
        rows = r.json()
        return rows[0]['sealed'].encode('ascii') if rows else None

    def save(self, blob: bytes, refresh_iat: int) -> bool:
        last = None
        for attempt in range(3):
            try:
                r = self.requests.post(f'{self.base}/rpc/save_hq_vinted_gateway_session', headers=self.headers, timeout=30,
                                       json={'p_sealed': blob.decode('ascii'), 'p_refresh_iat': int(refresh_iat),
                                             'p_upstream_sha': UPSTREAM_SHA, 'p_by': str(self.actor)})
                r.raise_for_status()
                return bool(r.json())
            except Exception as exc:  # network or HTTP: retry, then report
                last = exc
                time.sleep(2 * (attempt + 1))
        raise OSError(f'session_store_save_failed: {type(last).__name__}')


def choose_state(seed: str, sealed_path: Optional[Path], store: Optional[SupabaseStore] = None) -> SessionState:
    """Newest valid tokens win (Vault, legacy sealed, file, seed); a newer login replaces old state."""
    candidates: list[SessionState] = []
    seed_error: Optional[ConfigError] = None
    try:
        seeded: Optional[SessionState] = parse_seed(seed)
    except ConfigError as exc:
        seeded, seed_error = None, exc
    if store is not None:
        current = store.load_session()
        if current is not None:
            candidates.append(current)
        if seeded is not None:
            legacy = store.load()
            sealed = unseal(legacy, seed) if legacy else None
            if sealed is not None:
                candidates.append(sealed)
    if seeded is not None and sealed_path and sealed_path.is_file():
        sealed = unseal(sealed_path.read_bytes(), seed)
        if sealed is not None:
            candidates.append(sealed)
    if seeded is not None:
        candidates.append(seeded)
    if not candidates:
        raise seed_error or ConfigError('session_missing')
    rank = {'store': 3, 'sealed': 2, 'seed': 1}
    return max(candidates, key=lambda c: (c.refresh_iat, rank.get(c.origin, 0)))


# --- network guard -------------------------------------------------------------


@dataclass
class Guard:
    budget: int
    attempts: int = 0
    refreshes: int = 0
    denied: bool = False
    statuses: list[int] = field(default_factory=list)
    #: (METHOD, path) pairs a caller opened for one step of an owner-confirmed
    #: action (only the HQ relist). Empty everywhere else: read-only.
    allowed_writes: frozenset = frozenset()

    def check(self, method: str, url: str) -> None:
        if self.denied:
            raise GatewayStop('denied_latched')
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.hostname not in ALLOWED_HOSTS:
            raise GatewayStop('host_not_allowed')
        is_refresh = method.upper() == 'POST' and parts.path == REFRESH_PATH
        is_lookup = method.upper() == 'POST' and parts.path in READ_ONLY_POSTS
        is_opened = (method.upper(), parts.path) in self.allowed_writes
        if method.upper() != 'GET' and not (is_refresh or is_lookup or is_opened):
            raise GatewayStop('write_blocked')
        if self.attempts >= self.budget:
            raise GatewayStop('budget_exhausted')
        self.attempts += 1
        if is_refresh:
            self.refreshes += 1

    def observe(self, status: int, body: Any) -> None:
        self.statuses.append(status)
        if status == 403:
            # Anti-bot HTML or API refusal: stop the whole run, never retry.
            self.denied = True


def _install_guard(client: Vinted, guard: Guard) -> None:
    session = client.http.session
    original = session.request

    def guarded(method, url, *args, **kwargs):
        guard.check(method, url)
        response = original(method, url, *args, **kwargs)
        guard.observe(response.status_code, None)
        return response

    session.request = guarded


# --- client --------------------------------------------------------------------


@dataclass
class Gateway:
    client: Vinted
    guard: Guard
    state: SessionState
    sealed_path: Optional[Path]
    persist_error: Optional[str] = None

    def cookie_claims(self) -> dict[str, Any]:
        now = time.time()
        out: dict[str, Any] = {}
        for name in ('access_token_web', 'refresh_token_web'):
            exp = up_session._jwt(self.client.http.cookie(name)).get('exp')
            out[name.replace('_web', '') + '_expires_in_s'] = int(exp - now) if isinstance(exp, int) else None
        return out


def build(seed: str, sealed_path: Optional[Path] = None, *, store: Optional[SupabaseStore] = None,
          budget: int = DEFAULT_BUDGET, pace_s: float = DEFAULT_PACE_S, allow_shared_refresh: bool = False) -> Gateway:
    if store is not None and store.vinted_paused():
        raise VintedPaused('Gorący guzik: ruch HQ na koncie Vinted jest wstrzymany.')
    state = choose_state(seed, sealed_path, store)
    up_http.RATE_PACE = max(float(pace_s), 0.6)
    holder: dict = {}

    seed_ok = True
    try:
        parse_seed(seed)
    except ConfigError:
        seed_ok = False

    def save_everywhere() -> None:
        if sealed_path is not None and seed_ok:
            write_sealed(sealed_path, state, seed)
        if store is not None:
            try:
                store.save_session(state, seal(state, seed) if seed_ok else None)
            except OSError as exc:
                if 'gateway' in holder:
                    holder['gateway'].persist_error = str(exc)
                print(f'::error title=Gateway session not persisted::{exc}')
                raise

    def persist(client: Vinted) -> None:
        state.cookies = up_session._keep({**state.cookies, **client.cookies()})
        save_everywhere()

    client = Vinted(state.cookies, domain=DOMAIN, persist_fn=persist)
    guard = Guard(budget=budget)
    _install_guard(client, guard)
    if state.source != 'wizard' and not allow_shared_refresh:
        # Same rule as upstream cmd_login: never refresh tokens shared with a browser.
        client.http.on_unauthorized = None
    gateway = Gateway(client, guard, state, sealed_path)
    holder['gateway'] = gateway
    if state.origin != 'store' and (store is not None or state.origin == 'seed'):
        save_everywhere()  # adopt the seed, or carry an older stored state into the Vault
    return gateway


def build_anonymous(*, budget: int = DEFAULT_BUDGET, pace_s: float = DEFAULT_PACE_S) -> Gateway:
    """Upstream client without the owner's account: public pages and wardrobe.

    Same curl_cffi transport and guard; anonymous cookies come from the first
    page visit. Never touches the account session, so it cannot revoke it.
    """
    up_http.RATE_PACE = max(float(pace_s), 0.6)
    client = Vinted(None, domain=DOMAIN)
    guard = Guard(budget=budget)
    _install_guard(client, guard)
    return Gateway(client, guard, SessionState({}, 'anonymous', 'anonymous'), None)


def blocked(response: up_http.Response) -> bool:
    return response.blocked or response.status == 403


__all__ = ['ConfigError', 'Gateway', 'GatewayStop', 'Guard', 'SessionState', 'SupabaseStore', 'UPSTREAM_SHA', 'build',
           'build_anonymous',
           'choose_state', 'parse_seed', 'seal', 'unseal', 'up_config']
