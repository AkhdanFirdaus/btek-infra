#!/usr/bin/env python3
"""Manage separate, send-only application SMTP credentials. Never prints passwords."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import shutil
import stat
import subprocess
import sys
import uuid

operations = runpy.run_path(str(Path(__file__).with_name('mail-operations.py')))
require = operations['require']
MAIL = Path(__file__).resolve().parents[1]


def command(ops, args, password=None):
    result = subprocess.run(args, input=password, capture_output=True, text=True, timeout=120)
    if result.returncode:
        path = ops.state / 'app-smtp-error.log'
        path.write_text(result.stdout + result.stderr)
        path.chmod(0o600)
        raise ValueError('Credential command failed; inspect private app-smtp-error.log')


def manage(ops, action, app=None, sender=None, output=None):
    realm = ops.cfg['mail_domain']
    require(re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)+', realm), 'Invalid application SMTP realm/domain')
    model = json.loads(ops.compose('config', '--format', 'json'))
    service = model['services']['mailserver']
    require(re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)+', service['hostname']), 'Invalid SMTP hostname')
    require(not os.environ.get('DOCKER_HOST') or os.environ['DOCKER_HOST'].startswith('unix://'),
            'Application SMTP requires the local Docker daemon')
    endpoint = json.loads(ops.run(['docker', 'context', 'inspect', '--format', '{{json .Endpoints.docker.Host}}']))
    require(endpoint.startswith('unix://'), 'Application SMTP requires a local Docker context')
    image = service['image']
    require(re.fullmatch(r'[^\s]+@sha256:[a-f0-9]{64}', image), 'Use the pinned mailserver image')
    mount = next(m for m in service['volumes'] if m['target'] == '/tmp/docker-mailserver')
    config = Path(mount['source'])
    require(mount['type'] == 'bind' and config.is_absolute() and config.is_dir() and config.resolve() == config,
            'Canonical existing MAIL_CONFIG_DIR is required')
    require(not ops.state.resolve().is_relative_to(config), 'Operations state must be outside mail config data')
    require(not any(config.is_relative_to(MAIL / name) for name in ('config', 'scripts', 'keycloak', 'tests', 'systemd', 'monitoring')),
            'Dynamic application credentials must be outside managed code directories')
    base = config / 'app-smtp'
    require(not base.is_symlink(), 'App credential directory must not be a symlink')
    base.mkdir(mode=0o700, exist_ok=True)
    require(not stat.S_IMODE(base.stat().st_mode) & 0o077, 'App credential directory must be private')
    releases = base / 'releases'
    require(not releases.is_symlink(), 'Credential releases must not be a symlink')
    releases.mkdir(mode=0o700, exist_ok=True)
    current = base / 'current'
    registry = {}
    if current.is_symlink():
        require(current.resolve().is_relative_to(releases) and current.is_dir(), 'Invalid credential generation')
        registry = json.loads((current / 'registry.json').read_text())
    else:
        require(not current.exists(), 'current must be a managed relative symlink')
    if action == 'list': return {'applications': registry, 'passwords': 'not_exported'}
    if action != 'sync':
        require(app and re.fullmatch(r'[a-z][a-z0-9-]{1,47}', app), 'Use a lowercase application ID (2–48 chars)')
        require((app not in registry) if action == 'create' else (app in registry), 'Application existence does not match action')
    if action == 'create':
        domain = ops.cfg['mail_domain']
        require(sender and re.fullmatch(r'[a-z0-9][a-z0-9._+-]*@[a-z0-9.-]+', sender)
                and sender.endswith('@' + domain), 'Use one canonical sender in the configured mail domain')
        require(sender not in [value['sender'] for value in registry.values()], 'Sender is already assigned to another application')
        require(sender.split('@', 1)[0] not in ('postmaster', 'abuse'), 'Service addresses are receive-only')
    if action in ('create', 'rotate'):
        require(output and output.is_absolute() and output.parent.resolve() == output.parent and output.parent.is_dir(),
                'Choose an existing absolute private output directory')
        require(not stat.S_IMODE(output.parent.stat().st_mode) & 0o077 and not output.exists() and not output.is_symlink(),
                'Output parent must be mode 700; output file must be new')
        require(not output.is_relative_to(MAIL.parent) or output.is_relative_to(MAIL / 'runtime'),
                'Secret output inside the checkout must use the ignored mail/runtime directory')
    if action != 'sync':
        generation = releases / ('credentials-' + uuid.uuid4().hex)
        generation.mkdir(mode=0o700)
        if current.is_symlink(): shutil.copyfile(current / 'sasldb2', generation / 'sasldb2')
        password = secrets.token_urlsafe(36) if action != 'revoke' else None
        # Both saslpasswd2 and Postfix use exactly the same pinned SASL database implementation.
        script = '''set -eu
if [ "$5" = revoke ]; then
  saslpasswd2 -d -u "$1" -f /work/sasldb2 "$2"
else
  saslpasswd2 -p -c -u "$1" -f /work/sasldb2 "$2"
fi
chown "$3:$4" /work/sasldb2
chmod 600 /work/sasldb2
'''
        command(ops, ['docker', 'run', '--rm', '-i', '--network', 'none', '--mount',
            f'type=bind,src={generation},dst=/work', '--entrypoint', 'bash', image, '-c', script,
            'sh', realm, 'app-' + app, str(os.getuid()), str(os.getgid()), action],
            password=None if password is None else password + '\n')
        if action == 'create': registry[app] = {'sender': sender}
        if action == 'revoke': del registry[app]
        senders = ''.join(f'{value["sender"]} app-{name}@{realm}\n' for name, value in sorted(registry.items()))
        allowed = ''.join('/^' + re.escape(value['sender']) + '$/ DUNNO\n' for value in registry.values())
        # Reject null and unlisted senders before evaluating exact SASL ownership.
        (generation / 'senders').write_text(senders or '# No active applications\n')
        (generation / 'allowed').write_text(allowed + '/.*/ REJECT Application sender is not permitted\n')
        operations['write_json'](generation / 'registry.json', registry)
        if password is not None:
            values = {'SMTP_HOST': service['hostname'], 'SMTP_PORT': '2525', 'SMTP_SECURE': 'false',
                'SMTP_USER': 'app-' + app + '@' + realm, 'SMTP_PASS': password, 'SMTP_FROM': registry[app]['sender']}
            with open(output, 'x', opener=lambda p, f: os.open(p, f, 0o600)) as file:
                file.write(''.join(k + '=' + v + '\n' for k, v in values.items()))
        link = base / ('.current-' + uuid.uuid4().hex)
        link.symlink_to(generation.relative_to(base), target_is_directory=True)
        link.replace(current)
    require(current.is_dir(), 'No application credential generation to synchronize')
    identity = ops.compose('ps', '--status', 'running', '-q', 'mailserver')
    if identity:
        info = json.loads(ops.run(['docker', 'inspect', identity]))[0]
        require(info['Config']['Labels'].get('com.docker.compose.project') == ops.project,
                'Wrong mailserver project')
        require(any(m['Destination'] == '/tmp/docker-mailserver' and m['Source'] == str(config) for m in info['Mounts']),
                'Running container has a different configuration mount')
        ops.compose('exec', '-T', 'mailserver', 'bash', '/run/btek-app-smtp/install.sh')
        ops.compose('exec', '-T', 'mailserver', 'postfix', 'reload')
    return {'action': action, 'application': app, 'synchronized_running_container': bool(identity),
            'secret_file': str(output) if output else None}


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('action', choices=('create', 'rotate', 'revoke', 'list', 'sync'))
    parser.add_argument('application', nargs='?')
    parser.add_argument('--sender')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        ops = operations['MailOperations'](args.config)
        with ops.lock():
            print(json.dumps(manage(ops, args.action, args.application, args.sender, args.output)))
    except (ValueError, KeyError, OSError, StopIteration, subprocess.TimeoutExpired):
        print('Application SMTP operation failed; check inputs/permissions and private app-smtp-error.log. '
              'After a sync failure, keep the generated secret file and retry sync.', file=sys.stderr)
        raise SystemExit(1)
