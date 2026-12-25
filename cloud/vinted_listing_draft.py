"""Listing drafts from photos (FALKA CURE): the worker side.

Claude prepares the listing in chat (CURE analysis, English listing, Vinted
fields, price from HQ's own sales) and queues it only after Miki confirmed the
read-back. This worker then does exactly one write step per draft: it uploads
the photos from HQ's private bucket and creates a Vinted DRAFT. It never
publishes; Miki publishes in Vinted. A check step later reads the listing once
(read-only), links the DEN and stores the published text for comparison.
"""
from __future__ import annotations

import mimetypes
import os
from typing import Callable

from vinted_mcp import http as up_http

import vinted_relist
from vinted_relist import DRAFT, PHOTOS, Job, opened, read_listing

ALLOWED_FIELDS = frozenset({'title', 'description', 'price', 'currency', 'catalog_id', 'condition', 'brand_id', 'brand',
                            'size_id', 'color_ids', 'package_size_id', 'attributes', 'measurement_width',
                            'measurement_length', 'isbn'})
MAX_PHOTOS = 20


def clean_fields(fields: dict) -> dict:
    """The fields Miki confirmed, checked again before anything is sent (ValueError when not usable)."""
    if not isinstance(fields, dict):
        raise ValueError('Pola szkicu nie są obiektem.')
    extra = sorted(set(fields) - ALLOWED_FIELDS)
    if extra:
        raise ValueError(f'Niedozwolone pola: {", ".join(extra)}.')
    out = {k: v for k, v in fields.items() if v not in (None, '', [], {})}
    for key, label in (('title', 'tytułu'), ('description', 'opisu')):
        if not str(out.get(key) or '').strip():
            raise ValueError(f'Brak {label}.')
    try:
        out['price'] = float(out['price'])
    except (KeyError, TypeError, ValueError):
        raise ValueError('Brak ceny.') from None
    if out['price'] <= 0:
        raise ValueError('Brak ceny.')
    for key in ('catalog_id', 'condition', 'package_size_id', 'brand_id', 'size_id'):
        if key in out:
            out[key] = int(out[key])
    for key, label in (('catalog_id', 'kategorii'), ('condition', 'stanu'), ('package_size_id', 'rozmiaru paczki')):
        if not out.get(key):
            raise ValueError(f'Brak {label}.')
    if not out.get('brand_id') and not str(out.get('brand') or '').strip():
        raise ValueError('Brak marki.')
    if 'color_ids' in out:
        out['color_ids'] = [int(c) for c in out['color_ids']][:2]
    if 'attributes' in out:
        if not isinstance(out['attributes'], dict):
            raise ValueError('Atrybuty muszą być obiektem kod → lista ID.')
        out['attributes'] = {str(k): [int(i) for i in v] for k, v in out['attributes'].items()}
    out.setdefault('currency', 'PLN')
    return out


def download_photos(storage_get: Callable[[str], tuple[bytes, str]], keys: list[str], workdir: str) -> list[str]:
    if not keys or len(keys) > MAX_PHOTOS:
        raise ValueError('Szkic potrzebuje od 1 do 20 zdjęć.')
    local = []
    for n, key in enumerate(keys):
        data, ctype = storage_get(key)
        ext = mimetypes.guess_extension(ctype or '') or os.path.splitext(key)[1] or '.jpg'
        path = os.path.join(workdir, f'{n:02d}{".jpg" if ext in (".jpe", ".jpeg") else ext}')
        with open(path, 'wb') as f:
            f.write(data)
        local.append(path)
    return local


def run_create(client, guard, row: dict, *, save, storage_get, workdir: str) -> dict:
    job = Job(row, save)
    try:
        fields = clean_fields(row.get('fields') or {})
        local = download_photos(storage_get, list(row.get('photo_keys') or []), workdir)
    except Exception as exc:  # nothing sent to Vinted yet
        job.step('photos', False, type(exc).__name__)
        return job.end('FAILED', f'Szkic nie powstał: {str(exc)[:200] or type(exc).__name__}. Na Vinted nic nie zmieniono.')
    job.step('photos', note=f'{len(local)} zdjęć z HQ')
    try:
        with opened(guard, PHOTOS, DRAFT):
            r = client.publish(photo_paths=local, draft=True, **fields)
    except up_http.UnknownOutcomeError:
        job.step('draft', False, 'wynik nieznany')
        return job.end('NEEDS_CHECK', 'Nie wiadomo, czy szkic powstał (połączenie zerwane w trakcie). Sprawdź szkice w '
                                      'Vinted, zanim zlecisz ten szkic ponownie.')
    draft_id = ((r.data or {}).get('draft') or {}).get('id') if r.ok and isinstance(r.data, dict) else None
    if not draft_id:
        job.step('draft', False, r.error_reason)
        if (r.status or 0) >= 500:  # a server error does not prove nothing was saved
            return job.end('FAILED', f'Vinted odpowiedział błędem serwera ({r.status}) przy tworzeniu szkicu. Zwykle szkic '
                                     'wtedy nie powstaje, ale zajrzyj do szkiców w Vinted i usuń ewentualny duplikat, '
                                     'zanim zlecisz ten szkic ponownie.')
        return job.end('FAILED', f'Vinted nie utworzył szkicu ({r.error_reason or r.status}). Zdjęcia mogły zostać '
                                 'wgrane, ale bez szkicu nie są nigdzie widoczne.')
    job.step('draft', note=str(draft_id))
    return job.end('DRAFT_READY', None, draft_vinted_item_id=str(draft_id))


def published_text(item: dict) -> dict:
    return {'title': item.get('title'), 'description': item.get('description'), 'price': vinted_relist._amount(item.get('price')),
            'catalog_id': item.get('catalog_id'), 'brand_id': item.get('brand_id'), 'status_id': item.get('status_id'),
            'photo_count': len(item.get('photos') or [])}


def run_check(client, row: dict, *, save, rpc) -> dict:
    """One read of the draft: live -> link the DEN and keep the published text; otherwise keep waiting."""
    job = Job(row, save)
    draft = str(row['draft_vinted_item_id'])
    cur, r = read_listing(client, draft)
    if cur is None:
        job.step('check', False, 'Vinted nie ma już ogłoszenia o tym ID' if vinted_relist.is_gone(r) else (r.error_reason or f'HTTP {r.status}'))
        job.save()
        return {'state': 'DRAFT_READY', 'error': None}
    waiting = {'is_draft': 'to wciąż szkic', 'is_processing': 'w weryfikacji Vinted', 'is_hidden': 'ukryte', 'is_closed': 'zamknięte'}
    notes = [label for key, label in waiting.items() if cur.get(key) is True]
    if notes:
        job.step('check', False, ', '.join(notes))
        job.save()
        return {'state': 'DRAFT_READY', 'error': None}
    job.step('check', note='opublikowane')
    job.save()
    photos = cur.get('photos') or []
    photo = (photos[0].get('url') or photos[0].get('full_size_url')) if photos else None
    try:
        rpc('link_hq_listing_draft', {'p_draft_id': job.id, 'p_new_id': str(cur.get('id') or draft), 'p_title': cur.get('title'),
                                      'p_price': vinted_relist._amount(cur.get('price')), 'p_photo_url': photo,
                                      'p_published': published_text(cur)})
    except Exception as exc:
        job.step('link', False, type(exc).__name__)
        return job.end('NEEDS_CHECK', f'Ogłoszenie opublikowane ({draft}), ale HQ nie przypięło DEN: {str(exc)[:200]}',
                       new_vinted_item_id=draft)
    job.step('link')
    job.save()
    return {'state': 'DONE', 'error': None}
