"""One authorized wardrobe GET. No database or publication, no retries.
A public wardrobe response does not prove authenticated account access.
"""
import json
import os
from vinted_authorized_web import configured_source
from vinted_read_adapter import ReadFailed, _integer, _listing


def probe(source, seller_id):
    report = {'http_status': None, 'schema_valid': False,
              'listing_scope_verified': False, 'authenticated_identity_verified': False,
              'complete_snapshot_verified': False, 'result': 'transport_error'}
    try:
        reply = source.page(seller_id, 1)
    except ReadFailed as exc:
        report['http_status'] = exc.status
        return report
    except (ValueError, UnicodeError):
        report['result'] = 'response_invalid'
        return report
    report['http_status'] = reply.status
    if reply.status != 200:
        report['result'] = {401:'authentication_required',403:'access_denied',429:'rate_limited'}.get(reply.status,'http_error')
        return report
    try:
        body = reply.body
        if not isinstance(body,dict) or not isinstance(body.get('pagination'),dict) or not isinstance(body.get('items'),list):
            raise ValueError('invalid envelope')
        p = body['pagination']
        pages = _integer(p.get('total_pages'),1)
        total = _integer(p.get('total_entries'))
        items = body['items']
        if pages > 100 or not len(items) <= min(96,total) or (not items and total) or (pages == 1 and len(items) != total):
            raise ValueError('inconsistent pagination')
        listings = [_listing(item,seller_id) for item in items]
        if len({item.id for item in listings}) != len(listings):
            raise ValueError('duplicate ids')
        if any(not item.price.is_finite() or item.price < 0 or item.currency != 'PLN' for item in listings):
            raise ValueError('invalid price')
    except (ValueError, TypeError, ArithmeticError):
        report['result'] = 'schema_or_scope_invalid'
        return report
    report.update(schema_valid=True, listing_scope_verified=bool(listings),result='wardrobe_page_read')
    return report


def main():
    try:
        seller_id = int(os.environ['VINTED_USER_ID'])
        if seller_id <= 0: raise ValueError('invalid seller scope')
        source = configured_source()
    except (KeyError, ValueError, PermissionError):
        print(json.dumps({'result':'configuration_required'}))
        return 2
    report = probe(source,seller_id)
    print(json.dumps(report,sort_keys=True))
    return 0 if report['result'] == 'wardrobe_page_read' else 1


if __name__ == '__main__':
    raise SystemExit(main())
