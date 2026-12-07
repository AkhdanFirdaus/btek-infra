#!/usr/bin/env python3
"""Read-only mail probes and textfile metrics; never sends notifications itself."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import runpy
import ssl
import time
from urllib.request import Request, build_opener, ProxyHandler, HTTPSHandler

module = runpy.run_path(str(Path(__file__).with_name('mail-operations.py')))
MailOperations = module['MailOperations']


def collect(ops):
    cfg = ops.cfg
    checks = []
    metrics = {}
    sampled = time.time()

    def metric(name, value, label=''):
        metrics['btek_mail_' + name + label] = value

    def mark(name, level, detail):
        checks.append({'check': name, 'level': level, 'detail': detail})

    def probe(name, function):
        try:
            function()
        except Exception:
            mark(name, 'critical', 'probe_failed; inspect private host logs')

    status = json.loads(ops.status_file.read_text()) if ops.status_file.exists() else {}
    maintenance = status.get('status') == 'running' and sampled - module['date'](status['attempt_started']).timestamp() < cfg['max_backup_downtime_seconds'] + 2 * cfg.get('command_timeout_seconds', 120)

    def services():
        for service, info in ops.source().items():
            healthy = info['State']['Running'] and info['State'].get('Health', {}).get('Status') == 'healthy'
            metric('service_up', int(healthy), '{service="' + service + '"}')
            if not healthy:
                mark(service, 'warning' if maintenance or info['State'].get('Health', {}).get('Status') == 'starting' else 'critical',
                     'backup_maintenance' if maintenance else 'not_healthy')
    probe('services', services)

    def addresses():
        plan = ops.service_addresses()
        if plan['service_aliases_to_add']: mark('service_addresses', 'critical', 'required_alias_missing')
    if not maintenance: probe('service_addresses', addresses)

    def queue():
        output = ops.compose('exec', '-T', 'mailserver', 'postqueue', '-j')
        rows = [json.loads(line) for line in output.splitlines() if line]
        age = max([max(0, sampled - row['arrival_time']) for row in rows], default=0)
        metric('queue_messages', len(rows)); metric('queue_oldest_seconds', age)
        if len(rows) >= cfg['queue_critical_count'] or age >= cfg['queue_critical_age_seconds']:
            mark('queue', 'critical', 'queue_threshold')
        elif len(rows) >= cfg['queue_warn_count'] or age >= cfg['queue_warn_age_seconds']:
            mark('queue', 'warning', 'queue_threshold')
    if not maintenance: probe('queue', queue)

    def certificate():
        command = ['exec', '-T']
        if cfg.get('probe_container_ca_file'):
            command += ['-e', 'SSL_CERT_FILE=' + cfg['probe_container_ca_file']]
        command += ['mailserver', 'bash', '-o', 'pipefail', '-c',
            'timeout 6 openssl s_client -connect 127.0.0.1:993 -servername "$1" -verify_hostname "$1" -verify_return_error </dev/null 2>/dev/null | openssl x509 -noout -enddate',
            'sh', cfg['mail_hostname']]
        value = ops.compose(*command).removeprefix('notAfter=')
        expiry = datetime.strptime(value, '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc).timestamp()
        remaining = expiry - sampled
        metric('certificate_remaining_seconds', remaining)
        if remaining <= cfg['certificate_critical_days'] * 86400: mark('certificate', 'critical', 'expires_soon')
        elif remaining <= cfg['certificate_warn_days'] * 86400: mark('certificate', 'warning', 'expires_soon')
    if not maintenance: probe('certificate', certificate)

    def issuer():
        url = cfg['oidc_issuer'].rstrip('/')
        if not url.startswith('https://'): raise ValueError('HTTPS required')
        context = ssl.create_default_context(cafile=cfg.get('probe_host_ca_file') or None)
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
        with opener.open(Request(url + '/.well-known/openid-configuration'), timeout=5) as response:
            valid = response.status == 200 and json.load(response).get('issuer') == url
        metric('sso_up', int(valid))
        if not valid: mark('sso', 'critical', 'issuer_mismatch')
    probe('sso', issuer)

    def spam():
        value = json.loads(ops.compose('exec', '-T', 'mailserver', 'curl', '--fail', '--silent', '--max-time', '5', 'http://127.0.0.1:11334/stat'))
        metric('rspamd_scanned_total', value['scanned'])
        metric('rspamd_rejected_total', value.get('actions', {}).get('reject', 0))
        metric('rspamd_deferred_total', value.get('actions', {}).get('soft reject', 0))
    if not maintenance: probe('rspamd', spam)

    def logs():
        text = ops.compose('logs', '--no-color', '--since', '5m', '--tail', '5000', 'mailserver')
        failures = sum(bool(re.search(r'auth failed|authentication fail|oauth2 failed|sasl.*fail', line, re.I)) for line in text.splitlines())
        metric('auth_failure_log_lines_5m', failures)
        metric('smtp_rejection_log_lines_5m', sum('reject:' in line.lower() for line in text.splitlines()))
        if failures >= cfg['auth_failure_warn_count']: mark('auth_logs', 'warning', 'failure_log_threshold')
    probe('auth_logs', logs)

    for label, path in cfg['disk_paths'].items():
        def disk():
            if not re.fullmatch(r'[a-zA-Z0-9_]+', label): raise ValueError('Bad disk label')
            usage = os.statvfs(path)
            percent = 100 * (1 - usage.f_bavail / usage.f_blocks)
            metric('disk_used_percent', percent, '{filesystem="' + label + '"}')
            if percent >= cfg['disk_critical_percent']: mark('disk_' + label, 'critical', 'disk_threshold')
            elif percent >= cfg['disk_warn_percent']: mark('disk_' + label, 'warning', 'disk_threshold')
        probe('disk_' + label, disk)

    last = status.get('last_success')
    age = sampled - module['date'](last['time']).timestamp() if last else -1
    metric('backup_age_seconds', age)
    metric('backup_failed', int(status.get('status') == 'failed'))
    if not last: mark('backup', 'critical', 'no_successful_backup')
    elif age < 0: mark('backup', 'critical', 'future_timestamp')
    elif age >= cfg['backup_critical_age_seconds']: mark('backup', 'critical', 'backup_stale')
    elif age >= cfg['backup_warn_age_seconds']: mark('backup', 'warning', 'backup_due')
    if status.get('status') == 'failed': mark('backup_job', 'critical', 'last_attempt_failed')
    if status.get('status') == 'running' and not maintenance: mark('backup_job', 'critical', 'stale_maintenance')
    if not cfg.get('alert_owner'): mark('alert_owner', 'critical', 'operator_not_configured')
    if not cfg.get('alert_receiver'): mark('alert_receiver', 'critical', 'receiver_not_configured')
    def retention():
        path = ops.state / 'retention-status.json'
        value = json.loads(path.read_text()) if path.exists() else {}
        age = sampled - module['date'](value['time']).timestamp() if value else -1
        metric('retention_age_seconds', age)
        if value.get('status') != 'ok' or age < 0 or age >= 172800:
            mark('retention', 'critical', 'retention_failed_missing_or_stale')
    probe('retention', retention)
    metric('maintenance', int(maintenance)); metric('monitor_timestamp_seconds', sampled)
    level = 'critical' if any(c['level'] == 'critical' for c in checks) else 'warning' if checks else 'ok'
    metric('alerts_critical', sum(c['level'] == 'critical' for c in checks))
    metric('alerts_warning', sum(c['level'] == 'warning' for c in checks))
    return {'status': level, 'checks': checks, 'metrics': metrics, 'sampled_at': module['now']().isoformat()}


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--metrics-file')
    args = parser.parse_args()
    ops = MailOperations(args.config)
    result = collect(ops)
    module['write_json'](ops.state / 'monitor-status.json', result)
    if args.metrics_file:
        path = Path(args.metrics_file)
        if not path.is_absolute() or not path.parent.is_dir(): raise SystemExit('Metrics directory must exist and be absolute')
        temporary = path.with_name(path.name + '.tmp')
        temporary.write_text(''.join(f'{key} {value}\n' for key, value in result['metrics'].items()))
        temporary.chmod(0o644)
        temporary.replace(path)
    print(json.dumps(result))
    raise SystemExit({'ok': 0, 'warning': 1, 'critical': 2}[result['status']])
