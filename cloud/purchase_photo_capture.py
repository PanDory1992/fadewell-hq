"""Capture bought Vinted listing photos for Gmail-created HQ purchase jobs.

The Gmail receipt creates the DEN and the job. This worker uses the shared
Gateway account session only to resolve that receipt's transaction ID to
listing IDs. Without pending jobs it does not contact Vinted at all.
Every downloaded photo is retained even when a same-title bundle needs review.
"""

import html
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, timezone
from urllib.parse import urlparse

import requests


HQ_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
HQ_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
BUCKET = "hq-purchase-photos"
ORDER_API = "https://api.vinted.pl/escrow-orders/api/v2/current-user/escrow-orders"
SCRIPT_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:\\.|[^"\\])*")\]\)', re.S)
PRELOAD_RE = re.compile(r'<link\s+[^>]*rel="preload"[^>]*as="image"[^>]*href="([^"]+)"', re.I)


def normalized(value):
    text = unicodedata.normalize("NFKD", str(value or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def preloaded_orders(page):
    """Read only the server-provided order records, never arbitrary script code."""
    orders = []
    for match in SCRIPT_RE.finditer(page):
        chunk = json.loads(match.group(1))
        marker = '"preloadedOrders":'
        at = chunk.find(marker)
        if at < 0:
            continue
        payload, _ = json.JSONDecoder().raw_decode(chunk[at + len(marker):])
        orders.extend(payload.get("orders", []))
    return orders


def first_product_photos(page):
    urls = []
    for match in PRELOAD_RE.finditer(page):
        image = html.unescape(match.group(1))
        parsed = urlparse(image)
        if parsed.scheme != "https" or not re.fullmatch(r"images\d*\.vinted\.net", parsed.hostname or ""):
            if urls:
                break
            continue
        if image not in urls:
            urls.append(image)
        if len(urls) == 3:
            break
    return urls


def listing_title(page):
    match = re.search(r'<title[^>]*>(.*?)</title>', page, re.I | re.S)
    return html.unescape(re.sub(r"\s*\|\s*Vinted\s*$", "", match.group(1))).strip() if match else ""


class Hq:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"apikey": HQ_KEY, "Authorization": f"Bearer {HQ_KEY}"})

    def table(self, table, *, params=None, method="GET", payload=None, prefer=None):
        headers = {"Content-Type": "application/json"}
        if prefer:
            headers["Prefer"] = prefer
        response = self.session.request(method, f"{HQ_URL}/rest/v1/{table}", params=params, json=payload, headers=headers, timeout=30)
        response.raise_for_status()
        return response.json() if response.content else None

    def upload(self, path, body, mime):
        response = self.session.post(f"{HQ_URL}/storage/v1/object/{BUCKET}/{path}", data=body,
                                     headers={"Content-Type": mime, "x-upsert": "false"}, timeout=30)
        if response.status_code != 409:
            response.raise_for_status()


def matching_order(job, orders):
    matches = [row for row in orders if str(row.get("transaction_id") or row.get("transactionId")) == str(job["vinted_transaction_id"])]
    if len(matches) != 1:
        raise RuntimeError("Receipt transaction is not uniquely present in buyer order history")
    order = matches[0]
    amount = (order.get("price") or {}).get("amount")
    if amount is None or abs(float(amount) - float(job["paid_amount"])) > 0.02:
        raise RuntimeError("Receipt amount differs from buyer order")
    bought = datetime.fromisoformat(order["date"].replace("Z", "+00:00")).date()
    if abs((bought - date.fromisoformat(job["occurred_on"])).days) > 1:
        raise RuntimeError("Receipt date differs from buyer order")
    if not job["bundle_titles"] and normalized(order.get("title")) != normalized(job["receipt_title"]):
        raise RuntimeError("Receipt title differs from buyer order")
    return order


def unique_bundle_mapping(titles, den_ids, listing_titles):
    """Never use transaction.item_ids order as the DEN order."""
    result = {}
    source = [normalized(title) for title in titles]
    for listing_id, title in listing_titles.items():
        key = normalized(title)
        if key and source.count(key) == 1 and list(map(normalized, listing_titles.values())).count(key) == 1:
            result[listing_id] = den_ids[source.index(key)]
    return result


def update_job(hq, job, state, error=None):
    hq.table("hq_purchase_photo_ingest_jobs", params={"source_event_id": f"eq.{job['source_event_id']}"}, method="PATCH",
             payload={"state": state, "attempts": job["attempts"] + 1, "last_attempt_at": datetime.utcnow().isoformat() + "Z",
                      "last_error": error, "updated_at": datetime.utcnow().isoformat() + "Z"})


def queue_single_receipt_replay(hq, source_event_id):
    if not re.fullmatch(r"[0-9a-f]{16,32}", source_event_id):
        raise ValueError("Replay receipt ID is malformed")
    events = hq.table("hq_external_events", params={"select": "source_event_id,event_type,state,occurred_at,item_title,amount,vinted_transaction_id,matched_item_id",
                 "source": "eq.GMAIL_VINTED", "source_event_id": f"eq.{source_event_id}", "limit": "2"})
    if len(events) != 1:
        raise RuntimeError("Replay receipt is not uniquely present in HQ")
    event = events[0]
    if event["event_type"] != "PURCHASE_CONFIRMED" or event["state"] != "AUTO_APPLIED":
        raise RuntimeError("Replay receipt is not a confirmed single-item purchase")
    if not re.fullmatch(r"DEN-\d+", str(event.get("matched_item_id") or "")):
        raise RuntimeError("Replay receipt has no verified DEN item")
    if not event.get("vinted_transaction_id") or not event.get("item_title") or event.get("amount") is None:
        raise RuntimeError("Replay receipt has incomplete Vinted purchase evidence")
    hq.table("hq_purchase_photo_ingest_jobs?on_conflict=source_event_id", method="POST",
             prefer="resolution=ignore-duplicates", payload={"source_event_id": source_event_id,
             "vinted_transaction_id": str(event["vinted_transaction_id"]),
             "occurred_on": str(event["occurred_at"])[:10], "paid_amount": event["amount"],
             "receipt_title": event["item_title"], "bundle_titles": [],
             "den_item_ids": [event["matched_item_id"]]})


def process(hq, vinted, orders, job):
    order = matching_order(job, orders)
    transaction = vinted.transaction(order.get("conversation_id") or order.get("conversationId"))
    if str(transaction.get("id")) != str(job["vinted_transaction_id"]):
        raise RuntimeError("Conversation belongs to a different purchase transaction")
    ids = [str(value) for value in transaction.get("item_ids") or []]
    if not ids or any(not re.fullmatch(r"\d+", value) for value in ids) or len(ids) != len(job["den_item_ids"]):
        raise RuntimeError("Buyer transaction item count differs from Gmail purchase")
    listing_data = {}
    for listing_id in ids:
        title, photos = vinted.listing(listing_id)
        if not photos and len(ids) == 1:
            fallback = (transaction.get("item_photo") or {}).get("full_size_url")
            if fallback:
                photos = [fallback]
        listing_data[listing_id] = (title, photos)
    if len(ids) == 1:
        mapping = {ids[0]: job["den_item_ids"][0]}
    else:
        mapping = unique_bundle_mapping(job["bundle_titles"], job["den_item_ids"],
                                        {item_id: item[0] for item_id, item in listing_data.items()})
    linked = 0
    for listing_id, (title, photos) in listing_data.items():
        if not photos:
            continue
        paths = []
        for number, image_url in enumerate(photos[:3], 1):
            body, mime = vinted.photo(image_url)
            extension = {"image/webp": "webp", "image/jpeg": "jpg", "image/png": "png"}[mime]
            path = f"capture/{job['source_event_id']}/{listing_id}/{number}.{extension}"
            hq.upload(path, body, mime)
            paths.append(path)
        den_id = mapping.get(listing_id)
        hq.table("hq_purchase_photo_captures?on_conflict=source_event_id,source_listing_id", method="POST",
                 prefer="resolution=ignore-duplicates", payload={"source_event_id": job["source_event_id"],
                 "source_listing_id": listing_id, "source_listing_url": f"https://www.vinted.pl/items/{listing_id}",
                 "listing_title": title or None, "photo_paths": paths, "item_id": den_id})
        if den_id:
            existing = hq.table("hq_purchase_source_photos", params={"select": "source_listing_id", "item_id": f"eq.{den_id}"})
            if existing and str(existing[0]["source_listing_id"]) != listing_id:
                raise RuntimeError("DEN already has source photos from another listing")
            if not existing:
                hq.table("hq_purchase_source_photos?on_conflict=item_id", method="POST", prefer="resolution=ignore-duplicates",
                         payload={"item_id": den_id, "source_listing_id": listing_id,
                         "source_listing_url": f"https://www.vinted.pl/items/{listing_id}",
                         "photo_paths": paths, "capture_source": "GMAIL_VINTED_PURCHASE"})
            linked += 1
    if linked == len(ids):
        update_job(hq, job, "CAPTURED")
    else:
        update_job(hq, job, "NEEDS_REVIEW", f"Captured {sum(bool(x[1]) for x in listing_data.values())}/{len(ids)} listings; linked {linked}/{len(ids)} to DEN")
    return linked, len(ids)



def report_vinted_dependency_denial(error, jobs, phase):
    """Report a dependency failure without consuming individual purchase attempts."""
    status = error.response.status_code if error.response is not None else None
    if status not in (401, 403):
        return False
    oldest_age = "unknown"
    if not jobs:
        oldest_age = "n/a"
    else:
        try:
            oldest = datetime.fromisoformat(jobs[0]["created_at"].replace("Z", "+00:00"))
            if oldest.tzinfo is not None:
                oldest_age = str(max(0, int((datetime.now(timezone.utc) - oldest).total_seconds() // 60)))
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
    print(
        f"VINTED_ACCESS_DENIED: HTTP {status} during {phase}; "
        f"pending_batch_size={len(jobs)} (max 30); oldest_pending_age_minutes={oldest_age}. "
        "No purchase job was updated.",
        file=sys.stderr,
    )
    return True


def buyer_session():
    """The shared Gateway account session (figurophobia/vinted-mcp); the only path since 22.12.2026."""
    from purchase_photo_gateway import GatewayBuyer
    print("Vinted transport: gateway (figurophobia/vinted-mcp, shared account session)")
    return GatewayBuyer.from_env(force_refresh=os.environ.get("VINTED_FORCE_REFRESH") == "true")


def main():
    if not HQ_URL or not HQ_KEY:
        raise RuntimeError("HQ service credentials are not configured")
    hq = Hq()
    probe_transaction_id = os.environ.get("VINTED_PROBE_TRANSACTION_ID", "").strip()
    if probe_transaction_id:
        if not re.fullmatch(r"\d+", probe_transaction_id):
            raise ValueError("Probe transaction ID must be numeric")
        vinted = buyer_session()
        matches = [row for row in vinted.orders() if str(row.get("transaction_id") or row.get("transactionId")) == probe_transaction_id]
        if len(matches) != 1:
            raise RuntimeError("Probe transaction is not uniquely present in buyer order history")
        transaction = vinted.transaction(matches[0].get("conversation_id") or matches[0].get("conversationId"))
        if str(transaction.get("id")) != probe_transaction_id:
            raise RuntimeError("Probe conversation belongs to another transaction")
        ids = [str(value) for value in transaction.get("item_ids") or []]
        if not ids:
            raise RuntimeError("Probe transaction has no listing IDs")
        counts = []
        for listing_id in ids:
            _, urls = vinted.listing(listing_id)
            counts.append(len(urls))
        fallback = bool((transaction.get("item_photo") or {}).get("full_size_url"))
        print(f"Vinted buyer access confirmed: {len(ids)} listing(s), photo counts {counts}, transaction photo fallback {fallback}")
        if not fallback and not any(counts):
            print(f"Transaction keys (no values): {sorted(transaction)[:40]}")
            print(f"Listing page status: {getattr(vinted, 'last_listing_status', 'n/a')}; order row keys: {sorted(matches[0])[:40]}")
        return
    replay_receipt_id = os.environ.get("VINTED_REPLAY_RECEIPT_ID", "").strip()
    if replay_receipt_id:
        queue_single_receipt_replay(hq, replay_receipt_id)
    jobs = hq.table("hq_purchase_photo_ingest_jobs", params={"select": "*", "state": "eq.PENDING", "order": "created_at.asc", "limit": "30"})
    if not jobs:
        print("No pending purchase-photo jobs")
        return
    phase = "buyer session check"
    try:
        vinted = buyer_session()
        phase = "order listing"
        orders = vinted.orders()
    except requests.HTTPError as error:
        if report_vinted_dependency_denial(error, jobs, phase):
            raise SystemExit(1) from None
        raise
    failed = 0
    for job in jobs:
        try:
            linked, total = process(hq, vinted, orders, job)
            print(f"{job['source_event_id']}: captured and linked {linked}/{total}")
        except Exception as error:
            failed += 1
            message = str(error)[:300]
            state = "NEEDS_REVIEW" if job["attempts"] >= 2 else "PENDING"
            update_job(hq, job, state, message)
            print(f"{job['source_event_id']}: {state}: {message}", file=sys.stderr)
    if failed:
        raise RuntimeError(f"{failed} purchase-photo jobs could not be completed")


if __name__ == "__main__":
    main()
