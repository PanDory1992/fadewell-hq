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
