"""Conservative capability access policy; no transport or fallback.

Public describes a data category, NOT permission to issue automated requests.
A provider denial blocks all traffic until reviewed. A failed account request
is never converted into a public request. All writes remain disabled here;
the owner-confirmed relist (vinted_relist.py) is the only write HQ performs.
"""
from enum import Enum
from vinted_gateway_v2 import CAPABILITIES, Kind

class Access(str,Enum):
    LOCAL='local'
    PUBLIC='public'
    ACCOUNT='account'
    DISABLED='disabled'

PUBLIC=frozenset('search search_filters suggest list_categories suggest_category find_brand get_item similar_items get_seller seller_items'.split())

def scope(capability):
    kind=CAPABILITIES[capability]
    if kind is not Kind.READ:return Access.DISABLED
    if capability=='session_status':return Access.LOCAL
    if capability in PUBLIC:return Access.PUBLIC
    return Access.ACCOUNT

def permitted(capability, *, owner_verified, provider_denied, public_approved, account_approved, identity_verified):
    """Policy decision only; production also needs durable lease and DB gate."""
    lane=scope(capability)
    if owner_verified is not True or lane is Access.DISABLED:return False
    if lane is Access.LOCAL:return True
    if provider_denied is not False:return False
    if lane is Access.PUBLIC:return public_approved is True
    return account_approved is True and identity_verified is True
