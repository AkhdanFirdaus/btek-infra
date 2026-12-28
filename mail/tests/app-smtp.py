#!/usr/bin/env python3
"""Real application SMTP authentication/policy/rotation on an isolated DMS fixture."""
import base64
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import smtplib
import socket
import ssl
import sys
import time

import acceptance as a

a.RUNTIME = a.ROOT / 'mail/runtime/app-smtp'
a.PROJECT = 'btek-mail-app-smtp-test'
R = a.RUNTIME


def dms(*args):
    return a.compose('exec', '-T', 'mailserver', *args)


def credential(action, app=None, sender=None, output=None, allowed=True):
    args = ['python3', '-B', str(a.ROOT / 'mail/scripts/app-smtp.py'), '--config', str(R / 'operations.json'), action]
    if app: args += [app]
    if sender: args += ['--sender', sender]
    if output: args += ['--output', str(R / 'private' / output)]
    import subprocess
    result = subprocess.run(args, capture_output=True, text=True)
    (R / 'credential-command.log').write_text(result.stdout + result.stderr)
    a.require((result.returncode == 0) == allowed, 'Credential command unexpected result; inspect private log')
    if allowed:
        a.require('SMTP_PASS=' not in result.stdout + result.stderr, 'Credential leaked to logs')
    return result


def values(filename):
    path = R / 'private' / filename
    a.require(path.stat().st_mode & 0o077 == 0, 'Credential output not private')
    return dict(line.split('=', 1) for line in path.read_text().splitlines())


def connect(creds=None, port=12525, tls=True, password=None):
    client = smtplib.SMTP('mail.mail.test', port, timeout=10)
    client.ehlo()
    if tls:
        client.starttls(context=ssl.create_default_context(cafile=str(R / 'tls/ca.pem')))
        client.ehlo()
    if creds: client.login(creds['SMTP_USER'], password or creds['SMTP_PASS'])
    return client


def auth_denied(creds, password=None, port=12525):
    try:
        with connect(creds, password=password, port=port): pass
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPNotSupportedError): return
    except smtplib.SMTPException as error:
        a.require(str(error) == 'No suitable authentication method found.', 'Unexpected SMTP failure')
        return
    raise AssertionError('Unexpected password authentication success')


def send(creds, sender=None, header=None, extra='', body='Synthetic application message', expected=250):
    sender = sender or creds['SMTP_FROM']
    with connect(creds) as client:
        try:
            client.sendmail(sender, [a.EMAIL],
                f'From: {header or sender}\r\nTo: {a.EMAIL}\r\nSubject: App SMTP {secrets.token_hex(4)}\r\n'
                f'Message-ID: <app-fixture@mail.test>\r\n{extra}\r\n{body}\r\n')
            code = 250
        except (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError) as error:
            code = error.smtp_code if hasattr(error, 'smtp_code') else next(iter(error.recipients.values()))[0]
        a.require(code == expected if expected == 250 else code // 100 == expected // 100,
                  'Unexpected application SMTP acceptance/rejection')


def healthy():
    identity = a.compose('ps', '-q', 'mailserver')
    info = json.loads(a.run('docker', 'inspect', identity))[0]
    return info['State'].get('Health', {}).get('Status') == 'healthy'


def tests():
    a.setup()
    override = R / 'compose.yaml'
    override.write_text(override.read_text().replace('"127.0.0.1:11587:587"',
        '"127.0.0.1:11587:587"\n      - "127.0.0.1:12525:2525"'))
    (R / 'private').mkdir(mode=0o700)
    cfg = {'project': a.PROJECT, 'mail_domain': 'mail.test', 'env_file': str(R / 'mail.env'),
           'compose_files': [str(a.ROOT / 'mail/compose.yaml'), str(override)], 'state_directory': str(R / 'control')}
    (R / 'operations.json').write_text(json.dumps(cfg))
    (R / 'operations.json').chmod(0o600)
    a.start()
    a.wait_for('native mailserver health', healthy)
    dms('setup', 'config', 'dkim')
    a.compose('up', '-d', '--force-recreate', '--no-deps', 'mailserver')
    a.wait_for('DKIM configured mailserver', healthy)
    credential('create', 'docs', 'docs@mail.test', 'docs.env')
    credential('create', 'other', 'other@mail.test', 'other.env')
    docs, other = values('docs.env'), values('other.env')
    a.wait_for('application listener', lambda: socket.create_connection(('127.0.0.1', 12525), timeout=2).close() is None)
    with connect(tls=False) as client:
        a.require(not client.has_extn('auth'), 'AUTH advertised before TLS')
        a.require(client.mail(docs['SMTP_FROM'])[0] == 530, 'STARTTLS not required')
    with connect() as client:
        client.mail(docs['SMTP_FROM'])
        a.require(client.rcpt(a.EMAIL)[0] >= 500, 'Unauthenticated local relay accepted')
        client.rset()
        client.mail(docs['SMTP_FROM'])
        a.require(client.rcpt('external@outside.invalid')[0] >= 500, 'Unauthenticated external relay accepted')
    auth_denied(docs, 'wrong-password')
    auth_denied(docs, port=11587)
    with connect() as client:
        payload = other['SMTP_USER'] + '\x00' + docs['SMTP_USER'] + '\x00' + docs['SMTP_PASS']
        try: client.auth('PLAIN', lambda challenge=None: payload)
        except smtplib.SMTPAuthenticationError: pass
        else: raise AssertionError('SASL authorization identity impersonation accepted')
    a.record('Application SMTP requires TLS/auth; wrong passwords and webmail SMTP password login rejected')
    send(docs)
    send(other)
    a.wait_for('application mail delivered', lambda: bool(dms('doveadm', 'search', '-u', a.EMAIL, 'HEADER', 'Message-ID', '<app-fixture@mail.test>')))
    headers = dms('doveadm', 'fetch', '-u', a.EMAIL, 'hdr', 'HEADER', 'Message-ID', '<app-fixture@mail.test>')
    a.require('dkim-signature:' in headers.lower() and 'd=mail.test' in headers.lower(), 'Application mail missing DKIM signature')
    a.record('Two separate application identities authenticate and deliver local mail')
    info = json.loads(a.run('docker', 'inspect', a.compose('ps', '-q', 'mailserver')))[0]
    ip = info['NetworkSettings']['Networks'][a.PROJECT + '-apps']['IPAddress']
    image = info['Config']['Image']
    probe = '''import json,os,smtplib,ssl
c=smtplib.SMTP(os.environ['SMTP_HOST'],2525,timeout=5);c.ehlo()
c.starttls(context=ssl.create_default_context(cafile='/ca.pem'));c.ehlo()
c.login(os.environ['SMTP_USER'],os.environ['SMTP_PASS']);c.quit()
print('verified')'''
    a.require(a.run('docker', 'run', '--rm', '--network', a.PROJECT + '-apps', '--env-file', str(R / 'private/docs.env'),
        '--mount', f'type=bind,src={R / "tls/ca.pem"},dst=/ca.pem,readonly', '--entrypoint', 'python3', image, '-c', probe) == 'verified',
        'Docker app network cannot reach/authenticate SMTP')
    blocked = '''import socket,sys
try:socket.create_connection((sys.argv[1],2525),timeout=2)
except OSError:print('blocked')
else:raise SystemExit(1)'''
    a.require(a.run('docker', 'run', '--rm', '--network', a.PROJECT + '-proxy', '--entrypoint', 'python3', image,
        '-c', blocked, ip) == 'blocked', 'Unattached proxy client reached application SMTP')
    a.record('Application network client verifies TLS/auth; proxy-only client is isolated')
    source = Path(os.environ.get('BTEK_DOCS_DIR', str(a.ROOT.parent / 'btek-docs/btek-docs-app')))
    script = R / 'btek-docs-smtp.ts'
    script.write_text("import { createSmtpEmailTransport } from '/app/fixture-email/smtp-transport';\n"
        "try {const transport=createSmtpEmailTransport();"
        "const result=await transport.send({from:process.env.SMTP_FROM!,to:['pilot@mail.test'],"
        "subject:'Btek-docs application SMTP fixture',text:'Synthetic internal SMTP delivery',attachments:[]});"
        "if(!result.messageId)process.exit(1);console.log('sent');}"
        "catch{console.error('Btek-docs SMTP fixture failed');process.exit(1);}")
    script.chmod(0o644)
    a.require(a.run('docker', 'run', '--rm', '--network', a.PROJECT + '-apps', '--env-file', str(R / 'private/docs.env'),
        '-e', 'NODE_EXTRA_CA_CERTS=/fixture-ca.pem',
        '--mount', f'type=bind,src={R / "tls/ca.pem"},dst=/fixture-ca.pem,readonly',
        '--mount', f'type=bind,src={source / "src/modules/email/infrastructure"},dst=/app/fixture-email,readonly',
        '--mount', f'type=bind,src={(source / "node_modules/nodemailer").resolve()},dst=/app/node_modules/nodemailer,readonly',
        '--mount', f'type=bind,src={script},dst=/app/fixture-smtp.ts,readonly',
        '--workdir', '/app', '--entrypoint', 'bun', os.environ.get('BTEK_DOCS_IMAGE', 'btek-docs-app:local'),
        '/app/fixture-smtp.ts') == 'sent', 'Real btek-docs SMTP adapter failed')
    a.record('Actual btek-docs Nodemailer transport sends over application network with verified TLS')
    send(docs, sender=other['SMTP_FROM'], expected=553)
    send(docs, sender='unknown@mail.test', expected=553)
    send(docs, header=other['SMTP_FROM'], expected=550)
    send(docs, extra='From: other@mail.test\r\n', expected=550)
    send(docs, extra='Sender: other@mail.test\r\n', expected=550)
    with connect(docs) as client:
        code, _ = client.mail('')
        if code == 250: code, _ = client.rcpt(a.EMAIL)
        a.require(code >= 500, 'Application null sender accepted')
    a.record('Envelope/header spoof, duplicate From, Sender and null sender rejected')
    import imaplib
    connection = imaplib.IMAP4_SSL('mail.mail.test', 11993,
        ssl_context=ssl.create_default_context(cafile=str(R / 'tls/ca.pem')))
    try:
        try: connection.login(docs['SMTP_USER'], docs['SMTP_PASS'])
        except imaplib.IMAP4.error: pass
        else: raise AssertionError('Application password grants mailbox access')
    finally: connection.logout()
    a.web_login()
    a.record('Application password cannot access IMAP; Roundcube OAuth SSO still works')
    for dependency in ('rspamd', 'rspamd-redis'):
        dms('supervisorctl', 'stop', dependency)
        try:
            try: send(other, expected=450)
            except smtplib.SMTPResponseException as error:
                a.require(error.smtp_code // 100 == 4, 'Dependency failure was not temporary rejection')
        finally:
            dms('supervisorctl', 'start', dependency)
            a.wait_for('policy dependency health', lambda: dms('bash', '/run/btek-mail/healthcheck.sh') == '')
    a.record('Application mail fails closed on Rspamd/Redis outage')
    key = 'btek:submission:' + docs['SMTP_USER']
    used = int(dms('redis-cli', '--raw', 'ZCARD', key))
    a.require(used == 2, 'Limiter did not preserve per-application SASL identity')
    dms('redis-cli', 'EVAL', "for i=1,tonumber(ARGV[2]) do redis.call('ZADD',KEYS[1],ARGV[1],'fixture-'..i) end return 1",
        '1', key, str(int(time.time() * 1000000)), str(100 - used))
    send(docs, expected=450)
    send(other)
    a.compose('up', '-d', '--force-recreate', '--no-deps', 'mailserver')
    a.wait_for('application mailserver recreate', healthy)
    send(docs, expected=450)
    a.record('Per-application strict 100/60 limiter independent and persistent after recreate')
    credential('rotate', 'docs', output='docs-new.env')
    new = values('docs-new.env')
    auth_denied(docs)
    with connect(new): pass
    send(other)
    credential('revoke', 'docs')
    auth_denied(new)
    send(other)
    credential('create', 'duplicate', other['SMTP_FROM'], 'duplicate.env', allowed=False)
    credential('create', 'reserved', 'postmaster@mail.test', 'reserved.env', allowed=False)
    credential('revoke', 'other')
    auth_denied(other)
    a.require(dms('bash', '/run/btek-mail/healthcheck.sh') == '', 'Last credential revoke broke service health')
    a.record('Rotate/revoke affect only chosen application; sender collision rejected')
    production = json.loads(a.run('docker', 'compose', '--env-file', str(a.ROOT / 'mail/.env.example'),
        '-f', str(a.ROOT / 'mail/compose.yaml'), 'config', '--format', 'json'))
    a.require(production['networks']['app_smtp']['internal'], 'Application network is not internal')
    a.require([p['target'] for s in production['services'].values() for p in s.get('ports', [])] == [25], 'Application port published to host')
    a.require('app_smtp' not in production['services']['roundcube']['networks'], 'Roundcube joined application network')
    import subprocess
    compose_file = source / 'compose.production.yaml'
    environment = {'PATH': os.environ['PATH'], 'APP_IMAGE': os.environ.get('BTEK_DOCS_IMAGE', 'btek-docs-app:local')}
    for field in re.findall(r'\$\{([A-Z0-9_]+):\?', compose_file.read_text()):
        environment.setdefault(field, 'fixture')
    result = subprocess.run(['docker', 'compose', '--env-file', str(source / '.env.example'), '-f', str(compose_file),
        '-f', str(a.ROOT / 'mail/config/app-smtp/compose.btek-docs.example.yaml'), 'config', '--format', 'json'],
        env=environment, capture_output=True, text=True)
    a.require(result.returncode == 0, 'btek-docs network override does not render')
    client_networks = json.loads(result.stdout)['services']['app']['networks']
    a.require(set(client_networks) == {'default', 'proxy', 'app_smtp'}
        and client_networks['proxy']['aliases'] == ['btek-docs-app'], 'btek-docs existing networks/alias changed')
    a.record('Production application network is internal with no app SMTP host port')
    a.SUITE_COMPLETE = True


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:] == ['cleanup']:
        a.require(R.resolve() == a.ROOT / 'mail/runtime/app-smtp', 'Unexpected cleanup target')
        if (R / 'compose.yaml').exists(): a.compose('down', '--volumes', '--remove-orphans')
        if R.exists():
            image = json.loads(a.run('docker', 'compose', '--env-file', str(a.ROOT / 'mail/.env.example'),
                '-f', str(a.ROOT / 'mail/compose.yaml'), 'config', '--format', 'json'))['services']['mailserver']['image']
            a.run('docker', 'run', '--rm', '--network', 'none', '--mount', f'type=bind,src={R},dst=/cleanup',
                '--entrypoint', 'sh', image, '-c', 'chown -R "$1:$2" /cleanup', 'sh', str(os.getuid()), str(os.getgid()))
            shutil.rmtree(R)
        raise SystemExit(0)
    try:
        tests()
    finally:
        if (R / 'compose.yaml').exists():
            a.report()
            a.compose('stop')
