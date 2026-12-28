#!/usr/bin/env python3
"""Disposable MAIL-26–28 rehearsal; no remote repository or production changes."""
import json
import os
from pathlib import Path
import runpy
import secrets
import sys
import time
from datetime import datetime, timezone

import acceptance as a

a.RUNTIME = a.ROOT / 'mail/runtime/backup-restore'
a.PROJECT = 'btek-mail-backup-source'
R = a.RUNTIME
TARGET = 'btek-mail-restore-fixture'
module = runpy.run_path(str(a.ROOT / 'mail/scripts/mail-operations.py'))
Ops = module['MailOperations']
monitor = runpy.run_path(str(a.ROOT / 'mail/scripts/mail-monitor.py'))['collect']
source_compose = a.compose
results = []


def passed(name, **values):
    results.append({'check': name, 'status': 'PASS', **values})
    print('PASS ' + name, flush=True)
    module['write_json'](R / 'backup-results.json', results)


def denied(function):
    try:
        function()
    except ValueError:
        return
    raise AssertionError('Unsafe operation was accepted')


def healthy(compose):
    for service in ('mailserver', 'roundcube'):
        identity = compose('ps', '-a', '-q', service)
        info = json.loads(a.run('docker', 'inspect', identity))[0]
        if info['State'].get('Health', {}).get('Status') != 'healthy': return False
    return True


def php(code):
    return a.compose('exec', '-T', 'roundcube', 'php', stdin="<?php\n$db=new PDO('sqlite:'.glob('/var/roundcube/db/*.db')[0]);\n" + code)


def fingerprint():
    return a.compose('exec', '-T', 'mailserver', 'sh', '-c',
        'find /tmp/docker-mailserver/rspamd/dkim /tmp/docker-mailserver/opendkim/keys '
        '/run/dms-tls /etc/dovecot/keys -type f ! -name .install.lock -exec sha256sum {} \\; | sort')


def run():
    a.setup()
    a.start()
    a.wait_for('source health', lambda: healthy(source_compose))
    cfg = json.loads((a.ROOT / 'mail/operations.example.json').read_text())
    cfg.update(project=a.PROJECT, compose_files=[str(a.ROOT / 'mail/compose.yaml'), str(R / 'compose.yaml')],
        env_file=str(R / 'mail.env'), state_directory=str(R / 'control'), restore_parent=str(R / 'restores'),
        repository=str(R / 'repository'), password_file=str(R / 'restic-password'), key_custodian='fixture',
        alert_owner='fixture', alert_receiver='fixture-local-only', key_recovery_location='private disposable fixture',
        rto_seconds=300, max_backup_downtime_seconds=180,
        mail_domain='mail.test', mail_hostname='mail.mail.test', operations_mailbox=a.EMAIL,
        oidc_issuer=a.ISSUER, probe_host_ca_file=str(R / 'tls/ca.pem'), probe_container_ca_file='/run/dms-tls/ca.pem',
        disk_paths={'fixture': str(R)}, certificate_warn_days=1, certificate_critical_days=0)
    (R / 'restic-password').write_text(secrets.token_urlsafe(32))
    (R / 'restic-password').chmod(0o600)
    module['write_json'](R / 'operations.json', cfg)
    ops = Ops(str(R / 'operations.json'), True)
    for field in ('key_custodian', 'key_recovery_location', 'alert_owner', 'alert_receiver', 'rto_seconds', 'ssh_directory'):
        saved = ops.cfg[field]
        saved_repo = ops.cfg['repository']
        ops.cfg[field] = None if field == 'rto_seconds' else ''
        if field == 'ssh_directory': ops.cfg['repository'] = 'sftp:fixture@backup.invalid:/repository'
        denied(ops.repository)
        ops.cfg[field] = saved
        ops.cfg['repository'] = saved_repo
    passed('missing key custody/recovery location, alert owner/receiver, RTO or source SSH refuses activation')
    ops.init()
    passed('encrypted repository initialized locally with pinned Restic')
    ops.service_addresses(True)
    a.wait_for('service address health', lambda: healthy(source_compose))
    for address in ('postmaster@mail.test', 'abuse@mail.test'):
        a.require(ops.compose('exec', '-T', 'mailserver', 'postmap', '-q', address, 'texthash:/etc/postfix/virtual') == a.EMAIL,
                  'Service address does not map to canonical recipient')
    passed('postmaster and abuse receive-only maps provisioned')
    a.web_login()
    php("$q=$db->prepare('UPDATE users SET preferences=?');$q->execute([serialize(['language'=>'en_US'])]);\n"
        "$id=$db->query('SELECT user_id FROM users LIMIT 1')->fetchColumn();\n"
        "$q=$db->prepare('INSERT INTO contacts (user_id, changed, name, email) VALUES (?, datetime(\"now\"), ?, ?)');\n"
        "$q->execute([$id,'Backup Fixture','contact@mail.test']);")
    a.compose('exec', '-T', 'mailserver', 'setup', 'config', 'dkim')
    a.compose('exec', '-T', 'mailserver', 'redis-cli', 'SET', 'btek:restore:probe', 'fixture-redis-value')
    a.compose('exec', '-T', 'mailserver', 'python3', '-c',
        "import smtplib; s=smtplib.SMTP('127.0.0.1',25,timeout=10); s.ehlo(); assert s.mail('')[0]==250; assert s.rcpt('abuse@mail.test')[0]==250; assert s.rcpt('unknown-recipient@mail.test')[0]==550; s.quit()")
    passed('SMTP null envelope accepted for service alias; unknown RCPT rejected before DATA')
    a.compose('exec', '-T', 'mailserver', 'sh', '-c',
        "printf 'From: <>\nTo: postmaster@mail.test\nSubject: Backup fixture message\nMessage-ID: <backup-fixture@mail.test>\n\nSynthetic restore marker\n' | sendmail -f '<>' postmaster@mail.test")
    def delivered():
        return bool(a.compose('exec', '-T', 'mailserver', 'doveadm', 'search', '-u', a.EMAIL, 'HEADER', 'Message-ID', '<backup-fixture@mail.test>'))
    a.wait_for('null-envelope postmaster delivery', delivered, 45)
    expected_keys = fingerprint()
    apps = runpy.run_path(str(a.ROOT / 'mail/scripts/app-smtp.py'))
    apps['manage'](ops, 'create', 'recovery', 'recovery@mail.test', R / 'app-recovery.env')
    app_credential = dict(line.split('=', 1) for line in (R / 'app-recovery.env').read_text().splitlines())
    snapshot = ops.backup()['snapshot_id']
    a.wait_for('backup resumed source', lambda: healthy(source_compose))
    a.require(ops.backup(True)['skipped'] == 'not_due', '14-day due guard failed')
    passed('consistent mail/SQLite/config/key snapshot; source resumed; 14-day due guard')
    original = ops.restic
    def fail_backup(*args, **kwargs):
        if args[0] == 'backup': raise ValueError('Injected fixture failure')
        return original(*args, **kwargs)
    ops.restic = fail_backup
    denied(ops.backup)
    ops.restic = original
    a.wait_for('failed backup resumed source', lambda: healthy(source_compose))
    a.require(ops.status['status'] == 'failed' and ops.status['last_success']['id'] == snapshot, 'Last good snapshot lost')
    passed('failed snapshot resumes services and preserves last good backup')
    snapshot = ops.backup()['snapshot_id']
    a.wait_for('second backup resumed source', lambda: healthy(source_compose))
    original_password = (R / 'restic-password').read_text()
    (R / 'restic-password').write_text('wrong-fixture-password')
    denied(ops.snapshots)
    (R / 'restic-password').write_text(original_password)
    ops.restic('check', '--read-data')
    passed('wrong encryption password rejected; authenticated repository read-data check')
    leap = datetime(2024, 2, 29, tzinfo=timezone.utc)
    a.require(module['expires'](leap) == datetime(2026, 2, 28, tzinfo=timezone.utc), 'Calendar-year retention failed')
    for tag in (ops.project, 'foreign-project'):
        ops.restic('backup', '--time', '2020-01-01 00:00:00', '--tag', module['TAG'], '--tag', tag,
            '/retention-probe', mounts=[f'type=bind,src={R / "restic-password"},dst=/retention-probe,readonly'])
    expired = ops.retention()['expired_snapshot_ids']
    a.require(len(expired) == 1, 'Retention included foreign or current snapshots')
    ops.retention(True)
    all_snapshots = json.loads(ops.restic('snapshots'))
    a.require(any('foreign-project' in s.get('tags', []) for s in all_snapshots) and any(s['id'] == snapshot for s in all_snapshots), 'Retention deleted wrong data')
    passed('two calendar years per snapshot; old owned deleted, foreign/current retained')
    sample = monitor(ops)
    module['write_json'](R / 'monitor-baseline.json', sample)
    a.require(not any(c['level'] == 'critical' for c in sample['checks']), 'Healthy baseline monitor critical; inspect private monitor-baseline.json')
    ops.cfg['disk_critical_percent'] = 0
    a.require(any(c['check'] == 'disk_fixture' and c['level'] == 'critical' for c in monitor(ops)['checks']), 'Disk failure not detected')
    ops.cfg['disk_critical_percent'] = cfg['disk_critical_percent']
    saved_status = ops.status_file.read_text()
    stale = json.loads(saved_status)
    stale['last_success']['time'] = '2020-01-01T00:00:00+00:00'
    module['write_json'](ops.status_file, stale)
    a.require(any(c['detail'] == 'backup_stale' for c in monitor(ops)['checks']), 'Stale backup not detected')
    ops.status_file.write_text(saved_status)
    ops.cfg['oidc_issuer'] += '-missing'
    a.require(any(c['check'] == 'sso' and c['level'] == 'critical' for c in monitor(ops)['checks']), 'SSO failure not detected')
    ops.cfg['oidc_issuer'] = cfg['oidc_issuer']
    ops.cfg['certificate_warn_days'] = 14
    a.require(any(c['check'] == 'certificate' and c['level'] == 'warning' for c in monitor(ops)['checks']), 'Certificate expiry warning not detected')
    ops.cfg['certificate_warn_days'] = 1
    passed('monitor healthy baseline, disk, stale backup, unavailable SSO and certificate warning detected')
    recovery_start = time.monotonic()
    restored = ops.restore(snapshot, TARGET)
    denied(lambda: ops.restore(snapshot, TARGET))
    template = json.loads(Path(restored['compose_file']).read_text())
    a.require(all(n['internal'] for n in template['networks'].values()) and not any(s.get('ports') for s in template['services'].values()), 'Restore exposes source traffic')
    passed('verified restore creates new volumes; no published ports; internal networks; overwrite refused', file_restore_seconds=restored['file_restore_seconds'])
    # Lab ingress alone connects to the still-running disposable Keycloak.
    target = Path(restored['compose_file']).parent
    caddy = target / 'Caddyfile.fixture'
    caddy.write_text((R / 'Caddyfile').read_text().replace('btek-mail-roundcube', TARGET + '-roundcube'))
    caddy.chmod(0o644)
    extra = {'services': {'mailserver': {'ports': ['127.0.0.1:11993:993', '127.0.0.1:11587:587']},
        'ingress': {'image': 'caddy:2.11.7-alpine', 'ports': ['127.0.0.1:18443:18443'],
          'volumes': [str(caddy) + ':/etc/caddy/Caddyfile:ro', str(target / 'run/dms-tls') + ':/tls:ro'],
          'networks': {'proxy': {'aliases': ['sso.mail.test', 'webmail.mail.test']}, 'source_sso': {}}}},
        'networks': {'mail': {'internal': False}, 'proxy': {'internal': False},
                     'source_sso': {'name': a.PROJECT + '-proxy', 'external': True}}}
    module['write_json'](target / 'compose.fixture.json', extra)
    source_compose('stop', 'roundcube', 'mailserver', 'ingress')
    def target_compose(*args, stdin=None):
        return a.run('docker', 'compose', '-p', TARGET, '-f', restored['compose_file'], '-f', str(target / 'compose.fixture.json'), *args, stdin=stdin)
    a.compose = target_compose
    a.compose('up', '-d')
    a.wait_for('restored services healthy', lambda: healthy(target_compose))
    a.wait_for('restored ingress', lambda: a.request(a.session(), 'GET', a.WEB).status_code == 200)
    a.require(fingerprint() == expected_keys, 'DKIM/TLS/JWKS key material changed')
    a.require(a.compose('exec', '-T', 'mailserver', 'redis-cli', 'GET', 'btek:restore:probe') == 'fixture-redis-value', 'Redis state lost')
    a.require(bool(a.compose('exec', '-T', 'mailserver', 'doveadm', 'search', '-u', a.EMAIL, 'HEADER', 'Message-ID', '<backup-fixture@mail.test>')), 'Mailbox message lost')
    a.require(php("echo $db->query('SELECT preferences FROM users LIMIT 1')->fetchColumn();") == 'a:1:{s:8:"language";s:5:"en_US";}', 'Preference lost')
    a.require(php("echo $db->query(\"SELECT email FROM contacts WHERE name='Backup Fixture'\")->fetchColumn();") == 'contact@mail.test', 'Contact lost')
    for address in ('postmaster@mail.test', 'abuse@mail.test'):
        a.require(a.compose('exec', '-T', 'mailserver', 'postmap', '-q', address, 'texthash:/etc/postfix/virtual') == a.EMAIL, 'Alias lost')
    a.web_login()
    a.compose('exec', '-T', 'mailserver', 'python3', '-c',
        "import json,sys,smtplib,ssl;v=json.load(sys.stdin);s=smtplib.SMTP('mail.mail.test',2525,timeout=10);"
        "s.ehlo();s.starttls(context=ssl.create_default_context(cafile='/run/dms-tls/ca.pem'));s.ehlo();"
        "s.login(v['SMTP_USER'],v['SMTP_PASS']);s.quit()", stdin=json.dumps(app_credential))
    passed('restored application SASL database authenticates with original per-app credential')
    elapsed = time.monotonic() - recovery_start
    a.require(elapsed <= cfg['rto_seconds'], 'Fixture recovery exceeded its test RTO')
    passed('restored mailbox, aliases, SQLite contacts/preferences, DKIM/TLS/JWKS, Redis and fresh SSO login', recovery_seconds=elapsed, fixture_rto_seconds=cfg['rto_seconds'], fixture_rto_met=elapsed <= cfg['rto_seconds'])


def stop_target():
    target = R / 'restores' / TARGET
    if (target / 'compose.restore.json').exists():
        command = ['docker', 'compose', '-p', TARGET, '-f', str(target / 'compose.restore.json')]
        if (target / 'compose.fixture.json').exists(): command += ['-f', str(target / 'compose.fixture.json')]
        a.run(*command, 'stop')


def safety_checks():
    ops = Ops(str(R / 'operations.json'), True)
    before = {name: info['State']['Running'] for name, info in ops.source().items()}
    with ops.certificate_lock(ops.source()):
        denied(ops.backup)
    ops.backup()
    a.require({name: info['State']['Running'] for name, info in ops.source().items()} == before, 'Backup changed original service state')
    passed('TLS renewal lock rejects competing backup; original stopped/running state preserved')
    original_run = ops.run
    def bad_mount(command, **kwargs):
        value = original_run(command, **kwargs)
        if command[:2] == ['docker', 'inspect']:
            rows = json.loads(value)
            for mount in rows[0]['Mounts']:
                if mount['Destination'] == '/var/mail':
                    mount.update(Type='bind', Source=str(R / 'config'))
            return json.dumps(rows)
        return value
    ops.run = bad_mount
    denied(ops.source)
    ops.run = original_run
    passed('unexpected bind replacing named mail volume rejected before snapshot')
    ops.restic('backup', '--time', '2020-01-01 00:00:00', '--tag', module['TAG'], '--tag', module['PENDING'], '--tag', ops.project,
        '/pending-probe', mounts=[f'type=bind,src={R / "restic-password"},dst=/pending-probe,readonly'])
    pending = [s['id'] for s in ops.snapshots(True) if module['PENDING'] in s.get('tags', [])]
    a.require(len(pending) == 1 and not set(pending).intersection(s['id'] for s in ops.snapshots()), 'Incomplete snapshot available for restore')
    original_restic = ops.restic
    def fail_retention(*args, **kwargs):
        if args[0] == 'forget': raise ValueError('Injected retention failure')
        return original_restic(*args, **kwargs)
    ops.restic = fail_retention
    denied(lambda: ops.retention(True))
    a.require(any(c['check'] == 'retention' for c in monitor(ops)['checks']), 'Retention failure not monitored')
    ops.restic = original_restic
    ops.retention(True)
    original_snapshots = ops.snapshots
    ops.snapshots = lambda **_: [{'id': '0' * 64, 'time': '2999-01-01T00:00:00Z'}]
    denied(lambda: ops.retention(True))
    ops.snapshots = original_snapshots
    passed('pending snapshots excluded from restore; retention failure alerted; future timestamps reject deletion')


def cleanup():
    a.require(R.resolve() == a.ROOT / 'mail/runtime/backup-restore', 'Unexpected fixture cleanup path')
    stop_target()
    target = R / 'restores' / TARGET
    if (target / 'compose.restore.json').exists():
        a.run('docker', 'compose', '-p', TARGET, '-f', str(target / 'compose.restore.json'), '-f', str(target / 'compose.fixture.json'), 'down')
    if (R / 'compose.yaml').exists(): source_compose('down', '--volumes', '--remove-orphans')
    for suffix in module['VOLUMES'].values():
        name = TARGET + '-' + suffix
        if name in a.run('docker', 'volume', 'ls', '-q').splitlines():
            info = json.loads(a.run('docker', 'volume', 'inspect', name))[0]
            a.require(info.get('Labels', {}).get('btek.mail.restore') == TARGET, 'Refusing non-fixture volume')
            a.run('docker', 'volume', 'rm', name)
    if R.exists():
        # Restore preserves numeric root/DMS ownership; bound only to this verified private fixture directory.
        a.run('docker', 'run', '--rm', '--network', 'none', '--mount', f'type=bind,src={R},dst=/cleanup',
              '--entrypoint', 'sh', module['RESTIC'], '-c', 'chown -R "$1:$2" /cleanup', 'sh', str(os.getuid()), str(os.getgid()))
        import shutil
        shutil.rmtree(R)


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:] == ['cleanup']:
        cleanup()
        raise SystemExit(0)
    if sys.argv[1:] == ['safety']:
        results.extend(json.loads((R / 'backup-results.json').read_text()))
        safety_checks()
        raise SystemExit(0)
    try:
        run()
        safety_checks()
    finally:
        if R.exists():
            try: stop_target()
            except Exception: pass
            try: source_compose('stop')
            except Exception: pass
