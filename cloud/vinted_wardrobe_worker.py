"""Gateway worker integration boundary, no live transport enabled.

Reads are injected from an authorized transport with zero hidden retries and
at most 10s per request. A DB-time gate is checked before each page. All staging
and completion occur in the same SQL transaction. No canonical HQ writes.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol, Any
from uuid import UUID

from vinted_read_adapter import WardrobeSource, Reply, ReadFailed, collect


class Rpc(Protocol):
    def __call__(self, function: str, arguments: dict[str, Any]) -> Any: ...


class GateClosed(Exception):
    pass


@dataclass(frozen=True)
class Outcome:
    state: str
    count: int | None = None


def _uuid(value):
    if not isinstance(value,str):
        raise ValueError('invalid lease identity')
    return str(UUID(value))


class FencedSource:
    def __init__(self, source: WardrobeSource, rpc: Rpc, fence: dict):
        self.source,self.rpc,self.fence=source,rpc,fence

    def page(self, seller_id: int, number: int) -> Reply:
        if self.rpc('hq_vg2_permit_read',{**self.fence,'p_min_remaining':15}) is not True:
            raise GateClosed('read gate closed')
        return self.source.page(seller_id,number)


def run_wardrobe(rpc: Rpc, source: WardrobeSource, scope: str, seller_id: int, *,
                 enabled: bool = False, clock=lambda:datetime.now(timezone.utc)) -> Outcome:
    """One job at a time; trusted scheduler configuration only. Default off.

    Not exposed remotely. Injected source is not proof of platform permission.
    If DB RPC outcome is ambiguous, stop; never claim or stage a second time.
    """
    if enabled is not True:
        return Outcome('disabled')
    if type(seller_id) is not int or seller_id<=0 or not isinstance(scope,str) or not scope:
        raise ValueError('invalid trusted configuration')
    try:
        lease=rpc('hq_vg2_claim',{'p_scope':scope,'p_ttl':120,'p_capability':'my_items'})
        if lease is None:
            return Outcome('no_lease')
        if not isinstance(lease,dict) or lease.get('scope')!=scope or lease.get('capability')!='my_items':
            return Outcome('unsupported_lease')
        fence={'p_scope':scope,'p_job':_uuid(lease.get('id')),'p_token':_uuid(lease.get('token'))}
    except Exception:
        return Outcome('claim_unknown')

    def fail(status, retry_after=None):
        try:
            value=rpc('hq_vg2_finish',{**fence,'p_http_status':status,'p_valid_complete_read':False,'p_retry_after':retry_after})
            return Outcome('failed' if value is True else 'fence_lost')
        except Exception:
            return Outcome('completion_unknown')

    try:
        snap=collect(FencedSource(source,rpc,fence),seller_id,clock())
        items=[]
        for item in snap.listings:
            if item.price!=item.price.quantize(Decimal('0.01')):
                raise ValueError('excess price precision')
            items.append({'id':item.id,'seller_id':item.seller_id,'price':format(item.price,'.2f'),
                          'currency':item.currency,'status':item.status,'title':item.title,'views':item.views,
                          'favourites':item.favourites,'visible':item.visible,'photo_url':item.photo_url,'condition_label':item.condition_label})
    except GateClosed:
        return Outcome('fence_lost')
    except ReadFailed as exc:
        return fail(exc.status,exc.retry_after)
    except ValueError:
        return fail(200)
    except Exception:
        # A transport/gate exception is not evidence that Vinted succeeded.
        # Do not retry or stage; retain lease until explicit recovery.
        return Outcome('read_unknown')
    try:
        ok=rpc('hq_vg2_stage_wardrobe',{**fence,'p_seller':snap.seller_id,
              'p_captured':snap.captured_at.isoformat(),'p_count':len(items),'p_items':items})
        return Outcome('staged',len(items)) if ok is True else Outcome('fence_lost')
    except Exception:
        return Outcome('staging_unknown')
