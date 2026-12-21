"""Authorized web API read transport. No browser impersonation or evasion.

User confirmed Vinted's permission for programmatic web API reads 2026-12-21.
Exact server-side credential scheme must be confirmed before enablement.
No retries, redirects, cookies harvested from browser, or automatic login.
This module is not wired to a scheduled job; tests do not contact Vinted.
"""
from dataclasses import dataclass
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import json
import os
import re
import time
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode
from urllib.request import build_opener,HTTPRedirectHandler,Request

from vinted_read_adapter import Reply,ReadFailed

HOST='https://www.vinted.pl'
MAX_BODY=2*1024*1024
TIMEOUT=10

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return None

def _retry_after(raw):
    if not raw:return None
    try:return max(0,int(raw))
    except (ValueError,TypeError):
        try:return max(0,int((parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds()))
        except (ValueError,TypeError,OverflowError):return None

@dataclass(frozen=True,repr=False)
class ReadCredential:
    # Stored only in trusted process memory; repr does not reveal the value.
    header:str
    value:str
    def __post_init__(self):
        if self.header not in ('Authorization','Cookie') or not isinstance(self.value,str) or not self.value or len(self.value)>16000 or any(c in self.value for c in '\r\n'):
            raise ValueError('invalid authorized credential configuration')
    def __repr__(self):return 'ReadCredential(<redacted>)'

def approved_cookie(raw):
    """Owner-supplied access credential only, never refresh or anti-bot cookies."""
    if not isinstance(raw,str) or not re.fullmatch(r'access_token_web=[A-Za-z0-9._~+/%=-]{1,12000}',raw):
        raise ValueError('only the authorized access session cookie is accepted')
    return ReadCredential('Cookie',raw)

def configured_source(environ=None):
    """Explicit enable flag and user-provided approved credential, no fallbacks."""
    env=os.environ if environ is None else environ
    if env.get('HQ_VG2_AUTH_READ_ENABLED')!='true':raise PermissionError('authorized read disabled')
    mode=env.get('HQ_VG2_AUTH_MODE');secret=env.get('HQ_VG2_AUTH_SECRET')
    if not secret:raise PermissionError('authorized credential not configured')
    if mode=='bearer':credential=ReadCredential('Authorization','Bearer '+secret)
    elif mode=='session_cookie':credential=approved_cookie(secret)
    else:raise PermissionError('authorized credential mode not configured')
    return AuthorizedWardrobeSource(credential)

class AuthorizedWardrobeSource:
    def __init__(self,credential:ReadCredential,opener=None,clock=time.time):
        self.credential=credential
        self._opener=opener or build_opener(NoRedirect())
        self._anchor=clock()
        self._seller=None
        self._blocked=False

    def page(self,seller_id:int,number:int)->Reply:
        if type(seller_id) is not int or seller_id<=0 or type(number) is not int or not 1<=number<=100:
            raise ValueError('invalid wardrobe page')
        if self._seller is None:self._seller=seller_id
        if seller_id!=self._seller:raise ValueError('seller scope mismatch')
        path=f'/api/v2/wardrobe/{seller_id}/items'
        params=urlencode({'page':number,'per_page':96,'order':'newest_first','time':self._anchor})
        return self._get(path+'?'+params)

    def identity(self)->Reply:
        """Fixed account identity endpoint, not a public profile or a JWT claim."""
        return self._get('/api/v2/users/current')

    def transaction(self,transaction_id:int,*,identity_verified:bool,permit)->Reply:
        """Read one purchase deal after verified account and durable gate."""
        if type(transaction_id) is not int or transaction_id<=0:raise ValueError('invalid transaction id')
        if identity_verified is not True or not callable(permit) or permit() is not True:
            raise PermissionError('account gate required')
        return self._get(f'/api/v2/transactions/{transaction_id}')

    def _get(self,path:str)->Reply:
        if self._blocked:raise PermissionError('provider gate closed')
        req=Request(HOST+path,headers={'Accept':'application/json','User-Agent':'FADEWELL-Gateway/2.0',self.credential.header:self.credential.value},method='GET')
        try:
            with self._opener.open(req,timeout=TIMEOUT) as response:
                status=response.status
                if status in (401,403,429):self._blocked=True
                if status!=200:return Reply(status,None,_retry_after(response.headers.get('Retry-After')))
                if response.geturl()!=req.full_url:raise ValueError('unexpected redirect')
                if response.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json':raise ValueError('unexpected response content type')
                length=response.headers.get('Content-Length')
                if length is not None and (not length.isdigit() or int(length)>MAX_BODY):raise ValueError('response exceeds byte budget')
                body=response.read(MAX_BODY+1)
                if len(body)>MAX_BODY:raise ValueError('response exceeds byte budget')
                return Reply(200,json.loads(body))
        except HTTPError as exc:
            # Never log response body or authentication header. No fallback.
            if exc.code in (401,403,429):self._blocked=True
            try:return Reply(exc.code,None,_retry_after((exc.headers or {}).get('Retry-After')))
            finally:exc.close()
        except (URLError,TimeoutError,OSError) as exc:
            raise ReadFailed(None) from None
