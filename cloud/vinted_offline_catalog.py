"""Pure offline catalogue lookup over supplied public observation records.
No network, no browser, no session. A result is NOT current marketplace state.
The caller must source observations from an authorized data source; this is not
an alternative ledger or persistent snapshot store.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

@dataclass(frozen=True)
class Observation:
    listing_id:int
    seller_id:int
    title:str
    price:Decimal
    currency:str
    observed_at:datetime
    def __post_init__(self):
        if any(type(x) is not int or x<=0 for x in (self.listing_id,self.seller_id)):
            raise ValueError('invalid identifier')
        if not isinstance(self.title,str) or not self.title.strip() or len(self.title)>1000:
            raise ValueError('invalid title')
        if not isinstance(self.price,Decimal) or not self.price.is_finite() or self.price<0 or self.currency!='PLN':
            raise ValueError('invalid observed price')
        if not isinstance(self.observed_at,datetime) or self.observed_at.utcoffset() is None:
            raise ValueError('source observation time required')

@dataclass(frozen=True)
class OfflineResult:
    records:tuple[Observation,...]
    mode:str='offline_observations'
    is_live:bool=False
    marketplace_complete:bool=False
    note:str='Cached records only; absence is not evidence of deletion or sale.'

class OfflineCatalog:
    def __init__(self,records):
        self.records=tuple(records)
        if any(not isinstance(x,Observation) for x in self.records):raise ValueError('observations required')
        if len({x.listing_id for x in self.records})!=len(self.records):raise ValueError('duplicate observations')
    def search(self,text='',*,max_price=None):
        if not isinstance(text,str) or len(text)>1000:raise ValueError('invalid query')
        if max_price is not None and (not isinstance(max_price,Decimal) or not max_price.is_finite() or max_price<0):raise ValueError('invalid price limit')
        return OfflineResult(tuple(x for x in self.records if text.casefold() in x.title.casefold() and (max_price is None or x.price<=max_price)))
    def get_item(self,listing_id):
        if type(listing_id) is not int or listing_id<=0:raise ValueError('invalid listing id')
        return OfflineResult(tuple(x for x in self.records if x.listing_id==listing_id))
    def seller_items(self,seller_id):
        if type(seller_id) is not int or seller_id<=0:raise ValueError('invalid seller id')
        return OfflineResult(tuple(x for x in self.records if x.seller_id==seller_id))

def from_hq_rows(rows,*,seller_id,owner_verified):
    """Read-model adapter for authorized HQ listing observations, no DB writes.

    Caller must supply the account-scoped visible rows via canonical HQ, not
    stale ledger snapshots. Preserve source observation timestamps verbatim.
    """
    if owner_verified is not True:raise PermissionError('HQ owner authorization required')
    if type(seller_id) is not int or seller_id<=0:raise ValueError('invalid account scope')
    out=[]
    for row in rows:
        if not isinstance(row,dict) or row.get('visible') is not True:raise ValueError('visible observation required')
        try:
            raw_id=row['vinted_item_id'];raw_price=row['price_pln'];raw_at=row['captured_at']
            if not isinstance(raw_id,str) or not raw_id.isascii() or not raw_id.isdigit() or not isinstance(raw_price,(str,int,Decimal)) or type(raw_price) is bool or not isinstance(raw_at,str):raise ValueError('invalid observation')
            out.append(Observation(int(raw_id),seller_id,row['title'],Decimal(raw_price),'PLN',datetime.fromisoformat(raw_at)))
        except (KeyError,ArithmeticError,TypeError,ValueError):raise ValueError('invalid HQ observation') from None
    return OfflineCatalog(out)
