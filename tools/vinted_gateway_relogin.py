"""FADEWELL Gateway v2: log in to Vinted again and hand the new session to HQ.

Started by the "Zaloguj ponownie do Vinted" button in HQ Vinted Center through
fadewell-login://start/?ticket=<one-time ticket>. Uses the pinned upstream
login exactly (figurophobia/vinted-mcp ``login_wizard``: a separate browser
window, an independent session). The session is posted once to the HQ Edge
function hq-vinted-session-upload together with the ticket; nothing is
copied to the clipboard and no cookie is printed.

The wizard's browser profile is wiped before and after: tokens left in that
profile are older than the Gateway's, and Vinted revokes a session when an
older (rotated) refresh token is used again.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

UPLOAD = 'https://qgjkxtolyhbwpvncwtkn.supabase.co/functions/v1/hq-vinted-session-upload'


def ticket_from(arg: str):
    query = urllib.parse.urlsplit(arg or '').query
    ticket = (urllib.parse.parse_qs(query).get('ticket') or [''])[0]
    return ticket if re.fullmatch(r'[A-Za-z0-9_-]{30,100}', ticket) else None


def main() -> int:
    ticket = ticket_from(sys.argv[1] if len(sys.argv) > 1 else '')
    if not ticket:
        print('Brak biletu. Uruchom logowanie przyciskiem w HQ (Vinted Center).')
        return 2
    os.environ.setdefault('VINTED_DOMAIN', 'pl')
    from vinted_mcp import session as upstream

    profile = upstream.WIZARD_PROFILE
    shutil.rmtree(profile, ignore_errors=True)
    fd, path = tempfile.mkstemp(suffix='.json')
    os.close(fd)
    try:
        print('Otwieram osobne okno logowania Vinted. Zaloguj sie na konto falka.falka35;')
        print('okno zamknie sie samo po zalogowaniu.')
        upstream.login_wizard('pl', path)
        with open(path, encoding='utf-8') as f:
            cookies = json.load(f).get('cookies') or {}
        body = json.dumps({'ticket': ticket, 'session': {'domain': 'pl', 'source': 'wizard', 'cookies': cookies}}).encode('utf-8')
        request = urllib.request.Request(UPLOAD, data=body, method='POST', headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                json.load(response)
        except urllib.error.HTTPError as error:
            try:
                reason = json.loads(error.read() or b'{}').get('error')
            except ValueError:
                reason = None
            print(f'HQ nie przyjal sesji (HTTP {error.code}): {reason or "nieznany powod"}')
            return 1
        print('Gotowe: HQ odebral nowa sesje i sprawdza konto. Wroc do Vinted Center.')
        return 0
    finally:
        if os.path.exists(path):
            os.remove(path)
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
