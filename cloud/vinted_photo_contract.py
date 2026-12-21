"""Pure photo-capture planning from already validated purchase evidence.

No downloading, URLs are not authorization, no uploads and no DEN mutations.
The upstream transaction transport and image validation remain separate gates.
"""
from dataclasses import dataclass
import re
import unicodedata
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Receipt:
    transaction_id: str
    den_ids: tuple[str, ...]
    titles: tuple[str, ...]


@dataclass(frozen=True)
class ListingPhotos:
    listing_id: str
    title: str
    urls: tuple[str, ...]


@dataclass(frozen=True)
class PhotoPlan:
    listing_id: str
    den_id: str
    urls: tuple[str, ...]


def _norm(title: str) -> str:
    return ' '.join(unicodedata.normalize('NFKC',title).casefold().split())


def _valid_url(url: str) -> bool:
    if not isinstance(url,str) or len(url)>4096 or any(ord(c)<33 for c in url):
        return False
    try:
        u=urlsplit(url)
        return bool(u.scheme=='https' and re.fullmatch(r'images\d*\.vinted\.net',u.hostname or '')
                    and u.port in (None,443) and u.username is None and u.password is None and u.path and not u.fragment)
    except ValueError:
        return False


def stage_photo_plan(receipt: Receipt, transaction_id: str, item_ids: tuple[str,...],
                     listings: tuple[ListingPhotos,...]) -> tuple[PhotoPlan,...]:
    """All-or-review, never bundle-link by position. Max three per listing.

    Existing account/transaction authorization, HTTP content type, size,
    redirects, resolved address and private storage checks must run elsewhere.
    """
    if not re.fullmatch(r'[0-9]+',receipt.transaction_id) or transaction_id!=receipt.transaction_id:
        raise ValueError('transaction identity mismatch')
    n=len(item_ids)
    if (n<1 or n!=len(receipt.den_ids) or n!=len(receipt.titles) or n!=len(listings)
        or len(set(item_ids))!=n or len(set(receipt.den_ids))!=n
        or any(not re.fullmatch(r'[0-9]+',x) for x in item_ids)
        or any(not re.fullmatch(r'DEN-[0-9]+',x) for x in receipt.den_ids)
        or {x.listing_id for x in listings}!=set(item_ids)):
        raise ValueError('identity or item count mismatch')
    src=tuple(_norm(x) for x in receipt.titles)
    dst=tuple(_norm(x.title) for x in listings)
    if n>1 and (not all(src) or len(set(src))!=n or set(src)!=set(dst)):
        raise ValueError('ambiguous bundle titles: review required')
    result=[]
    for x,title in zip(listings,dst):
        den=receipt.den_ids[0] if n==1 else receipt.den_ids[src.index(title)]
        urls=tuple(dict.fromkeys(x.urls))[:3]
        if not urls or any(not _valid_url(u) for u in urls):
            raise ValueError('missing or invalid photo references')
        result.append(PhotoPlan(x.listing_id,den,urls))
    return tuple(result)
