"""Read-only migration diagnostic for the pre-existing authorized sealed session.
No browser/profile access, no refresh, no fallback to bootstrap credentials,
no cache writes. Decryption remains in the same trusted server-side runtime.
The access token is never output; local expiry check is not proof of identity.
"""
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import time
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from vinted_authorized_web import approved_cookie,AuthorizedWardrobeSource
from vinted_identity_probe import verify

AAD=b'fadewell-vinted-buyer-session-v1'
MAX_SEALED=65536


def access_from_sealed(sealed,bootstrap,*,now):
    if not isinstance(sealed,bytes) or not 1<=len(sealed)<=MAX_SEALED or not isinstance(bootstrap,str) or not bootstrap:
        raise ValueError('approved cache configuration missing')
    try:
        raw=base64.b64decode(sealed,validate=True)
        if len(raw)<29:raise ValueError('invalid sealed session')
        data=AESGCM(hashlib.sha256(bootstrap.encode('utf-8')).digest()).decrypt(raw[:12],raw[12:],AAD).decode('utf-8')
        values=[]
        for part in data.split(';'):
            name,sep,value=part.strip().partition('=')
            if sep and name=='access_token_web':values.append(value)
        if len(values)!=1:raise ValueError('access session ambiguous or missing')
        access=values[0]
        segments=access.split('.')
        if len(segments)!=3:raise ValueError('expiry not verifiable')
        claims=json.loads(base64.urlsafe_b64decode(segments[1]+'='*(-len(segments[1])%4)))
        expiry=claims.get('exp') if isinstance(claims,dict) else None
        if type(expiry) is not int or expiry<=now+60:raise ValueError('access expired or near expiry')
        return approved_cookie('access_token_web='+access)
    except (InvalidTag,ValueError,TypeError,UnicodeError,binascii.Error):
        raise ValueError('sealed session unavailable or not fresh') from None


def run(sealed,bootstrap,expected_id,*,now,source_factory=AuthorizedWardrobeSource):
    if type(expected_id) is not int or expected_id<=0:return {'result':'configuration_required'}
    try:credential=access_from_sealed(sealed,bootstrap,now=now)
    except ValueError:return {'result':'cache_unavailable_or_expired','authenticated_identity_verified':False}
    return verify(source_factory(credential),expected_id)


def main():
    try:
        if os.environ.get('HQ_VG2_CACHE_PROBE_ENABLED')!='true':raise ValueError('disabled')
        p=Path(os.environ['HQ_VG2_CACHE_FILE'])
        if not p.is_file() or p.is_symlink() or p.stat().st_size>MAX_SEALED:raise ValueError('cache missing')
        report=run(p.read_bytes(),os.environ['HQ_VG2_CACHE_KEY'],int(os.environ['VINTED_USER_ID']),now=int(time.time()))
    except (OSError,ValueError,KeyError):report={'result':'cache_unavailable_or_expired','authenticated_identity_verified':False}
    print(json.dumps(report,sort_keys=True))
    return 0 if report.get('authenticated_identity_verified') is True else 1

if __name__=='__main__':raise SystemExit(main())
