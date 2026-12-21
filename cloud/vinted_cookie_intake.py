"""Owner-operated, no-browser identity diagnostic using an approved existing session.
No cookie harvesting, refresh, browser access, console echo, storage or retry.
The secret is supplied by the owner directly to a local interactive terminal.
"""
import argparse
import getpass
import json
from pathlib import Path
import sys
import warnings
from vinted_authorized_web import AuthorizedWardrobeSource,approved_cookie
from vinted_identity_probe import verify


def run(expected_id, read_secret, source_factory=AuthorizedWardrobeSource):
    if type(expected_id) is not int or expected_id<=0:return {'result':'configuration_required'}
    try:
        secret=read_secret()
        credential=approved_cookie(secret)
    except (ValueError,EOFError,KeyboardInterrupt,getpass.GetPassWarning):
        return {'result':'configuration_required_or_cancelled'}
    return verify(source_factory(credential),expected_id)


def read_secret():
    if not sys.stdin.isatty():raise ValueError('interactive terminal required')
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        return getpass.getpass('Authorized access cookie (hidden; no refresh cookie): ')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--expected-id',type=int,required=True)
    p.add_argument('--result-file',type=Path,required=True)
    args=p.parse_args()
    if args.expected_id<=0 or args.result_file.exists():
        print(json.dumps({'result':'configuration_required'}));return 2
    report=run(args.expected_id,read_secret)
    with args.result_file.open('x',encoding='utf-8') as f:json.dump(report,f,sort_keys=True)
    print(json.dumps(report,sort_keys=True))
    return 0 if report.get('authenticated_identity_verified') is True else 1

if __name__=='__main__':raise SystemExit(main())
