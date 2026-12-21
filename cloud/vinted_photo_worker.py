"""Offline photo worker contract. No Vinted HTTP or HQ writes implemented.

Trusted transport must enforce allowed DNS/address, no redirects, 10s timeout
and bounded streaming before constructing ImageReply. Store must be private,
create-only/content-verified. A partial upload is an orphan, never a DEN link.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from typing import Protocol
from uuid import UUID
import warnings

from PIL import Image, UnidentifiedImageError
from vinted_photo_contract import Receipt, ListingPhotos, stage_photo_plan
from vinted_wardrobe_worker import Rpc, Outcome, GateClosed
from vinted_read_adapter import ReadFailed

MAX_BYTES=12*1024*1024
MAX_TOTAL=40*1024*1024
MAX_PIXELS=32_000_000
FORMATS={'JPEG':('image/jpeg','jpg'),'PNG':('image/png','png'),'WEBP':('image/webp','webp')}


@dataclass(frozen=True)
class ImageReply:
    status:int
    mime:str
    body:bytes
    final_url:str
    retry_after:int|None=None


class Images(Protocol):
    def get(self,url:str,max_bytes:int)->ImageReply: ...


class PrivateStore(Protocol):
    def put_verified(self,key:str,body:bytes,mime:str,digest:str)->None: ...


def inspect_image(reply:ImageReply,url:str)->tuple[str,str,str]:
    if reply.status!=200: raise ReadFailed(reply.status,reply.retry_after)
    if reply.final_url!=url or not isinstance(reply.body,bytes) or not 1<=len(reply.body)<=MAX_BYTES:
        raise ValueError('invalid image response')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(BytesIO(reply.body)) as im:
                fmt=im.format
                if fmt not in FORMATS or im.width*im.height>MAX_PIXELS or getattr(im,'n_frames',1)!=1:
                    raise ValueError('unsupported image')
                im.verify()
            with Image.open(BytesIO(reply.body)) as im:
                im.load()
        mime,ext=FORMATS[fmt]
        if reply.mime.split(';',1)[0].strip().lower()!=mime: raise ValueError('image mime mismatch')
        return mime,ext,sha256(reply.body).hexdigest()
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError,Image.DecompressionBombWarning) as exc:
        raise ValueError('invalid image bytes') from exc


def run_photo(rpc:Rpc,images:Images,store:PrivateStore,scope:str,receipt:Receipt,
              transaction_id:str,item_ids:tuple[str,...],listings:tuple[ListingPhotos,...],*,enabled:bool=False)->Outcome:
    """Receipt and account authorization must be verified by trusted caller.

    All photos are decoded/validated before any storage write. SQL records
    manifest only after every put succeeds. Never mark captured on ambiguity.
    """
    if enabled is not True: return Outcome('disabled')
    try:
        plans=stage_photo_plan(receipt,transaction_id,item_ids,listings)
        if len(plans)>10: raise ValueError('bundle too large for photo worker')
    except ValueError: return Outcome('review_required')
    try:
        lease=rpc('hq_vg2_claim',{'p_scope':scope,'p_ttl':120,'p_capability':'get_transaction','p_work_key':'photo:'+receipt.transaction_id})
        if lease is None: return Outcome('no_lease')
        if lease.get('scope')!=scope or lease.get('capability')!='get_transaction' or lease.get('work_key')!='photo:'+receipt.transaction_id: return Outcome('unsupported_lease')
        fence={'p_scope':scope,'p_job':str(UUID(lease['id'])),'p_token':str(UUID(lease['token']))}
    except Exception: return Outcome('claim_unknown')
    def permit():
        if rpc('hq_vg2_permit_read',{**fence,'p_min_remaining':15}) is not True: raise GateClosed('gate closed')
    def fail(status,retry_after=None):
        try:
            ok=rpc('hq_vg2_finish',{**fence,'p_http_status':status,'p_valid_complete_read':False,'p_retry_after':retry_after})
            return Outcome('failed' if ok is True else 'fence_lost')
        except Exception:return Outcome('completion_unknown')
    manifest=[];bodies=[];total=0
    try:
        for plan in plans:
            seen=set();ordinal=0
            for url in plan.urls:
                permit();reply=images.get(url,MAX_BYTES)
                mime,ext,digest=inspect_image(reply,url)
                if digest in seen:continue
                seen.add(digest);ordinal+=1;total+=len(reply.body)
                if total>MAX_TOTAL:raise ValueError('bundle byte budget exceeded')
                key=f"vg2/{fence['p_job']}/{plan.listing_id}/{digest}.{ext}"
                manifest.append({'listing_id':plan.listing_id,'den_id':plan.den_id,'ordinal':ordinal,'sha256':digest,'mime':mime,'bytes':len(reply.body),'key':key})
                bodies.append(reply.body)
    except GateClosed:return Outcome('fence_lost')
    except ReadFailed as exc:return fail(exc.status,exc.retry_after)
    except ValueError:return fail(200)
    except Exception:return Outcome('read_unknown')
    try:
        for row,body in zip(manifest,bodies):
            permit();store.put_verified(row['key'],body,row['mime'],row['sha256'])
        ok=rpc('hq_vg2_stage_photos',{**fence,'p_transaction':receipt.transaction_id,'p_den_ids':list(receipt.den_ids),'p_items':manifest})
        return Outcome('staged',len(manifest)) if ok is True else Outcome('fence_lost')
    except GateClosed:return Outcome('fence_lost')
    except Exception:return Outcome('staging_unknown')
