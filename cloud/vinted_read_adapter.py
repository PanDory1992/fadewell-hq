"""Read adapter boundary, verified against synthetic wardrobe envelopes.

The live WardrobeSource is vinted_upstream_sources.UpstreamWardrobeSource,
backed by the pinned figurophobia/vinted-mcp client behind the Gateway guard
(read-only methods, attempt budget, stop after 403). This module stays
transport-free and validates whatever envelope a source returns.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import uuid4
from vinted_photo_contract import _valid_url

from vinted_snapshot_contract import Listing, Page, Snapshot, stage_snapshot
from vinted_queue_contract import Queue


@dataclass(frozen=True)
class Reply:
    status: int
    body: object
    retry_after: int | None = None


class WardrobeSource(Protocol):
    def page(self, seller_id: int, number: int) -> Reply: ...


class ReadFailed(Exception):
    def __init__(self, status: int | None, retry_after: int | None = None):
        super().__init__('read_failed')
        self.status = status
        self.retry_after = retry_after


def _integer(value: object, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError('invalid integer')
    return value


def _listing(raw: object, seller_id: int) -> Listing:
    if not isinstance(raw, dict):
        raise ValueError('invalid listing')
    user = raw.get('user')
    identities = [x for x in (raw.get('user_id'), user.get('id') if isinstance(user,dict) else None) if x is not None]
    if not identities or any(type(x) is not int or x != seller_id for x in identities):
        raise ValueError('wrong seller')
    money = raw.get('price')
    if isinstance(money,dict):
        amount = money.get('amount')
        currency = money.get('currency_code')
        if raw.get('currency') is not None and raw['currency'] != currency:
            raise ValueError('conflicting currency')
    else:
        amount,currency = money,raw.get('currency')
    if not isinstance(amount,(str,int)) or type(amount) is bool:
        raise ValueError('unsafe amount')
    try:
        price = Decimal(amount)
    except InvalidOperation:
        raise ValueError('invalid amount') from None
    flags = ('is_closed','is_draft','is_hidden','is_reserved','is_processing')
    if any(k in raw and type(raw[k]) is not bool for k in flags):
        raise ValueError('invalid listing flag')
    # A closed listing is NOT sale evidence. Missing flags are unknown.
    status = 'unknown'
    if raw.get('is_closed') is not True:
        for flag, value in (('is_draft','draft'),('is_hidden','hidden'),('is_reserved','reserved'),('is_processing','under_review')):
            if raw.get(flag) is True:
                status = value
                break
        else:
            if all(raw.get(flag) is False for flag in flags):
                status = 'active'
    condition=raw.get('status') or raw.get('condition')
    if isinstance(condition,dict):condition=condition.get('title') or condition.get('name') or condition.get('label')
    if not isinstance(condition,str):condition=None
    photo=raw.get('photo')
    if photo is None and isinstance(raw.get('photos'),list) and raw['photos']:photo=raw['photos'][0]
    url=None
    if isinstance(photo,dict):
        high=photo.get('high_resolution');url=(high.get('url') if isinstance(high,dict) else None) or photo.get('url')
        if url is not None and not _valid_url(url): raise ValueError('invalid listing photo reference')
    return Listing(_integer(raw.get('id'),1),seller_id,price,currency,status,raw.get('title'),raw.get('view_count'),raw.get('favourite_count'),raw.get('is_visible'),url,condition)


def collect(source: WardrobeSource, seller_id: int, captured_at: datetime, *, max_pages: int = 100) -> Snapshot:
    """Strict adapter against the wardrobe envelope used by existing HQ.

    MCP my_items drops pagination metadata. This uses a page envelope boundary
    instead, preserving explicit counts and checking stability across pages.
    No fallback to a different transport following a denial.
    """
    if type(max_pages) is not int or not 1 <= max_pages <= 100:
        raise ValueError('invalid page cap')
    capture = str(uuid4())
    pages = []
    expected = None
    for number in range(1,max_pages+1):
        reply = source.page(seller_id,number)
        if reply.status != 200:
            raise ReadFailed(reply.status,reply.retry_after)
        data = reply.body
        if not isinstance(data,dict) or not isinstance(data.get('pagination'),dict) or not isinstance(data.get('items'),list):
            raise ValueError('invalid wardrobe response')
        p = data['pagination']
        counts = (_integer(p.get('total_pages'),1),_integer(p.get('total_entries')))
        if counts[0] > max_pages or (expected is not None and expected != counts):
            raise ValueError('unstable or excessive pagination')
        expected = counts
        pages.append(Page(capture,number,*counts,tuple(_listing(x,seller_id) for x in data['items'])))
        if number == counts[0]:
            return stage_snapshot(tuple(pages),seller_id=seller_id,captured_at=captured_at)
    raise ValueError('incomplete wardrobe')


def run_fixture_job(queue: Queue, source: WardrobeSource, scope: str, seller_id: int,
                    captured_at: datetime, clock) -> Snapshot | None:
    """Offline integration harness. An accepted snapshot is staged in memory.

    Production will need DB-time checks before every request, atomic staging
    plus fenced completion, and an authorized adapter. No DB publication here.
    """
    lease = queue.claim(scope,clock())
    if lease is None:
        return None
    if lease.capability != 'my_items':
        queue.finish(lease,clock(),400)
        return None
    try:
        result = collect(source,seller_id,captured_at)
    except ReadFailed as exc:
        queue.finish(lease,clock(),exc.status,retry_after=exc.retry_after)
        return None
    except ValueError:
        queue.finish(lease,clock(),200,valid_complete_read=False)
        return None
    return result if queue.finish(lease,clock(),200,valid_complete_read=True) else None
