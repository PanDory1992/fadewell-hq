"""Approved public JSON reads, no cookies, browser, redirects, or fallback.
A fresh provider approval and an open durable gate are required before each GET.
No claim that Vinted currently accepts anonymous requests.
"""
from urllib.parse import urlencode
from urllib.request import build_opener,Request
from urllib.error import HTTPError,URLError
import json
from vinted_authorized_web import NoRedirect,MAX_BODY,TIMEOUT,_retry_after
from vinted_read_adapter import Reply,ReadFailed

CORE='https://www.vinted.pl/api/v2'
EDGE='https://api.vinted.pl'

class PublicSource:
    def __init__(self,*,approved=False,permit=None,opener=None):
        if approved is not True or not callable(permit):raise PermissionError('explicit public approval and gate required')
        self._permit=permit;self._opener=opener or build_opener(NoRedirect());self._blocked=False
    def wardrobe(self,seller_id,page=1):
        if type(seller_id) is not int or seller_id<=0 or type(page) is not int or not 1<=page<=100:raise ValueError('invalid public wardrobe scope')
        return self._get(CORE+f'/wardrobe/{seller_id}/items',{'page':page,'per_page':96,'order':'newest_first'})
    def seller(self,seller_id):
        if type(seller_id) is not int or seller_id<=0:raise ValueError('invalid seller scope')
        return self._get(CORE+f'/users/{seller_id}',{})
    def search(self,text,page=1):
        if not isinstance(text,str) or len(text)>200 or type(page) is not int or not 1<=page<=100:raise ValueError('invalid search scope')
        return self._get(EDGE+'/svc-catalogue/items',{'search_text':text,'page':page,'per_page':24,'order':'relevance'})
    def _get(self,url,params):
        if self._blocked or self._permit() is not True:raise PermissionError('provider gate closed')
        full=url+('?' + urlencode(params) if params else '')
        request=Request(full,method='GET',headers={'Accept':'application/json','User-Agent':'FADEWELL-Gateway/2.0'})
        try:
            with self._opener.open(request,timeout=TIMEOUT) as r:
                code=r.status
                if code in (401,403,429):self._blocked=True
                if code!=200:return Reply(code,None,_retry_after(r.headers.get('Retry-After')))
                if r.geturl()!=full or r.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json':raise ValueError('invalid public response')
                length=r.headers.get('Content-Length')
                if length is not None and (not length.isdigit() or int(length)>MAX_BODY):raise ValueError('invalid response length')
                body=r.read(MAX_BODY+1)
                if len(body)>MAX_BODY:raise ValueError('response too large')
                return Reply(200,json.loads(body))
        except HTTPError as exc:
            try:
                if exc.code in (401,403,429):self._blocked=True
                return Reply(exc.code,None,_retry_after((exc.headers or {}).get('Retry-After')))
            finally:exc.close()
        except (URLError,TimeoutError,OSError):raise ReadFailed(None) from None
