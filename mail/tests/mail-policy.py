#!/usr/bin/env python3
"""MAIL-17/18/19: ingress, served TLS renewal and enforced mail policy, locally only."""

import concurrent.futures
import hashlib
import json
import os
import re
import secrets
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys

sys.dont_write_bytecode = True
import acceptance as a

a.RUNTIME = a.ROOT / 'mail/runtime/mail-policy'
a.PROJECT = 'btek-mail-policy'


def dms(*args):
    return a.compose('exec', '-T', 'mailserver', *args)


def redis(*args, stdin=None):
    return a.compose('exec', '-T', 'mailserver', 'redis-cli', '--raw', *args, stdin=stdin)


def setup():
    a.setup()
    realm_path = a.RUNTIME / 'realm/mail-poc.json'
    realm = json.loads(realm_path.read_text())
    realm['accessTokenLifespan'] = 600  # Only the fixture, so one token spans the saturation test.
    realm_path.write_text(json.dumps(realm))
    realm_path.chmod(0o644)
    caddy_path = a.RUNTIME / 'Caddyfile'
    caddy = caddy_path.read_text().split('https://webmail.mail.test:18443')[0]
    source = (a.ROOT / 'Caddyfile').read_text()
    web = source[source.index('{$WEBMAIL_PUBLIC_URL:'):]
    web = web.replace('{$WEBMAIL_PUBLIC_URL:https://webmail.bteklabs.com}', a.WEB)
    start = web.index('  tls {')
    end = web.index('  encode ', start)
    web = web[:start] + '  tls /tls/fullchain.pem /tls/privkey.pem\n  respond /probe "local authorization callback" 200\n' + web[end:]
    caddy_path.write_text(caddy + web)


def smtp_send(token, number, body=None):
    try:
        with smtplib.SMTP('mail.mail.test', 11587, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context(cafile=str(a.RUNTIME / 'tls/ca.pem')))
            smtp.ehlo()
            smtp.auth('XOAUTH2', lambda challenge=None: f'user={a.EMAIL}\x01auth=Bearer {token}\x01\x01')
            payload = (f'From: {a.EMAIL}\r\nTo: {a.EMAIL}\r\nSubject: Policy {number}\r\n'
                f'Message-ID: <{secrets.token_hex(12)}@mail.test>\r\n\r\n' + (body or f'Local policy rehearsal {number}.') + '\r\n')
            smtp.sendmail(a.EMAIL, [a.EMAIL], payload)
            return 250
    except smtplib.SMTPResponseException as error:
        return error.smtp_code


def imaps_fingerprint():
    context = ssl.create_default_context(cafile=str(a.RUNTIME / 'tls/ca.pem'))
    with socket.create_connection(('127.0.0.1', 11993), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname='mail.mail.test') as tls:
            return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()


def smtp_fingerprint():
    with smtplib.SMTP('mail.mail.test', 11587, timeout=15) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context(cafile=str(a.RUNTIME / 'tls/ca.pem')))
        return hashlib.sha256(smtp.sock.getpeercert(binary_form=True)).hexdigest()


def sender_policy():
    token = a.direct_tokens()['access_token']
    with smtplib.SMTP('mail.mail.test', 11587, timeout=15) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context(cafile=str(a.RUNTIME / 'tls/ca.pem')))
        smtp.ehlo()
        smtp.auth('XOAUTH2', lambda challenge=None: f'user={a.EMAIL}\x01auth=Bearer {token}\x01\x01')
        code, _ = smtp.mail('intruder@mail.test')
        if code == 250:
            code, _ = smtp.rcpt(a.EMAIL)
        a.require(code == 553, 'Authenticated user could submit as an unowned sender')
    a.record('MAIL-19 SMTP rejects unowned envelope sender for an authenticated account', smtp_code=code)


def checks():
    a.test_network()
    a.web_login()
    a.record('MAIL-17 production webmail Caddy block routes HTTPS through the real backend alias (local TLS adaptation only)')
    a.wait_for('all mail policy services ready', lambda: dms('bash', '/run/btek-mail/healthcheck.sh') == '')
    dms('rspamadm', 'configtest')
    a.require(dms('postconf', '-h', 'message_size_limit') == '26214400', 'Wrong SMTP message limit')
    a.require(dms('postconf', '-h', 'milter_default_action') == 'tempfail', 'Milter fails open')
    a.require('reject_authenticated_sender_login_mismatch' in dms('postconf', '-h', 'mua_sender_restrictions'), 'Anti-spoofing missing')
    a.require(redis('CONFIG', 'GET', 'appendonly').splitlines()[-1] == 'yes', 'Redis AOF disabled')
    a.require(redis('CONFIG', 'GET', 'appendfsync').splitlines()[-1] == 'always', 'Redis admission not durably synced')
    a.record('MAIL-19 Rspamd/Redis health, durable counters, 25 MiB message size and anti-spoofing configured')
    container = json.loads(a.run('docker', 'inspect', a.compose('ps', '-q', 'mailserver')))[0]
    host = container['HostConfig']
    a.require(host['Memory'] == 1073741824 and host['NanoCpus'] == 1000000000, 'DMS resource limits drifted')
    a.require(host['LogConfig']['Config'] == {'max-size': '10m', 'max-file': '3'}, 'Docker log rotation drifted')
    for path in ('/etc/logrotate.d/maillog', '/etc/logrotate.d/rspamd'):
        config = dms('cat', path)
        a.require('rotate 7' in config and 'daily' in config, 'Mail file log rotation drifted')
    a.compose('exec', '-T', 'roundcube', 'php', '-r',
        '$s=@fsockopen("mail.mail.test",11334,$e,$m,2); exit($s ? 1 : 0);')
    a.record('MAIL-19 resource/log limits verified and Rspamd controller unavailable from the mail network')
    sender_policy()

    script = (a.ROOT / 'mail/config/rspamd/sliding-window.lua').read_text()
    key = 'btek:policy-test:atomic'
    redis('DEL', key)
    def admission(index):
        return redis('EVAL', script, '1', key, str(index))
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        decisions = list(pool.map(admission, range(110)))
    a.require(decisions.count('1') == 100 and decisions.count('0') == 10, 'Concurrent Redis cap failed')
    a.require(redis('EVAL', script, '1', key, 'overflow') == '0', 'Full rolling window accepted another message')
    # Expire one member by its score, not by changing production limiter parameters.
    redis('ZADD', key, '1', '0')
    a.require(redis('EVAL', script, '1', key, 'after-expiry') == '1', 'Expired member did not release capacity')
    a.require(redis('EVAL', script, '1', key, 'still-full') == '0', 'Window did not refill precisely')
    a.record('MAIL-19 atomic rolling window admits exactly 100 concurrent events and releases only expired capacity')

    token = a.direct_tokens()['access_token']
    a.require(dms('doveconf', '-h', 'quota_storage_size') == '1G', 'Default quota is not exactly 1 GiB')
    a.require(bool(re.search(r'STORAGE\s+\d+\s+1048576\s', dms('doveadm', 'quota', 'get', '-u', a.EMAIL))),
              'Fresh mailbox default quota differs from 1 GiB')
    a.require(smtp_send(token, 'oversize', 'x' * (26214400 + 1)) == 552, 'Oversize SMTP message not rejected')
    dms('setup', 'quota', 'set', a.EMAIL, '1k')
    a.wait_for('small fixture quota', lambda: bool(re.search(r'STORAGE\s+\d+\s+1\s', dms('doveadm', 'quota', 'get', '-u', a.EMAIL))))
    connection = None
    def quota_imap_ready():
        nonlocal connection
        try:
            connection = a.imap_login(token)
            return True
        except AssertionError:
            return False  # changedetector's Dovecot reload can interrupt an in-flight auth handshake.
    try:
        a.wait_for('IMAP after quota reload', quota_imap_ready, seconds=30)
        result, detail = connection.append('INBOX', None, None, b'Subject: quota test\r\n\r\n' + b'x' * 4096)
        a.require(result == 'NO' and b'OVERQUOTA' in b' '.join(detail).upper(), 'IMAP append did not enforce quota')
    finally:
        if connection:
            connection.logout()
        dms('setup', 'quota', 'set', a.EMAIL, '1G')
    a.wait_for('restored fixture quota', lambda: '1048576' in dms('doveadm', 'quota', 'get', '-u', a.EMAIL))
    a.record('MAIL-19 SMTP rejects messages over 25 MiB and Dovecot enforces mailbox quota')
    gtube = 'XJS*C4JDBQADN1.NSBN3*2IDNEN*GTUBE-STANDARD-ANTI-UBE-TEST-EMAIL*C.34X'
    a.require(500 <= smtp_send(token, 'GTUBE', gtube) < 600, 'Rspamd did not reject the standard GTUBE test')
    a.record('MAIL-19 Rspamd rejects GTUBE spam on authenticated submission; ClamAV remains intentionally disabled')
    # Clear only this synthetic account's counter before testing the actual SMTP path.
    counter = 'btek:submission:' + a.EMAIL
    redis('DEL', counter)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda i: smtp_send(token, i), range(100)))
    a.require(codes == [250] * 100, 'Expected first 100 SMTP submissions to be admitted')
    a.require(400 <= smtp_send(token, 101) < 500, 'SMTP submission 101 did not get deferred')
    a.require(redis('ZCARD', counter) == '100', 'SMTP counter not keyed by authenticated account')
    a.record('MAIL-19 real SMTP OAuth accepts 100 submissions and temporarily rejects submission 101')
    a.compose('up', '-d', '--force-recreate', '--no-deps', 'mailserver')
    a.wait_for('policy health after recreate', lambda: bool(dms('bash', '/run/btek-mail/healthcheck.sh') == ''))
    a.require(redis('ZCARD', counter) == '100', 'Recreate lost rolling-window counter')
    a.require(400 <= smtp_send(token, 102) < 500, 'Recreate bypassed rolling limit')
    a.record('MAIL-19 limiter state survives DMS recreate')
    redis('DEL', counter)
    dms('supervisorctl', 'stop', 'rspamd-redis')
    try:
        a.require(400 <= smtp_send(token, 103) < 500, 'Redis outage failed open')
    finally:
        dms('supervisorctl', 'start', 'rspamd-redis')
    a.record('MAIL-19 Redis outage temporarily defers authenticated submission')
    dms('supervisorctl', 'stop', 'rspamd')
    try:
        a.require(400 <= smtp_send(token, 104) < 500, 'Rspamd outage failed open')
    finally:
        dms('supervisorctl', 'start', 'rspamd')
    a.wait_for('policy services recovered', lambda: dms('bash', '/run/btek-mail/healthcheck.sh') == '')
    a.record('MAIL-19 Rspamd outage fails closed through the Postfix milter')

    # New pair signed by the same trusted test CA; the real hook restarts only this fixture project.
    old = imaps_fingerprint()
    lineage = a.RUNTIME / 'renewal'
    lineage.mkdir()
    tls = a.RUNTIME / 'tls'
    a.run('openssl', 'req', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=mail.mail.test',
        '-keyout', str(lineage / 'privkey.pem'), '-out', str(lineage / 'request.csr'))
    a.run('openssl', 'x509', '-req', '-days', '3', '-in', str(lineage / 'request.csr'),
        '-CA', str(tls / 'ca.pem'), '-CAkey', str(tls / 'ca.key'), '-CAcreateserial',
        '-extfile', str(tls / 'extensions.cnf'), '-out', str(lineage / 'fullchain.pem'))
    # Preserve the original manual files as test evidence before the first managed install.
    (tls / 'fullchain.pem').rename(tls / 'original-cert.pem')
    (tls / 'privkey.pem').rename(tls / 'original-key.pem')
    env = {**os.environ, 'RENEWED_LINEAGE': str(lineage), 'SSL_CERT_FILE': str(tls / 'ca.pem'),
        'COMPOSE_PROJECT_NAME': a.PROJECT}
    hook = subprocess.run(['bash', str(a.ROOT / 'mail/scripts/install-certificate.sh'), str(tls),
        str(a.RUNTIME / 'mail.env'), 'mail.mail.test'], env=env, capture_output=True, text=True)
    (a.RUNTIME / 'certificate-hook.log').write_text(hook.stdout + hook.stderr)
    a.require(hook.returncode == 0, 'Certificate hook failed; inspect private log')
    a.wait_for('new served TLS certificate', lambda: imaps_fingerprint() != old)
    a.require(smtp_fingerprint() == imaps_fingerprint(), 'SMTP and IMAPS serve different certificate releases')
    a.record('MAIL-18 validated certificate hook atomically installs a new pair and restarts real DMS serving the new verified certificate')


if __name__ == '__main__':
    os.umask(0o077)
    action = sys.argv[1] if len(sys.argv) > 1 else 'run'
    if action == 'cleanup':
        a.require(a.RUNTIME.resolve() == a.ROOT / 'mail/runtime/mail-policy', 'Unexpected cleanup path')
        if (a.RUNTIME / 'compose.yaml').exists():
            a.compose('down', '--volumes', '--remove-orphans')
        if a.RUNTIME.exists():
            shutil.rmtree(a.RUNTIME)
    elif action == 'run':
        a.require(not a.RUNTIME.exists(), 'Use cleanup before a fresh run')
        try:
            setup()
            a.start()
            checks()
            a.SUITE_COMPLETE = True
        except Exception as error:
            a.RESULTS.append({'check': 'MAIL-17/18/19 suite', 'status': 'FAIL', 'error_type': type(error).__name__})
            print('FAIL ' + (str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__), file=sys.stderr)
            sys.exit(1)
        finally:
            if a.RUNTIME.exists():
                a.report()
                if (a.RUNTIME / 'compose.yaml').exists():
                    a.compose('stop')
    else:
        raise SystemExit('Usage: mail-policy.py [run|cleanup]')
