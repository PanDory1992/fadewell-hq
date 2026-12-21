"""Pure staged snapshot validation; no database writes or network transport.

Input is a normalized adapter envelope, not an assertion about upstream JSON.
Only a future audited adapter may construct these envelopes from API results.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Listing:
    id: int
    seller_id: int
    price: Decimal
    currency: str
    status: str
    title: str | None = None
    views: int | None = None
    favourites: int | None = None
    visible: bool | None = None
    photo_url: str | None = None
    condition_label: str | None = None


@dataclass(frozen=True)
class Page:
    capture_id: str
    number: int
    total_pages: int
    total_items: int
    items: tuple[Listing, ...]


@dataclass(frozen=True)
class Snapshot:
    capture_id: str
    seller_id: int
    captured_at: datetime
    listings: tuple[Listing, ...]


def stage_snapshot(pages: tuple[Page, ...], *, seller_id: int,
                   captured_at: datetime) -> Snapshot:
    """Reject partial/ambiguous data instead of publishing an empty wardrobe.

    The adapter must supply trustworthy pagination, account identity and UTC
    source time. This does not infer a sale from disappearance of a listing.
    """
    if not pages or type(seller_id) is not int or seller_id <= 0:
        raise ValueError("missing pages or seller identity")
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("timezone-aware capture time required")
    first = pages[0]
    if (not first.capture_id or first.total_items < 0 or first.total_pages < 1
            or first.total_pages != len(pages)):
        raise ValueError("incomplete pagination")
    ids: set[int] = set()
    items: list[Listing] = []
    for number, page in enumerate(pages, start=1):
        if (page.capture_id, page.number, page.total_pages, page.total_items) != (
            first.capture_id, number, first.total_pages, first.total_items
        ):
            raise ValueError("mixed, duplicate or missing page")
        if not page.items and first.total_items != 0:
            raise ValueError("unexpected empty page")
        for item in page.items:
            if (type(item.id) is not int or item.id <= 0 or item.id in ids
                    or item.seller_id != seller_id):
                raise ValueError("duplicate or foreign listing")
            if (not isinstance(item.price, Decimal) or not item.price.is_finite()
                    or item.price < 0 or item.currency != "PLN"):
                raise ValueError("invalid currency or amount")
            if item.status not in {"active", "hidden", "reserved", "draft", "under_review", "sold", "unknown"}:
                raise ValueError("invalid listing status")
            if any(x is not None and (type(x) is not int or not 0<=x<=2147483647) for x in (item.views,item.favourites)):
                raise ValueError('invalid observed counters')
            if item.visible is not None and type(item.visible) is not bool:
                raise ValueError('invalid visibility')
            for value,limit in ((item.title,1000),(item.condition_label,200),(item.photo_url,4096)):
                if value is not None and (not isinstance(value,str) or len(value)>limit):raise ValueError('invalid listing metadata')
            ids.add(item.id)
            items.append(item)
    if len(items) != first.total_items:
        raise ValueError("item count mismatch")
    return Snapshot(first.capture_id, seller_id, captured_at, tuple(items))
