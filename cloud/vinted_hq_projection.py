"""Pure compatibility projection. NO writes to existing HQ tables.

Verified against current hq_listing_snapshots columns and legacy collector.
Exclusions must be provided from canonical HQ; missing observations are not
zero or evidence of sale. Compare in shadow before publication is enabled.
"""
from dataclasses import dataclass
from vinted_snapshot_contract import Snapshot
from vinted_photo_contract import _valid_url

@dataclass(frozen=True)
class Projection:
    rows: tuple[dict,...]
    exclusions: tuple[str,...]
    review: tuple[str,...]

def project_wardrobe(snapshot:Snapshot,excluded_ids:set[str],*,expected_seller:int)->Projection:
    if snapshot.seller_id!=expected_seller:raise ValueError('wrong seller scope')
    if not isinstance(excluded_ids,set) or any(not isinstance(x,str) or not x.isdigit() for x in excluded_ids):raise ValueError('invalid canonical exclusions')
    rows=[];excluded=[];review=[];seen=set()
    for item in snapshot.listings:
        key=str(item.id)
        if item.seller_id!=expected_seller or key in seen:raise ValueError('foreign or duplicate listing')
        seen.add(key)
        if key in excluded_ids:excluded.append(key);continue
        if item.visible is None:
            review.append(key);continue
        if item.visible is False:continue
        if item.status in {'hidden','draft','sold','under_review'}:
            review.append(key);continue
        if item.photo_url is not None and not _valid_url(item.photo_url):raise ValueError('invalid photo reference')
        rows.append({'vinted_item_id':key,'captured_at':snapshot.captured_at.isoformat(),'title':item.title,
                     'price_pln':format(item.price,'.2f'),'views':item.views,'favourites':item.favourites,
                     'visible':item.visible,'photo_url':item.photo_url,'condition_label':item.condition_label,
                     'source':'vinted_gateway_v2_shadow'})
    # No partial projection: unresolved visibility prevents publishing any rows.
    return Projection(tuple(rows) if not review else (),tuple(excluded),tuple(review))
