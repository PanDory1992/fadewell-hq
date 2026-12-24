"""Cloud-safe Vinted wardrobe snapshot -> Supabase. Read-only against Vinted."""
from __future__ import annotations

import html, json, os, re, time
from datetime import datetime, timezone
from pathlib import Path

import requests
from listing_resolver import best_match
from vinted_transport import vinted_session

ROOT = Path(__file__).resolve().parents[1]
SCOPE = json.loads((ROOT / "operational_scope.json").read_text(encoding="utf-8"))
USER_ID = int(os.environ.get("VINTED_USER_ID", "271911480"))
SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SERVICE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
COLLECTOR_MODE = os.environ.get("COLLECTOR_MODE", "manual").lower()
COLLECTOR_SOURCE = os.environ.get("COLLECTOR_SOURCE", "GITHUB_MANUAL")
DB_HEADERS = {"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}
ACTIVE_VINTED_IDS = []
_SESSION = None

def shared_session():
    """One Vinted session per collector run (one guard, one request budget)."""
    global _SESSION
    if _SESSION is None:
        _SESSION = vinted_session(budget=int(os.environ.get("HQ_VG2_BUDGET") or "30"))
    return _SESSION
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*", "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.7",
    "X-Requested-With": "XMLHttpRequest",
}

def amount(value):
    value = value.get("amount") if isinstance(value, dict) else value
    try: return float(str(value).replace(",", "."))
    except (TypeError, ValueError): return None

def condition_label(item):
    """Preserve Vinted's displayed condition verbatim when catalog supplies it."""
    value = item.get("status") or item.get("condition")
    if isinstance(value, dict):
        value = value.get("title") or value.get("name") or value.get("label")
    value = str(value or "").strip()
    return value or None

def _fetch_catalog_pass(session):
    endpoint = f"https://www.vinted.pl/api/v2/wardrobe/{USER_ID}/items"; page = 1; anchor = time.time(); total_pages = 1; total_entries = None; items = []
    while page <= total_pages:
        response = session.get(endpoint, params={"page": page, "per_page": 96, "time": anchor, "order": "newest_first"}, headers=HEADERS, timeout=30)
        response.raise_for_status(); payload = response.json(); batch = payload.get("items") or []
        if any(int(item.get("user_id") or (item.get("user") or {}).get("id") or 0) != USER_ID for item in batch): raise RuntimeError("Refusing mixed-seller Vinted response")
        pagination = payload.get("pagination") or {}
        advertised_pages = int(pagination.get("total_pages") or page)
        advertised_entries = pagination.get("total_entries")
        if advertised_pages < page:
            print(f"Vinted pagination shortened during pull at page {page}; accepting the collected partial catalog")
            break
        if advertised_entries is not None:
            advertised_entries = int(advertised_entries)
            total_entries = max(total_entries or 0, advertised_entries)
        if not batch and page < advertised_pages:
            print(f"Vinted pagination page {page}/{advertised_pages} was empty; accepting the collected partial catalog")
            break
        items.extend(batch); total_pages = advertised_pages; anchor = pagination.get("time") or anchor; page += 1
    unique = {int(item["id"]): item for item in items}
    return unique, total_entries

def fetch_items(session=None, max_passes=4):
    """Merge repeated catalog passes before deciding the pull is incomplete.

    Vinted can repeat one or more boundary listings on page 2 while still
    advertising the correct total. Starting the entire workflow again loses
    the useful IDs from the previous pass, so accumulate them inside one pull.
    A shorter Vinted response is a valid observation: publish every listing
    that was actually read instead of blocking the whole collector on an
    expected-count comparison with an earlier snapshot.
    """
    session = session or shared_session()
    session.get("https://www.vinted.pl", headers=HEADERS, timeout=30)
    combined = {}; advertised_total = None; pass_sizes = []
    for attempt in range(1, max_passes + 1):
        unique, total_entries = _fetch_catalog_pass(session)
        combined.update(unique); pass_sizes.append(len(unique))
        if total_entries is not None:
            advertised_total = max(advertised_total or 0, total_entries)
        if advertised_total is None or len(combined) >= advertised_total:
            if attempt > 1:
                print(f"Recovered complete Vinted catalog across {attempt} passes: {len(combined)} unique items")
            return combined.values()
        if attempt < max_passes:
            time.sleep(min(attempt * 2, 5))
    print(f"Vinted advertised {advertised_total}, returned {len(combined)} unique across {max_passes} passes ({pass_sizes}); accepting the partial snapshot")
    return combined.values()

def prior_snapshot_ids(vinted_ids):
    if not vinted_ids: return set()
    response = requests.get(f"{SUPABASE_URL}/rest/v1/hq_listing_snapshots", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}, params={"select":"vinted_item_id", "vinted_item_id":f"in.({','.join(vinted_ids)})", "order":"captured_at.desc", "limit":"250"}, timeout=60)
    response.raise_for_status()
    return {str(row["vinted_item_id"]) for row in response.json()}

def begin_collector_run():
    response = requests.post(
        f"{SUPABASE_URL}/rest/v1/rpc/begin_hq_collector_run",
        headers={**DB_HEADERS, "Content-Type": "application/json"},
        json={
            "p_source": COLLECTOR_SOURCE,
            # "retry" (the :32 re-run of a failed hourly read) collects only
            # when the last complete snapshot is older than 40 minutes.
            "p_stale_after_minutes": 40 if COLLECTOR_MODE == "retry" else 0,
            "p_force": COLLECTOR_MODE == "manual",
        }, timeout=60,
    )
    response.raise_for_status()
    return response.json()

def finish_collector_run(run_id, success, captured_at=None, item_count=None, error=None, detail=None):
    response = requests.post(
        f"{SUPABASE_URL}/rest/v1/rpc/finish_hq_collector_run",
        headers={**DB_HEADERS, "Content-Type": "application/json"},
        json={"p_run_id": run_id, "p_success": success, "p_captured_at": captured_at,
              "p_item_count": item_count, "p_error": error, "p_detail": detail or {}}, timeout=60,
    )
    response.raise_for_status()
    return response.json()

def eligible_unlisted_items():
    response = requests.get(f"{SUPABASE_URL}/rest/v1/hq_ledger_items", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}, params={"select":"item_id,name,manual_title,category,advantage,estimate_sale_price", "ledger_status":"eq.UNLISTED-BACKLOG", "vinted_item_id":"is.null", "limit":"1000"}, timeout=60)
    response.raise_for_status()
    return response.json()

def eligible_relist_items(active_vinted_ids):
    response = requests.get(f"{SUPABASE_URL}/rest/v1/hq_ledger_items", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}, params={"select":"item_id,name,manual_title,category,advantage,estimate_sale_price,vinted_item_id,live_title,storefront_hidden", "ledger_status":"eq.LISTED-BACKLOG", "vinted_item_id":"not.is.null", "storefront_hidden":"eq.false", "limit":"1000"}, timeout=60)
    response.raise_for_status()
    return [item for item in response.json() if str(item["vinted_item_id"]) not in active_vinted_ids]

def linked_listing_ids():
    response = requests.get(f"{SUPABASE_URL}/rest/v1/hq_ledger_items", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}, params={"select":"vinted_item_id", "ledger_status":"eq.LISTED-BACKLOG", "vinted_item_id":"not.is.null", "limit":"1000"}, timeout=60)
    response.raise_for_status()
    return {str(item["vinted_item_id"]) for item in response.json()}

def known_den_listing_ids():
    """Current and historical listing IDs that belong to a DEN identity."""
    ids = set()
    for table in ("hq_ledger_items", "hq_vinted_listing_lineage"):
        response = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=DB_HEADERS, params={"select": "vinted_item_id", "vinted_item_id": "not.is.null", "limit": "1000"}, timeout=60)
        response.raise_for_status()
        ids.update(str(row["vinted_item_id"]) for row in response.json())
    return ids

def rec_listing_ids():
    """Owner-classified personal listings are outside every DEN collector pass."""
    response = requests.get(f"{SUPABASE_URL}/rest/v1/hq_rec_vinted_items", headers=DB_HEADERS,
                            params={"select": "vinted_item_id", "limit": "1000"}, timeout=60)
    response.raise_for_status()
    return {str(row["vinted_item_id"]) for row in response.json()}


def listing_draft_claims():
    """Listings HQ created as drafts for a named DEN: HQ links those itself (never by title)."""
    try:
        response = requests.get(f"{SUPABASE_URL}/rest/v1/hq_listing_drafts", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"},
                                params={"select": "draft_vinted_item_id,item_id", "state": "in.(DRAFT_READY,NEEDS_CHECK)", "draft_vinted_item_id": "not.is.null", "limit": "1000"}, timeout=60)
        response.raise_for_status()
        rows = response.json()
    except requests.RequestException as error:
        print(f"Listing draft claims unavailable ({error}); skipping auto-links this cycle")
        return None
    return {str(row["draft_vinted_item_id"]): row.get("item_id") for row in rows}


def unresolved_live_listings(live_items, linked_ids):
    """Retry a safe relist match until an active listing is actually linked.

    A deployment or temporary resolver miss must not turn a real relist into a
    permanent manual task merely because its first observation is now history.
    """
    return [listing for listing in live_items if str(listing["id"]) not in linked_ids]

def fetch_new_listing_description(vinted_id):
    """Read public item-page metadata only for a just-discovered listing."""
    # The catalog snapshot is still useful when an individual item page is
    # blocked or temporarily unavailable. A missing description must therefore
    # lower matching evidence, never discard the whole observation cycle.
    try:
        session = shared_session()
        response = session.get(f"https://www.vinted.pl/items/{vinted_id}", headers={**HEADERS, "Accept":"text/html,application/xhtml+xml"}, timeout=30)
        response.raise_for_status()
        match = re.search(r'<meta name="description" content="([^"]*)"', response.text, re.I)
        return html.unescape(match.group(1)) if match else ""
    except requests.RequestException as error:
        print(f"Description unavailable for {vinted_id}; leaving it for manual review: {error}")
        return ""

def auto_link(match, listing):
    item = match["item"]; vinted_id = str(listing["id"]); external_key = f"auto-resolver-link-{vinted_id}"
    previous_title = item.get("manual_title") or item.get("name") or item.get("live_title") or item["item_id"]
    relist = bool(item.get("vinted_item_id") and str(item["vinted_item_id"]) != vinted_id)
    if relist:
        payload = {
            "item_id": item["item_id"], "old_vinted_item_id": str(item["vinted_item_id"]),
            "new_vinted_item_id": vinted_id, "observed_listing_ids": ACTIVE_VINTED_IDS,
            "occurred_on": datetime.now(timezone.utc).date().isoformat(), "amount": amount(listing.get("price")),
            "listing_url": f"https://www.vinted.pl/items/{vinted_id}", "live_title": listing.get("title"),
            "external_key": f"auto-relist-{item['vinted_item_id']}-{vinted_id}",
            "evidence": {"score": match["score"], "reasons": match["reasons"], "resolver": "conservative-v4", "previous_ledger_title": previous_title, "previous_vinted_title": item.get("live_title"), "new_vinted_title": listing.get("title")},
        }
        response = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/apply_hq_system_relist", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}", "Content-Type": "application/json"}, json={"p": payload}, timeout=60)
        response.raise_for_status()
        result = response.json() if callable(getattr(response, "json", None)) else {}
        if result.get("deferred"):
            print(f"Deferred relist {item['vinted_item_id']} -> {vinted_id} for {item['item_id']}: {result.get('reason', 'waiting for stable snapshots')}")
            return
        print(f"Auto-relisted {item['vinted_item_id']} -> {vinted_id} for {item['item_id']}")
        return
    payload = {"action_type":"LISTED", "item_id":item["item_id"], "occurred_on":datetime.now(timezone.utc).date().isoformat(), "amount":amount(listing.get("price")), "vinted_item_id":vinted_id, "listing_url":f"https://www.vinted.pl/items/{vinted_id}", "live_title":listing.get("title"), "note":f"SYSTEM auto-resolver: tytuł w Ledger przed Vinted: „{previous_title}” → „{listing.get('title') or 'brak tytułu'}”; score {match['score']}; {'; '.join(match['reasons'])}", "source":"SYSTEM", "external_key":external_key, "relist":False}
    response = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/apply_hq_ledger_action", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}", "Content-Type":"application/json"}, json={"p": payload}, timeout=60)
    response.raise_for_status()
    print(f"Auto-linked {vinted_id} -> {item['item_id']} ({match['score']}: {', '.join(match['reasons'])})")

def sync_live_listing_metadata(rows):
    """Refresh visible Vinted metadata without touching DEN identity or finances."""
    response = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/sync_hq_live_listing_metadata", headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}", "Content-Type": "application/json"}, json={"p": rows}, timeout=60)
    response.raise_for_status()
    print(f"Refreshed metadata for {response.json()} current live listing(s)")

def collector_items():
    """Owner-session read (real views/favourites); public read when unavailable."""
    from vinted_account_wardrobe import account_items_or_none
    items = account_items_or_none(USER_ID)
    return items if items is not None else fetch_items()

def main():
    global ACTIVE_VINTED_IDS
    lease = begin_collector_run()
    if not lease.get("accepted"):
        print(f"Collector skipped safely: {lease.get('reason')} ({lease})")
        return
    run_id = lease["run_id"]
    try:
        rec_ids = rec_listing_ids(); excluded = set(SCOPE["excluded_live_vinted_ids"]) | rec_ids; known_den_ids = known_den_listing_ids(); captured_at = datetime.now(timezone.utc).isoformat(); rows = []; live_items = []; excluded_active = []
        for item in collector_items():
            item_id = str(item["id"])
            if item_id in excluded:
                excluded_active.append({"vinted_item_id": item_id, "title": item.get("title") or None, "reason": "owner REC decision" if item_id in rec_ids else "manual scope exclusion"})
                continue
            live_items.append(item)
            photos = item.get("photos") or []; photo = item.get("photo") or (photos[0] if photos else {}); high = photo.get("high_resolution") or {}
            rows.append({"vinted_item_id": item_id, "captured_at": captured_at, "title": item.get("title"), "price_pln": amount(item.get("price")), "views": item.get("view_count") or 0, "favourites": item.get("favourite_count") or 0, "visible": bool(item.get("is_visible", True)), "photo_url": high.get("url") or photo.get("url"), "condition_label": condition_label(item), "source": "github_actions_vinted"})
        seen_before = prior_snapshot_ids([str(item["id"]) for item in live_items])
        response = requests.post(f"{SUPABASE_URL}/rest/v1/hq_listing_snapshots?on_conflict=vinted_item_id,captured_at", headers={**DB_HEADERS, "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"}, json=rows, timeout=60)
        response.raise_for_status(); print(f"Uploaded {len(rows)} DEN-scope Vinted snapshots at {captured_at}")
        sync_live_listing_metadata([{"vinted_item_id": row["vinted_item_id"], "title": row["title"], "price_pln": row["price_pln"], "photo_url": row["photo_url"]} for row in rows])
        active_vinted_ids = {str(listing["id"]) for listing in live_items}
        ACTIVE_VINTED_IDS = sorted(active_vinted_ids)
        candidates = eligible_unlisted_items() + eligible_relist_items(active_vinted_ids)
        new_listings = [listing for listing in live_items if str(listing["id"]) not in seen_before]
        resolver_listings = unresolved_live_listings(live_items, linked_listing_ids())
        draft_claims = listing_draft_claims()
        if draft_claims is None:
            resolver_listings = []
        else:
            resolver_listings = [listing for listing in resolver_listings if str(listing["id"]) not in draft_claims]
            claimed_dens = {item_id for item_id in draft_claims.values() if item_id}
            candidates = [item for item in candidates if item["item_id"] not in claimed_dens]
        description_limit = 5
        for listing in new_listings[:description_limit]:
            listing["description"] = fetch_new_listing_description(listing["id"])
        if len(new_listings) > description_limit:
            print(f"{len(new_listings) - description_limit} new listings were not page-read this cycle; title-only matching remains manual-review only.")
        for listing in resolver_listings:
            match = best_match(listing, candidates)
            if match and match["auto"]:
                auto_link(match, listing)
                candidates = [item for item in candidates if item["item_id"] != match["item"]["item_id"]]
            elif match:
                print(f"Suggestion only {listing['id']} -> {match['item']['item_id']} ({match['confidence']} {match['score']})")
        finish_collector_run(run_id, True, captured_at, len(rows), detail={"new_listings": len(new_listings), "excluded_active_listings": excluded_active, "excluded_den_listings": [listing for listing in excluded_active if listing["vinted_item_id"] in known_den_ids]})
    except Exception as error:
        try: finish_collector_run(run_id, False, error=str(error))
        except Exception as finish_error: print(f"Could not record collector failure: {finish_error}")
        raise

if __name__ == "__main__": main()
