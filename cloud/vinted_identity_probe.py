"""One fixed authorized account-identity GET; no database, no retries.

Only use a separately provisioned credential approved by the API provider.
A public listing response or an unverified token claim cannot identify the account.
"""
import json
import os
from vinted_authorized_web import configured_source
from vinted_read_adapter import ReadFailed


def verify(source, expected_id):
    report = {'http_status': None, 'authenticated_identity_verified': False,
              'result': 'transport_error'}
    if type(expected_id) is not int or expected_id <= 0:
        report['result'] = 'configuration_required'
        return report
    try:
        reply = source.identity()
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
    body = reply.body
    user = body.get('user') if isinstance(body,dict) else None
    if not isinstance(user,dict) or type(user.get('id')) is not int or user['id'] <= 0:
        report['result'] = 'identity_schema_invalid'
    elif user['id'] != expected_id:
        report['result'] = 'identity_mismatch'
    else:
        report.update(authenticated_identity_verified=True,result='identity_verified')
    return report


def main():
    try:
        expected_id = int(os.environ['VINTED_USER_ID'])
        source = configured_source()
    except (KeyError, ValueError, PermissionError):
        print(json.dumps({'result':'configuration_required'}))
        return 2
    report = verify(source,expected_id)
    print(json.dumps(report,sort_keys=True))
    return 0 if report['authenticated_identity_verified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
