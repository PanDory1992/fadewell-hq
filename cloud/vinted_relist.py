"""One-click relist from HQ: the only write HQ performs on the Vinted account.

Jobs come from ``hq_vinted_relist_jobs``. The owner creates them through
owner-checked RPCs: preview first, then confirmation with limits.

* Preview (read only): reads the editable listing (``GET item_upload/items``)
  and stores what would be published.
* DRAFT mode (default): copies the photos to HQ's private bucket, creates a
  Vinted draft with the same fields and the current photos, and only then
  deletes the old listing. The owner replaces the photos and publishes the
  draft himself. ``finalize_hq_draft_relists`` links the DEN when the account
  read sees the draft active.
* PUBLISH mode: copies the photos, deletes the old listing, waits until it is
  gone, publishes the new one, and links the DEN at once.
* PUBLISH retry (``publish_only``): never deletes. It checks that the old
  listing is gone and that no copy was published already, then publishes from
  the HQ copy.

Each step opens exactly one kind of write in the Gateway guard (delete of this
one listing, photo upload, draft or listing creation). Writes are sent once.
A write that dies mid-flight is never repeated: the job goes to NEEDS_CHECK.
Logs show job ids and states only.
"""
from __future__ import annotations

import mimetypes
import os
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from vinted_mcp import http as up_http

PHOTOS = ('POST', '/api/v2/photos')
PUBLISH = ('POST', '/api/v2/item_upload/items')
DRAFT = ('POST', '/api/v2/item_upload/drafts')
RELIST_PACE_S = 4.0
GONE_WAIT_S = 180
GONE_POLL_S = 20
MAX_PHOTOS = 20


def delete_path(item_id: str) -> tuple[str, str]:
    return ('POST', f'/api/v2/items/{int(item_id)}/delete')


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def opened(guard, *writes):
    """Open exactly these writes for one step; read-only again afterwards."""
    guard.allowed_writes = frozenset(writes)
    try:
        yield
    finally:
        guard.allowed_writes = frozenset()


@contextmanager
def paced(seconds: float = RELIST_PACE_S):
    before = up_http.RATE_PACE
    up_http.RATE_PACE = max(before, seconds)
    try:
        yield
    finally:
        up_http.RATE_PACE = before


# --- listing content -------------------------------------------------------------


def _amount(value) -> Optional[float]:
    raw = value.get('amount') if isinstance(value, dict) else value
    try:
        return float(raw) if raw not in (None, '') else None
    except (TypeError, ValueError):
        return None


def fields_from_draft(cur: dict) -> dict:
    """Same fields as upstream relist, plus the measurements and currency upstream drops."""
    attrs = {a['code']: list(a.get('ids') or []) for a in cur.get('item_attributes') or [] if a.get('code')}
    condition = (attrs.pop('condition', [None]) or [None])[0] or cur.get('status_id')
    fields: dict[str, Any] = {
        'title': cur.get('title'),
        'description': cur.get('description'),
        'price': _amount(cur.get('price')),
        'currency': (cur.get('price') or {}).get('currency_code') if isinstance(cur.get('price'), dict) else cur.get('currency'),
        'catalog_id': cur.get('catalog_id'),
        'condition': condition,
        'brand_id': cur.get('brand_id'),
        'brand': (cur.get('brand_dto') or {}).get('title') or cur.get('brand_title'),
        'size_id': cur.get('size_id'),
        'color_ids': [c for c in (cur.get('color1_id'), cur.get('color2_id')) if c] or list(cur.get('color_ids') or []),
        'package_size_id': cur.get('package_size_id'),
        'attributes': attrs,
        'isbn': cur.get('isbn'),
        'measurement_width': cur.get('measurement_width'),
        'measurement_length': cur.get('measurement_length'),
    }
    out = {k: v for k, v in fields.items() if v not in (None, [], {}, '')}
    out['description'] = cur.get('description') or ''  # required by the upload form, may be empty
    return out


def photo_urls(cur: dict) -> list[str]:
    out = []
    for p in cur.get('photos') or []:
        url = p.get('full_size_url') or p.get('url')
        if url:
            out.append(url)
    return out[:MAX_PHOTOS]


def blockers(cur: dict) -> list[str]:
    out = []
    labels = {'is_reserved': 'zarezerwowane', 'is_hidden': 'ukryte', 'is_closed': 'zamknięte', 'is_draft': 'szkic',
              'is_processing': 'w weryfikacji'}
    for key, label in labels.items():
        if cur.get(key) is True:
            out.append(f'Ogłoszenie jest {label}.')
    alert = cur.get('item_alert')
    alert_type = cur.get('item_alert_type') or (alert.get('item_alert_type') if isinstance(alert, dict) else alert if isinstance(alert, str) else None)
    if alert_type:
        out.append(f'Vinted ma uwagę do ogłoszenia ({alert_type}).')
    fields = fields_from_draft(cur)
    for key, label in (('title', 'tytułu'), ('price', 'ceny'), ('catalog_id', 'kategorii'), ('condition', 'stanu')):
        if key not in fields:
            out.append(f'Brak {label} w danych ogłoszenia.')
    if not photo_urls(cur):
        out.append('Brak zdjęć w danych ogłoszenia.')
    return out


def preview_payload(cur: dict) -> dict:
    fields = fields_from_draft(cur)
    urls = photo_urls(cur)
    return {
        'title': fields.get('title'), 'price': fields.get('price'), 'currency': fields.get('currency'),
        'description': fields.get('description'), 'brand': fields.get('brand'),
        'measurement_width': fields.get('measurement_width'), 'measurement_length': fields.get('measurement_length'),
        'photo_urls': urls, 'photo_count': len(urls), 'fields': fields, 'blockers': blockers(cur),
        'source_keys': sorted(cur.keys())[:80],
    }


def read_listing(client, item_id: str):
    r = client.item_draft(int(item_id))
    if not r.ok:
        return None, r
    return (r.data or {}).get('item') or {}, r


def is_gone(response) -> bool:
    if response.ok:
        return False
    data = response.data if isinstance(response.data, dict) else {}
    return response.status == 404 or data.get('code') == 104 or data.get('message_code') == 'not_found'


# --- job runner -------------------------------------------------------------------


class Job:
    """One job's state as it is written back to HQ."""

    def __init__(self, row: dict, save: Callable[[str, dict], None]):
        self.row = row
        self.id = row['id']
        self.steps = list(row.get('steps') or [])
        self._save = save

    def step(self, name: str, ok: bool = True, note: str = '') -> None:
        self.steps.append({'at': now_iso(), 'step': name, 'ok': ok, **({'note': note[:300]} if note else {})})

    def save(self, **patch) -> None:
        patch['steps'] = self.steps
        self.row.update(patch)
        self._save(self.id, patch)

    def end(self, state: str, error: Optional[str] = None, **patch) -> dict:
        self.save(state=state, error=error, finished_at=now_iso(), **patch)
        return {'state': state, 'error': error}


class Photos:
    """Photo copies: Vinted CDN -> local files -> HQ private bucket (and back)."""

    def __init__(self, storage_get, storage_put, fetch, workdir: str):
        self.storage_get, self.storage_put, self.fetch, self.workdir = storage_get, storage_put, fetch, workdir

    def _write(self, n: int, data: bytes, ctype: str) -> str:
        ext = mimetypes.guess_extension(ctype or '') or '.jpg'
        path = os.path.join(self.workdir, f'{n:02d}{".jpg" if ext in (".jpe", ".jpeg") else ext}')
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def from_vinted(self, job_id: str, urls: list[str]) -> tuple[list[str], list[str]]:
        local, stored = [], []
        for n, url in enumerate(urls[:MAX_PHOTOS]):
            parts = urlsplit(url)
            host = parts.hostname or ''
            if parts.scheme != 'https' or not (host.endswith('.vinted.net') or host.endswith('.vinted.pl')):
                raise ValueError(f'Nieoczekiwany adres zdjęcia ({host}).')
            data, ctype = self.fetch(url)
            path = self._write(n, data, ctype)
            key = f'{job_id}/backup/{os.path.basename(path)}'
            self.storage_put(key, data, ctype or 'image/jpeg')
            local.append(path)
            stored.append(key)
        return local, stored

    def from_hq(self, keys: list[str]) -> list[str]:
        local = []
        for n, key in enumerate(keys[:MAX_PHOTOS]):
            data, ctype = self.storage_get(key)
            local.append(self._write(n, data, ctype or mimetypes.guess_type(key)[0] or 'image/jpeg'))
        return local


def run_preview(client, row: dict, save) -> dict:
    job = Job(row, save)
    cur, r = read_listing(client, row['old_vinted_item_id'])
    if cur is None:
        job.step('read', False, r.error_reason)
        return job.end('PREVIEW_FAILED', f'Nie da się odczytać ogłoszenia ({r.error_reason or r.status}). '
                                         'Ogłoszenie w weryfikacji nie może być relistowane, dopóki weryfikacja trwa.')
    preview = preview_payload(cur)
    job.step('read')
    if preview['blockers']:
        return job.end('PREVIEW_FAILED', ' '.join(preview['blockers']), preview=preview, preview_at=now_iso())
    job.save(state='PREVIEW_READY', error=None, preview=preview, preview_at=now_iso())
    return {'state': 'PREVIEW_READY', 'error': None}


def _wait_gone(client, item_id: str, sleep) -> bool:
    deadline = time.monotonic() + GONE_WAIT_S
    while True:
        r = client.item_draft(int(item_id))
        if is_gone(r):
            return True
        if time.monotonic() >= deadline:
            return False
        sleep(GONE_POLL_S)


def _find_published_copy(client, title: str, old_id: str) -> Optional[dict]:
    """A listing with the same title already on the account (a publish whose answer was lost)."""
    me = client.my_id()
    for page in (1, 2, 3):
        r = client.user_items(me, page=page, per_page=96)
        items = (r.data or {}).get('items') or [] if r.ok else []
        for it in items:
            if str(it.get('id')) != str(old_id) and it.get('title') == title and not it.get('is_draft'):
                return it
        if len(items) < 96:
            break
    return None


def run_execute(client, guard, row: dict, *, save, rpc, photos: Photos, sleep=time.sleep) -> dict:
    job = Job(row, save)
    old = str(row['old_vinted_item_id'])
    mode = row.get('mode') or 'DRAFT'
    removed = row.get('deleted_at') is not None
    try:
        with paced():
            if row.get('publish_only'):
                return _publish_retry(client, guard, job, old, rpc, photos, sleep)

            cur, r = read_listing(client, old)
            if cur is None:
                job.step('read', False, r.error_reason)
                return job.end('FAILED', f'Nie da się odczytać ogłoszenia ({r.error_reason or r.status}); nic nie zmieniono.')
            problems = blockers(cur)
            if problems:
                job.step('read', False, ' '.join(problems))
                return job.end('FAILED', ' '.join(problems) + ' Nic nie zmieniono.')
            fields = fields_from_draft(cur)
            job.step('read')

            if mode == 'PUBLISH' and row.get('photo_source') == 'NEW':
                keys = list(row.get('photo_paths') or [])
                local = photos.from_hq(keys)
            else:
                local, keys = photos.from_vinted(job.id, photo_urls(cur))
            job.save(backup={'fields': fields, 'photo_paths': keys, 'saved_at': now_iso(), 'old_vinted_item_id': old})
            job.step('backup', note=f'{len(keys)} zdjęć')

            if mode == 'DRAFT':
                return _draft_flow(client, guard, job, old, fields, local, sleep)

            try:
                with opened(guard, delete_path(old)):
                    d = client.delete_item(int(old))
            except up_http.UnknownOutcomeError:
                job.step('delete', False, 'wynik nieznany')
                return job.end('NEEDS_CHECK', 'Nie wiadomo, czy Vinted usunął ogłoszenie (połączenie zerwane w trakcie). '
                                              'Sprawdź je w Vinted; „Sprawdź i opublikuj” najpierw upewni się, że zniknęło.')
            if not d.ok:
                job.step('delete', False, d.error_reason)
                return job.end('FAILED', f'Vinted odmówił usunięcia ({d.error_reason}); nic nie zmieniono.')
            removed = True
            job.step('delete')
            job.save(deleted_at=now_iso())
            if not _wait_gone(client, old, sleep):
                job.step('wait_gone', False)
                return job.end('NEEDS_CHECK', 'Ogłoszenie usunięte, ale po 3 minutach Vinted nadal je pokazuje. '
                                              'Nic nie opublikowano; użyj „Sprawdź i opublikuj” za kilka minut.')
            job.step('wait_gone')
            return _publish(client, guard, job, fields, local, rpc)
    except Exception as exc:  # GatewayStop, network, storage: never retried here
        job.step('error', False, type(exc).__name__)
        state = 'NEEDS_CHECK' if removed or job.row.get('draft_vinted_item_id') else 'FAILED'
        tail = ' Stare ogłoszenie mogło już zostać usunięte — sprawdź Vinted.' if state == 'NEEDS_CHECK' else ' Nic nie zmieniono.'
        return job.end(state, f'Relist przerwany: {str(exc)[:300] or type(exc).__name__}.{tail}')


def _draft_flow(client, guard, job: Job, old: str, fields: dict, local: list[str], sleep) -> dict:
    try:
        with opened(guard, PHOTOS, DRAFT):
            r = client.publish(photo_paths=local, draft=True, **fields)
    except up_http.UnknownOutcomeError:
        job.step('draft', False, 'wynik nieznany')
        return job.end('NEEDS_CHECK', 'Nie wiadomo, czy szkic powstał (połączenie zerwane w trakcie). Stare ogłoszenie '
                                      'jest nietknięte. Sprawdź szkice w Vinted, zanim zlecisz relist ponownie.')
    draft_id = ((r.data or {}).get('draft') or {}).get('id') if r.ok and isinstance(r.data, dict) else None
    if not draft_id:
        job.step('draft', False, r.error_reason)
        if (r.status or 0) >= 500:  # a server error does not prove nothing was saved
            return job.end('FAILED', f'Vinted odpowiedział błędem serwera ({r.status}) przy tworzeniu szkicu. Stare ogłoszenie '
                                     'jest nietknięte. Zwykle szkic wtedy nie powstaje, ale zajrzyj do szkiców w Vinted i '
                                     'usuń ewentualny duplikat, zanim zlecisz relist ponownie.')
        return job.end('FAILED', f'Vinted nie utworzył szkicu ({r.error_reason or r.status}). Stare ogłoszenie jest nietknięte.')
    job.step('draft', note=str(draft_id))
    job.save(draft_vinted_item_id=str(draft_id))

    warning = None
    try:
        with opened(guard, delete_path(old)):
            d = client.delete_item(int(old))
        if d.ok:
            job.step('delete')
            job.save(deleted_at=now_iso())
            if _wait_gone(client, old, sleep):
                job.step('wait_gone')
            else:
                job.step('wait_gone', False)
                warning = 'Stare ogłoszenie usunięte, ale Vinted jeszcze je pokazywał. Upewnij się, że zniknęło, zanim opublikujesz szkic.'
        else:
            job.step('delete', False, d.error_reason)
            warning = (f'Szkic gotowy, ale Vinted nie usunął starego ogłoszenia ({d.error_reason}). Usuń je ręcznie, '
                       'zanim opublikujesz szkic — inaczej Vinted uzna szkic za duplikat.')
    except up_http.UnknownOutcomeError:
        job.step('delete', False, 'wynik nieznany')
        warning = ('Szkic gotowy, ale nie wiadomo, czy stare ogłoszenie zostało usunięte. Sprawdź je i usuń ręcznie, '
                   'jeśli nadal jest, zanim opublikujesz szkic.')
    return job.end('DRAFT_READY', warning)


def _publish(client, guard, job: Job, fields: dict, local: list[str], rpc) -> dict:
    try:
        with opened(guard, PHOTOS, PUBLISH):
            r = client.publish(photo_paths=local, **fields)
    except up_http.UnknownOutcomeError:
        job.step('publish', False, 'wynik nieznany')
        return job.end('NEEDS_CHECK', 'Nie wiadomo, czy nowe ogłoszenie zostało opublikowane (połączenie zerwane w trakcie). '
                                      '„Sprawdź i opublikuj” najpierw poszuka go na koncie.')
    item = ((r.data or {}).get('item') or {}) if r.ok and isinstance(r.data, dict) else {}
    if not item.get('id'):
        job.step('publish', False, r.error_reason)
        return job.end('FAILED', f'Stare ogłoszenie usunięte, ale Vinted nie opublikował nowego ({r.error_reason or r.status}). '
                                 'Dane i zdjęcia są w HQ — użyj „Sprawdź i opublikuj”.')
    job.step('publish', note=str(item['id']))
    return _link(job, item, rpc)


def _link(job: Job, item: dict, rpc) -> dict:
    new_id = str(item['id'])
    photos = item.get('photos') or []
    photo = (photos[0].get('url') or photos[0].get('full_size_url')) if photos else None
    try:
        rpc('link_hq_owner_relist', {'p_job_id': job.id, 'p_new_id': new_id, 'p_title': item.get('title'),
                                     'p_price': _amount(item.get('price')), 'p_photo_url': photo})
    except Exception as exc:
        job.step('link', False, type(exc).__name__)
        return job.end('NEEDS_CHECK', f'Nowe ogłoszenie opublikowane ({new_id}), ale HQ nie przeniosło DEN: {str(exc)[:200]}',
                       new_vinted_item_id=new_id)
    job.step('link')
    job.save()
    return {'state': 'DONE', 'error': None}


def run_draft_check(client, row: dict, *, save, rpc) -> dict:
    """The owner says the draft is published: one read of that listing (read-only).

    Live -> link the DEN now. Still a draft, hidden, closed or under review -> leave
    the job waiting (the account read keeps watching it). Gone -> leave it to the
    draft follow-up, which never guesses which listing it became.
    """
    job = Job(row, save)
    draft = str(row['draft_vinted_item_id'])
    cur, r = read_listing(client, draft)
    if cur is None:
        job.step('check', False, 'Vinted nie ma już ogłoszenia o tym ID' if is_gone(r) else (r.error_reason or f'HTTP {r.status}'))
        job.save()
        return {'state': 'DRAFT_READY', 'error': None}
    waiting = {'is_draft': 'to wciąż szkic', 'is_processing': 'w weryfikacji Vinted', 'is_hidden': 'ukryte',
               'is_closed': 'zamknięte'}
    notes = [label for key, label in waiting.items() if cur.get(key) is True]
    if notes:
        job.step('check', False, ', '.join(notes))
        job.save()
        return {'state': 'DRAFT_READY', 'error': None}
    job.step('check', note='opublikowane')
    item = {**cur, 'id': cur.get('id') or draft}
    return _link(job, item, rpc)


def _publish_retry(client, guard, job: Job, old: str, rpc, photos: Photos, sleep) -> dict:
    backup = job.row.get('backup') or {}
    fields = backup.get('fields') or {}
    r = client.item_draft(int(old))
    if not is_gone(r):
        job.step('check_old', False)
        return job.end('FAILED', 'Stare ogłoszenie nadal jest na Vinted — nic nie opublikowano. Jeśli ma zostać, anuluj to zlecenie.')
    job.step('check_old')
    copy = _find_published_copy(client, fields.get('title') or '', old)
    if copy:
        job.step('found_copy', note=str(copy.get('id')))
        return _link(job, copy, rpc)
    local = photos.from_hq(list(backup.get('photo_paths') or []))
    return _publish(client, guard, job, fields, local, rpc)


def new_workdir() -> str:
    return tempfile.mkdtemp(prefix='hq-relist-')
