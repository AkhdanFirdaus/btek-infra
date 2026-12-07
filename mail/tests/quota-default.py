#!/usr/bin/env python3
"""Exact default quota and preserved account override on a disposable DMS stack."""
import json
import os
import re
import shutil
import sys

import acceptance as a

a.RUNTIME = a.ROOT / 'mail/runtime/quota-default'
a.PROJECT = 'btek-mail-quota-default'


def dms(*args):
    return a.compose('exec', '-T', 'mailserver', *args)


def limit():
    value = dms('doveadm', 'quota', 'get', '-u', a.EMAIL)
    match = re.search(r'STORAGE\s+\d+\s+(\d+)\s', value)
    return int(match[1]) if match else None


def healthy():
    identity = a.compose('ps', '-a', '-q', 'mailserver')
    info = json.loads(a.run('docker', 'inspect', identity))[0]
    return info['State'].get('Health', {}).get('Status') == 'healthy'


def test():
    a.setup()
    a.start()
    a.wait_for('quota fixture health', healthy)
    a.require(dms('doveconf', '-h', 'quota_storage_size') == '1G', 'Default config is not 1G')
    a.require(limit() == 1048576, 'Fresh mailbox does not have exactly 1 GiB')
    a.imap_login(a.direct_tokens()['access_token']).logout()
    a.record('MAIL-19 exact default 1G / 1048576 KiB and fresh OAuth IMAP login')
    dms('doveadm', 'mailbox', 'create', '-u', a.EMAIL, 'QuotaKeep')
    dms('setup', 'quota', 'set', a.EMAIL, '2M')
    a.wait_for('explicit 2 MiB account quota', lambda: limit() == 2048)
    before = dms('sha256sum', '/tmp/docker-mailserver/postfix-accounts.cf')
    a.compose('up', '-d', '--force-recreate', '--no-deps', 'mailserver')
    a.wait_for('quota fixture recreated health', healthy)
    a.require(dms('doveconf', '-h', 'quota_storage_size') == '1G', 'Default changed after recreate')
    a.require(limit() == 2048, 'Explicit account override lost after recreate')
    a.require(dms('sha256sum', '/tmp/docker-mailserver/postfix-accounts.cf') == before, 'Account data changed')
    a.require('QuotaKeep' in dms('doveadm', 'mailbox', 'list', '-u', a.EMAIL), 'Mailbox folder lost')
    a.imap_login(a.direct_tokens()['access_token']).logout()
    a.record('MAIL-19 override 2M, account data, mailbox folder and OAuth preserved after recreate')


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:] == ['cleanup']:
        a.require(a.RUNTIME.resolve() == a.ROOT / 'mail/runtime/quota-default', 'Unexpected cleanup path')
        if (a.RUNTIME / 'compose.yaml').exists(): a.compose('down', '--volumes', '--remove-orphans')
        if a.RUNTIME.exists(): shutil.rmtree(a.RUNTIME)
    else:
        try:
            test()
            a.SUITE_COMPLETE = True
        finally:
            if (a.RUNTIME / 'compose.yaml').exists():
                a.report()
                a.compose('stop')
