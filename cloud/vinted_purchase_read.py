"""Conservative verified-deal adapter, no listing HTML or browser.
Only explicit buyer, transaction and item identities may form a source photo plan.
Unknown schema or bundle evidence goes to review, never a positional mapping.
"""
from vinted_photo_contract import ListingPhotos,Receipt,_valid_url,stage_photo_plan
from vinted_read_adapter import ReadFailed

def _id(x):
    if type(x) is int and x>0:return str(x)
    if isinstance(x,str) and x.isascii() and x.isdigit() and int(x)>0:return str(int(x))
    raise ValueError('invalid identity')

def single_photo_plan(reply, receipt:Receipt, *, expected_buyer:int):
    if reply.status!=200:raise ReadFailed(reply.status,reply.retry_after)
    d=reply.body
    t=d.get('transaction') if isinstance(d,dict) else None
    if not isinstance(t,dict) or _id(t.get('id'))!=_id(receipt.transaction_id):raise ValueError('wrong transaction')
    buyer=t.get('buyer');identities=[x for x in (t.get('buyer_id'),buyer.get('id') if isinstance(buyer,dict) else None) if x is not None]
    if not identities or any(_id(x)!=_id(expected_buyer) for x in identities):raise ValueError('wrong or unverified buyer')
    ids=t.get('item_ids')
    if not isinstance(ids,list) or len(ids)!=1 or len(receipt.den_ids)!=1 or len(receipt.titles)!=1:raise ValueError('bundle requires independently verified evidence')
    item_id=_id(ids[0]);pic=t.get('item_photo');url=pic.get('full_size_url') if isinstance(pic,dict) else None
    if not _valid_url(url):raise ValueError('missing or invalid transaction photo')
    return stage_photo_plan(receipt,receipt.transaction_id,(item_id,),(ListingPhotos(item_id,receipt.titles[0],(url,)),))
