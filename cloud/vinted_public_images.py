"""Fixed-host, anonymous CDN image transport for the validated photo worker.
No authenticated headers, redirects, proxies, or retries. DNS is resolved once,
validated and pinned to the connection; TLS still verifies the original host.
"""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
from vinted_photo_contract import _valid_url
from vinted_photo_worker import ImageReply,MAX_BYTES
from vinted_read_adapter import ReadFailed


def _retry_after(raw):
    if not raw:return None
    try:return max(0,int(raw))
    except (ValueError,TypeError):
        try:return max(0,int((parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds()))
        except (ValueError,TypeError,OverflowError):return None


def public_address(host,resolver=socket.getaddrinfo):
    records=resolver(host,443,type=socket.SOCK_STREAM)
    addresses=[str(ipaddress.ip_address(row[4][0])) for row in records]
    if not addresses or any(not ipaddress.ip_address(x).is_global for x in addresses):
        raise ValueError('nonpublic CDN address')
    return addresses[0]

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,address):
        super().__init__(host,443,timeout=10,context=ssl.create_default_context())
        self._address=address
    def connect(self):
        raw=socket.create_connection((self._address,443),self.timeout)
        try:self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception:raw.close();raise

class PublicImages:
    def __init__(self,*,permit,connection=PinnedHTTPS,resolver=socket.getaddrinfo):
        if not callable(permit):raise ValueError('durable gate required')
        self._permit=permit;self._connection=connection;self._resolver=resolver
    def get(self,url,max_bytes):
        if not _valid_url(url) or type(max_bytes) is not int or not 1<=max_bytes<=MAX_BYTES:raise ValueError('invalid image scope')
        if self._permit() is not True:raise PermissionError('provider gate closed')
        u=urlsplit(url);target=u.path+('?' +u.query if u.query else '')
        # Do not log full URLs, even when malformed.
        try:
            address=public_address(u.hostname,self._resolver)
            conn=self._connection(u.hostname,address)
            try:
                conn.request('GET',target,headers={'Accept':'image/jpeg,image/png,image/webp','User-Agent':'FADEWELL-Gateway/2.0'})
                r=conn.getresponse();code=r.status
                if code!=200:return ImageReply(code,'',b'',url,_retry_after(r.getheader('Retry-After')))
                mime=r.getheader('Content-Type','');length=r.getheader('Content-Length')
                if length is not None and (not length.isdigit() or int(length)>max_bytes):raise ValueError('invalid image length')
                if mime.split(';',1)[0].strip().lower() not in ('image/jpeg','image/png','image/webp'):raise ValueError('unexpected image type')
                body=r.read(max_bytes+1)
                if len(body)>max_bytes:raise ValueError('image byte limit')
                return ImageReply(200,mime,body,url)
            finally:conn.close()
        except (OSError,http.client.HTTPException):raise ReadFailed(None) from None
