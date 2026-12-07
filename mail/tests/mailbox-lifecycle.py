#!/usr/bin/env python3
"""MAIL-21/22/23 command rehearsal on disposable DMS/Keycloak accounts only."""

import os
import secrets
import shutil
import smtplib
import ssl
import sys

sys.dont_write_bytecode = True
import acceptance as a

a.RUNTIME = a.ROOT / 'mail/runtime/mailbox-lifecycle'
a.PROJECT = 'btek-mail-lifecycle'
OLD = a.EMAIL
NEW = 'renamed@mail.test'
ALIAS = 'team@mail.test'


def dms(*args):
    return a.compose('exec', '-T', 'mailserver', *args)


def recreate():
    a.compose('up', '-d', '--force-recreate', '--no-deps', 'mailserver')
    a.wait_for('DMS IMAPS after recreate', lambda: a.tls_port(11993))
    def smtp_ready():
        with smtplib.SMTP('mail.mail.test', 11587, timeout=3):
            return True
    a.wait_for('SMTP after recreate', smtp_ready)


def send(token, sender, recipient, subject, allowed=True, login=None):
    with smtplib.SMTP('mail.mail.test', 11587, timeout=15) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context(cafile=str(a.RUNTIME / 'tls/ca.pem')))
        smtp.ehlo()
        email = login or OLD
        smtp.auth('XOAUTH2', lambda challenge=None: f'user={email}\x01auth=Bearer {token}\x01\x01')
        try:
            smtp.sendmail(sender, [recipient], f'From: {sender}\r\nTo: {recipient}\r\nSubject: {subject}\r\n\r\nLifecycle test\r\n')
        except (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused) as error:
            a.require(not allowed, 'Unexpected SMTP rejection')
            codes = [error.smtp_code] if hasattr(error, 'smtp_code') else [v[0] for v in error.recipients.values()]
            a.require(all(500 <= code < 600 for code in codes), 'Expected permanent SMTP denial')
            return
        a.require(allowed, 'SMTP unexpectedly accepted restricted sender/recipient')


def message(user, subject):
    return bool(dms('doveadm', 'search', '-u', user, 'HEADER', 'Subject', subject))


def postfix_stopped():
    return 'STOPPED' in dms('sh', '-c', 'supervisorctl status postfix || test "$?" -eq 3')


def imap(token, email, allowed=True):
    previous = a.EMAIL
    try:
        a.EMAIL = email
        return a.imap_login(token, allowed=allowed)
    finally:
        a.EMAIL = previous


def checks():
    user = a.admin('GET', 'users', params={'username': 'pilot', 'exact': 'true'}).json()[0]['id']
    client = a.admin('GET', 'clients', params={'clientId': 'btek-roundcube'}).json()[0]['id']
    role = a.admin('GET', f'clients/{client}/roles/mail-user').json()
    role_path = f'users/{user}/role-mappings/clients/{client}'
    a.admin('DELETE', role_path, json=[role])
    before = a.direct_tokens()
    imap(before['access_token'], OLD, allowed=False)
    a.require('mail_access' not in a.claims(before['access_token']), 'Roleless user unexpectedly authorized')
    dms('setup', 'quota', 'set', OLD, '1G')
    a.wait_for('1 GiB quota propagated to Dovecot', lambda: '1048576' in dms('doveadm', 'quota', 'get', '-u', OLD), seconds=30)
    a.admin('POST', role_path, json=[role])
    token = a.direct_tokens()['access_token']
    imap(token, OLD).logout()
    subject = 'MAIL-21-' + secrets.token_hex(5)
    send(token, OLD, OLD, subject)
    a.wait_for('initial mailbox delivery', lambda: message(OLD, subject), seconds=30)
    a.record('MAIL-21 provisioned mailbox/quota plus verified Keycloak identity; role activates OAuth access')

    dms('setup', 'alias', 'add', ALIAS, OLD)
    a.wait_for('alias map update', lambda: dms('postmap', '-q', ALIAS, 'texthash:/etc/postfix/virtual') == OLD, seconds=30)
    token = a.direct_tokens()['access_token']
    alias_subject = 'MAIL-23-alias-' + secrets.token_hex(5)
    send(token, OLD, ALIAS, alias_subject)
    a.wait_for('alias delivery', lambda: message(OLD, alias_subject), seconds=30)
    send(a.direct_tokens()['access_token'], ALIAS, OLD, 'MAIL-23-send-as')
    a.record('MAIL-23 receiving alias resolves/delivers to canonical mailbox and also permits SMTP envelope send-as by default')
    a.admin('PUT', f'users/{user}', json={'email': ALIAS, 'emailVerified': True})
    alias_token = a.direct_tokens()['access_token']
    imap(alias_token, ALIAS).logout()
    a.record('MAIL-23 quota alias can authenticate with a matching OAuth email; alias email must never be assigned to another SSO identity')
    a.admin('PUT', f'users/{user}', json={'email': OLD, 'emailVerified': True})
    dms('setup', 'email', 'restrict', 'add', 'send', ALIAS)
    recreate()
    send(a.direct_tokens()['access_token'], ALIAS, OLD, 'MAIL-23-deny-alias', allowed=False)
    send(a.direct_tokens()['access_token'], OLD, ALIAS, 'MAIL-23-receive-only')
    a.record('MAIL-23 receive-only alias: restriction plus recreate denies alias envelope while canonical sender and alias delivery remain available')

    # Rehearse revocation without deleting any message or forwarding it elsewhere.
    token = a.direct_tokens()
    held = imap(token['access_token'], OLD)
    a.admin('DELETE', role_path, json=[role])
    a.admin('POST', f'users/{user}/logout')
    dms('setup', 'email', 'restrict', 'add', 'send', OLD)
    dms('doveadm', 'kick', OLD)
    a.wait_until(a.claims(token['access_token'])['exp'] + 1)
    recreate()
    imap(token['access_token'], OLD, allowed=False)
    imap(a.direct_tokens()['access_token'], OLD, allowed=False)
    held.shutdown()
    a.require(message(OLD, subject), 'Revocation lost mailbox data')
    a.record('MAIL-22 revoke role/sessions, expire JWT and terminate connections; original message retained without deletion/forwarding')

    # Address-change rehearsal: new empty mailbox, frozen SMTP, one-way copy, retain old files.
    dms('setup', 'email', 'add', NEW, secrets.token_urlsafe(24))
    dms('setup', 'quota', 'set', NEW, '1G')
    a.wait_for('new canonical userdb', lambda: bool(dms('doveadm', 'user', NEW)), seconds=30)
    dms('supervisorctl', 'stop', 'postfix')
    a.require(postfix_stopped(), 'Postfix did not stop')
    dms('doveadm', 'backup', '-u', OLD, 'maildir:/var/mail/mail.test/renamed')
    dms('doveadm', 'quota', 'recalc', '-u', NEW)
    a.require(message(NEW, subject), 'Mailbox copy did not preserve source message')
    dms('setup', 'email', 'del', '-n', OLD)
    a.wait_for('old account removal', lambda: OLD not in dms('setup', 'email', 'list'), seconds=30)
    a.require('1' == dms('sh', '-c', 'find /var/mail/mail.test/pilot -type f -path "*/cur/*" -o -path "*/new/*" | head -1 | wc -l'),
        'Keep-data account removal did not preserve old mailbox files')
    dms('setup', 'alias', 'add', OLD, NEW)
    dms('setup', 'alias', 'add', ALIAS, NEW)
    a.require(postfix_stopped(), 'SMTP resumed before address change finished')
    a.admin('PUT', f'users/{user}', json={'email': NEW, 'emailVerified': True})
    a.admin('POST', role_path, json=[role])
    dms('supervisorctl', 'start', 'postfix')
    a.wait_for('old address forwarding locally', lambda: dms('postmap', '-q', OLD, 'texthash:/etc/postfix/virtual') == NEW, seconds=30)
    renamed = a.direct_tokens()['access_token']
    imap(renamed, NEW).logout()
    imap(renamed, OLD, allowed=False)
    send(renamed, NEW, OLD, 'MAIL-23-after-change', login=NEW)
    a.wait_for('delivery after address change', lambda: message(NEW, 'MAIL-23-after-change'), seconds=30)
    a.record('MAIL-23 staged canonical change preserves messages/old files, keeps SSO user UUID, and routes approved old receiving alias to new mailbox')


if __name__ == '__main__':
    os.umask(0o077)
    action = sys.argv[1] if len(sys.argv) > 1 else 'run'
    if action == 'cleanup':
        a.require(a.RUNTIME.resolve() == a.ROOT / 'mail/runtime/mailbox-lifecycle', 'Unexpected cleanup path')
        if (a.RUNTIME / 'compose.yaml').exists():
            a.compose('down', '--volumes', '--remove-orphans')
        if a.RUNTIME.exists():
            shutil.rmtree(a.RUNTIME)
    elif action == 'run':
        a.require(not a.RUNTIME.exists(), 'Use cleanup before a fresh run')
        try:
            a.setup()
            a.start()
            checks()
            a.SUITE_COMPLETE = True
        except Exception as error:
            a.RESULTS.append({'check': 'MAIL-21/22/23 suite', 'status': 'FAIL', 'error_type': type(error).__name__})
            print('FAIL ' + (str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__), file=sys.stderr)
            sys.exit(1)
        finally:
            if a.RUNTIME.exists():
                a.report()
                if (a.RUNTIME / 'compose.yaml').exists():
                    a.compose('stop')
    else:
        raise SystemExit('Usage: mailbox-lifecycle.py [run|cleanup]')
