#!/usr/bin/env python3
"""Encrypted, quiesced mail snapshots and isolated restores. No production defaults."""

import argparse
import calendar
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
RESTIC = 'restic/restic@sha256:93999df80d4ac6cb148e82d2ef1fe6a81996f17ff535e772723538211b31555a'
TAG = 'btek-mail-v1'
PENDING = 'btek-mail-pending-v1'
VOLUMES = {'/var/mail': 'data', '/var/mail-state': 'state', '/var/log/mail': 'logs', '/var/roundcube/db': 'roundcube-db'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc)


def date(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(result.tzinfo is not None, 'Timestamp requires a timezone')
    return result.astimezone(timezone.utc)


def expires(created, years=2):
    year = created.year + years
    return created.replace(year=year, day=min(created.day, calendar.monthrange(year, created.month)[1]))


def private_file(value, label):
    path = Path(value)
    require(path.is_absolute() and path.is_file(), label + ' requires an existing absolute file')
    require(not stat.S_IMODE(path.stat().st_mode) & 0o077, label + ' must have mode 600/400')
    return path


def write_json(path, value):
    temporary = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


class MailOperations:
    def __init__(self, filename, allow_local=False):
        self.cfg = json.loads(private_file(filename, 'Operations config').read_text())
        self.project = self.cfg['project']
        require(re.fullmatch(r'[a-z0-9][a-z0-9_-]{1,62}', self.project), 'Invalid source project')
        self.state = Path(self.cfg['state_directory'])
        require(self.state.is_absolute() and len(self.state.parts) > 2, 'Use an absolute private state directory')
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(not stat.S_IMODE(self.state.stat().st_mode) & 0o077, 'State directory must have mode 700')
        self.allow_local = allow_local
        self.status_file = self.state / 'backup-status.json'
        self.status = json.loads(self.status_file.read_text()) if self.status_file.exists() else {}

    def run(self, args, timeout=60, empty_lookup=False):
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError('Operation timed out; source services will be resumed') from None
        if empty_lookup and result.returncode == 1 and not result.stdout and not result.stderr:
            return ''
        if result.returncode:
            error = self.state / 'last-error.log'
            error.write_text(result.stdout + result.stderr)
            error.chmod(0o600)
            raise ValueError(f'Command failed (exit {result.returncode}); inspect private last-error.log')
        return result.stdout.strip()

    def compose(self, *args, empty_lookup=False):
        private_file(self.cfg['env_file'], 'Mail env')
        command = ['docker', 'compose', '--env-file', self.cfg['env_file'], '-p', self.project]
        for filename in self.cfg['compose_files']:
            require(Path(filename).is_absolute() and Path(filename).is_file(), 'Compose file is missing')
            command += ['-f', filename]
        return self.run(command + list(args), timeout=self.cfg.get('command_timeout_seconds', 120), empty_lookup=empty_lookup)

    def source(self):
        containers = {}
        for name in ('mailserver', 'roundcube'):
            identity = self.compose('ps', '-a', '-q', name)
            require(identity and '\n' not in identity, 'Expected one source container per service')
            info = json.loads(self.run(['docker', 'inspect', identity]))[0]
            labels = info['Config']['Labels']
            require(labels.get('com.docker.compose.project') == self.project and labels.get('com.docker.compose.service') == name,
                    'Container does not belong to configured project')
            require(not info['HostConfig']['Privileged'], 'Privileged source containers are not supported')
            for mount in info['Mounts']:
                require(mount['Type'] in ('bind', 'volume'), 'Unsupported source mount type')
                dest = mount['Destination']
                require(dest not in ('/', '/run', '/var/run', '/proc', '/sys', '/dev') and 'docker.sock' not in dest,
                        'Refusing broad/system/socket mount')
                require(dest != '/btek-meta' and not dest.startswith('/btek-meta/'), 'Reserved backup metadata path')
                if mount['Type'] == 'bind':
                    require(dest not in VOLUMES, 'Mail data destinations require the four named volumes')
                    path = Path(mount['Source'])
                    require(path.is_file() or path.is_dir(), 'Refusing socket/device source mount')
                    require(str(path.resolve()) not in ('/', '/run', '/var/run', '/proc', '/sys', '/dev', '/etc', '/var/lib/docker'),
                            'Refusing broad host source mount')
                    require(not self.state.resolve().is_relative_to(path.resolve()), 'State directory cannot be inside source data')
                    if getattr(self, 'local_repo', None):
                        require(not self.local_repo.is_relative_to(path.resolve()), 'Test repository cannot be inside source data')
                else:
                    require(dest in VOLUMES, 'Unknown data volume: review backup layout before continuing')
            containers[name] = info
        volumes = [m for info in containers.values() for m in info['Mounts'] if m['Type'] == 'volume']
        require({m['Destination'] for m in volumes} == set(VOLUMES) and len({m['Name'] for m in volumes}) == 4,
                'Expected four separate mail data/state/log/SQLite volumes')
        return containers

    @contextmanager
    def lock(self):
        with (self.state / 'operations.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Another mail operation holds the lock') from None
            yield

    def repository(self):
        for field in ('key_custodian', 'key_recovery_location', 'alert_owner', 'alert_receiver'):
            require(bool(self.cfg.get(field)), 'Required operator decision missing: ' + field)
        require(isinstance(self.cfg.get('rto_seconds'), int) and self.cfg['rto_seconds'] > 0, 'Set a positive restore RTO')
        private_file(self.cfg['password_file'], 'Restic password')
        require(bool(Path(self.cfg['password_file']).read_text().strip()), 'Restic password file is empty')
        repo = self.cfg['repository']
        self.local_repo = None
        if repo.startswith('/'):
            require(self.allow_local, 'Local repository is test-only; use --allow-local-test-repository explicitly')
            self.local_repo = Path(repo).resolve()
            require(self.local_repo.is_relative_to(self.state.parent.resolve()) and self.local_repo != self.state.parent.resolve(),
                    'Local test repository must be below the private test workspace')
        elif repo.startswith('sftp:'):
            match = re.match(r'^sftp:(?:[^@:\s]+@)?([^:\s]+):/', repo)
            require(match and match[1] not in ('localhost', '127.0.0.1'), 'Use an off-host SFTP repository')
            ssh = Path(self.cfg.get('ssh_directory') or '')
            require(ssh.is_absolute() and ssh.is_dir() and (ssh / 'known_hosts').is_file(),
                    'Source host SSH directory with verified known_hosts is required')
            require(not stat.S_IMODE(ssh.stat().st_mode) & 0o077, 'SSH directory must have mode 700')
        else:
            require(repo.startswith(('s3:https://', 'rest:https://')), 'Supported remote repositories: SFTP, HTTPS S3/REST')
            parsed = urlparse(repo.split(':', 1)[1])
            require(parsed.hostname not in (None, 'localhost', '127.0.0.1', '::1'), 'Repository must be off-host')
        require(not os.environ.get('DOCKER_HOST') or os.environ['DOCKER_HOST'].startswith('unix://'),
                'Operations require a local Docker daemon for bind mounts')
        self.run(['docker', 'image', 'inspect', RESTIC])  # Pull the pinned helper before a maintenance window.

    def restic(self, *args, mounts=(), sources=(), timeout=120):
        self.repository()
        helper = 'btek-mail-restic-' + uuid.uuid4().hex
        with tempfile.TemporaryDirectory(prefix='restic-', dir=self.state) as temporary:
            settings = Path(temporary)
            (settings / 'repository').write_text('/repository' if self.local_repo else self.cfg['repository'])
            command = ['docker', 'run', '--rm', '--name', helper, '--network', 'none' if self.local_repo else 'bridge',
                '--mount', f'type=bind,src={settings},dst=/run/mail-backup,readonly',
                '--mount', f'type=bind,src={self.cfg["password_file"]},dst=/run/restic-password,readonly']
            if self.local_repo:
                require(self.local_repo.is_dir(), 'Initialize the local test repository directory first')
                command += ['--mount', f'type=bind,src={self.local_repo},dst=/repository']
            elif self.cfg.get('ssh_directory'):
                command += ['--mount', f'type=bind,src={self.cfg["ssh_directory"]},dst=/root/.ssh,readonly']
            if self.cfg.get('backend_env_file'):
                private_file(self.cfg['backend_env_file'], 'Backend credential env')
                command += ['--env-file', self.cfg['backend_env_file']]
            for source in sources:
                command += ['--volumes-from', source + ':ro']
            for mount in mounts:
                command += ['--mount', mount]
            command += [RESTIC, '--repository-file', '/run/mail-backup/repository', '--password-file',
                        '/run/restic-password', '--no-cache', '--json', *args]
            try:
                return self.run(command, timeout=timeout)
            except BaseException:
                subprocess.run(['docker', 'rm', '-f', helper], capture_output=True)
                raise

    def snapshots(self, include_pending=False):
        values = json.loads(self.restic('snapshots', '--tag', self.project))
        owned = {TAG, PENDING} if include_pending else {TAG}
        return [s for s in values if owned.intersection(s.get('tags', [])) and (include_pending or PENDING not in s.get('tags', []))]

    def init(self):
        self.repository()
        if self.local_repo:
            self.local_repo.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.restic('init')
        return {'initialized': True}

    @contextmanager
    def certificate_lock(self, source):
        mounts = source['mailserver']['Mounts']
        tls = next(m['Source'] for m in mounts if m['Destination'] == '/run/dms-tls' and m['Type'] == 'bind')
        # Share the install hook's lock so renewal cannot replace TLS during a snapshot.
        with (Path(tls) / '.install.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Certificate installation in progress; retry backup later') from None
            yield

    def backup(self, if_due=False):
        self.repository()
        started = now()
        last = self.status.get('last_success')
        if if_due and last and started < date(last['time']) + timedelta(days=14):
            return {'skipped': 'not_due', 'interval_days': 14}
        self.snapshots()  # Credentials/backend fail before stopping services.
        source = self.source()
        running = [name for name, info in source.items() if info['State']['Running']]
        model = json.loads(self.compose('config', '--format', 'json'))
        destinations = {m['Destination'] for info in source.values() for m in info['Mounts']}
        paths = sorted(p for p in destinations if not any(p.startswith(other + '/') for other in destinations))
        paths.append('/btek-meta')
        job_tag = 'run-' + uuid.uuid4().hex
        self.status.update({'status': 'running', 'attempt_started': started.isoformat()})
        write_json(self.status_file, self.status)
        try:
            with self.certificate_lock(source), tempfile.TemporaryDirectory(prefix='snapshot-', dir=self.state) as temporary:
                metadata = Path(temporary)
                manifest = {'format': 1, 'project': self.project, 'created': started.isoformat(), 'paths': paths,
                    'services': {name: model['services'][name] for name in source},
                    'mounts': {name: info['Mounts'] for name, info in source.items()}}
                write_json(metadata / 'manifest.json', manifest)
                # Keep the resolved mail runtime secrets, not unrelated env-file credentials.
                shutil.copytree(ROOT / 'config', metadata / 'source-config', ignore=shutil.ignore_patterns('__pycache__'))
                shutil.copytree(ROOT / 'scripts', metadata / 'source-scripts', ignore=shutil.ignore_patterns('__pycache__'))
                try:
                    for service in ('roundcube', 'mailserver'):
                        if service in running:
                            self.compose('stop', service)
                    for info in source.values():
                        state = json.loads(self.run(['docker', 'inspect', info['Id']]))[0]['State']
                        require(not state['Running'], 'Source still running; no consistent snapshot possible')
                    output = self.restic('backup', '--host', self.project, '--tag', PENDING, '--tag', self.project, '--tag', job_tag,
                        *paths, sources=[info['Id'] for info in source.values()],
                        mounts=[f'type=bind,src={metadata},dst=/btek-meta,readonly'],
                        timeout=self.cfg['max_backup_downtime_seconds'])
                    summary = [json.loads(line) for line in output.splitlines() if line.startswith('{')]
                    snapshot = next(item['snapshot_id'] for item in summary if item.get('message_type') == 'summary')
                finally:
                    # Resume only services that were running; never start unrelated infrastructure.
                    if running:
                        self.compose('up', '-d', '--no-deps', *[s for s in ('mailserver', 'roundcube') if s in running])
            finished = now()
            self.restic('tag', '--add', TAG, '--remove', PENDING, snapshot)
            # Retagging changes a snapshot's content hash/ID.
            confirmed = [s for s in self.snapshots() if job_tag in s.get('tags', [])]
            require(len(confirmed) == 1, 'Created snapshot could not be uniquely confirmed')
            snapshot = confirmed[0]['id']
            created = date(confirmed[0]['time'])
            self.status.update({'status': 'ok', 'last_success': {'id': snapshot, 'time': created.isoformat(),
                'expires': expires(created).isoformat()}, 'elapsed_seconds': (finished - started).total_seconds()})
            write_json(self.status_file, self.status)
            return {'snapshot_id': snapshot, 'elapsed_seconds': self.status['elapsed_seconds'], 'expires': expires(created).isoformat()}
        except BaseException:
            self.status.update({'status': 'failed', 'failed_at': now().isoformat()})
            write_json(self.status_file, self.status)
            raise

    def retention(self, apply=False):
        current = now()
        snapshots = self.snapshots(include_pending=True)
        expired = [s['id'] for s in snapshots if expires(date(s['time'])) <= current]
        require(all(date(s['time']) <= current + timedelta(minutes=5) for s in snapshots), 'Future snapshots: check clocks before retention')
        if apply:
            status_file = self.state / 'retention-status.json'
            write_json(status_file, {'status': 'running', 'time': current.isoformat()})
            try:
                if expired:
                    self.restic('forget', '--prune', *expired, timeout=self.cfg.get('maintenance_timeout_seconds', 3600))
                    self.restic('check', timeout=self.cfg.get('maintenance_timeout_seconds', 3600))
                write_json(status_file, {'status': 'ok', 'time': now().isoformat()})
            except BaseException:
                write_json(status_file, {'status': 'failed', 'time': now().isoformat()})
                raise
        return {'expired_snapshot_ids': expired, 'applied': apply, 'policy': 'two_calendar_years_per_snapshot'}

    def restore(self, snapshot, name):
        require(re.fullmatch(r'[a-f0-9]{64}', snapshot), 'Specify the full snapshot ID; latest/partial IDs are not accepted')
        require(re.fullmatch(r'btek-mail-restore-[a-z0-9-]{1,40}', name), 'Use a unique btek-mail-restore-NAME project')
        require(name != self.project, 'Restore cannot target source project')
        selected = [s for s in self.snapshots() if s['id'] == snapshot]
        require(len(selected) == 1, 'Snapshot is not a tagged backup of this source project')
        manifest = json.loads(self.restic('dump', snapshot, '/btek-meta/manifest.json'))
        require(manifest['format'] == 1 and manifest['project'] == self.project and set(manifest['paths']) == set(selected[0]['paths']),
                'Snapshot manifest/layout does not match')
        parent = Path(self.cfg['restore_parent'])
        require(parent.is_absolute() and len(parent.parts) > 2, 'Choose a private absolute restore parent')
        parent = parent.resolve()
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(not stat.S_IMODE(parent.stat().st_mode) & 0o077, 'Restore parent must have mode 700')
        target = parent / name
        require(not target.exists() and not target.is_symlink(), 'Restore target already exists')
        names = {path: name + '-' + suffix for path, suffix in VOLUMES.items()}
        existing = set(self.run(['docker', 'volume', 'ls', '-q']).splitlines())
        require(not existing.intersection(names.values()), 'Restore volumes must be new; existing volumes will not be overwritten')
        started = time.monotonic()
        target.mkdir(mode=0o700)
        mounts = [f'type=bind,src={target},dst=/restore']
        for path, volume in names.items():
            (target / path.lstrip('/')).mkdir(parents=True, exist_ok=True)
            self.run(['docker', 'volume', 'create', '--label', 'btek.mail.restore=' + name,
                      '--label', 'btek.mail.snapshot=' + snapshot, volume])
            mounts += [f'type=volume,src={volume},dst=/restore{path}']
        result_file = target / 'restore-result.json'
        try:
            self.restic('restore', snapshot, '--target', '/restore', '--verify', mounts=mounts,
                        timeout=self.cfg.get('restore_timeout_seconds', 3600))
            services = json.loads(json.dumps(manifest['services']))
            for service, value in services.items():
                value.pop('ports', None)
                value.pop('container_name', None)
                value['restart'] = 'no'
                value['networks'] = {'mail': {'aliases': [value['hostname']]},
                    'app_smtp': {'aliases': [value['hostname']]}} if service == 'mailserver' else {
                    'mail': {}, 'proxy': {'aliases': [name + '-roundcube']}}
                volumes = []
                for mount in manifest['mounts'][service]:
                    destination = mount['Destination']
                    if mount['Type'] == 'volume':
                        volumes.append({'type': 'volume', 'source': VOLUMES[destination], 'target': destination})
                    else:
                        volumes.append({'type': 'bind', 'source': str(target / destination.lstrip('/')),
                                        'target': destination, 'read_only': not mount['RW']})
                value['volumes'] = volumes
            template = {'name': name, 'services': services,
                'networks': {kind: {'name': name + '-' + kind, 'internal': True} for kind in ('mail', 'proxy', 'app_smtp')},
                'volumes': {suffix: {'name': names[path], 'external': True} for path, suffix in VOLUMES.items()}}
            write_json(target / 'compose.restore.json', template)
            elapsed = time.monotonic() - started
            result = {'verified': True, 'project': name, 'snapshot_id': snapshot, 'file_restore_seconds': elapsed,
                      'rto_seconds': self.cfg['rto_seconds'], 'rto_validation_pending': True,
                      'volumes': names, 'compose_file': str(target / 'compose.restore.json')}
            write_json(result_file, result)
            return result
        except BaseException:
            write_json(result_file, {'verified': False, 'project': name, 'snapshot_id': snapshot})
            raise

    def service_addresses(self, apply=False):
        target = self.cfg.get('operations_mailbox') or ''
        domain = self.cfg['mail_domain']
        require(re.fullmatch(r'[a-z0-9._+-]+@[a-z0-9.-]+', target) and target.endswith('@' + domain), 'Set a local canonical operations mailbox')
        accounts = self.compose('exec', '-T', 'mailserver', 'sh', '-c', 'cut -d "|" -f1 /tmp/docker-mailserver/postfix-accounts.cf').splitlines()
        require(target in accounts, 'Operations recipient must be a genuine existing canonical mailbox')
        addresses = ['postmaster@' + domain, 'abuse@' + domain]
        changes = []
        for address in addresses:
            if address in accounts:
                require(address == target, 'Existing service account differs; review manually')
                continue
            mapped = self.compose('exec', '-T', 'mailserver', 'postmap', '-q', address, 'texthash:/etc/postfix/virtual', empty_lookup=True)
            require(mapped in ('', target), 'Existing service alias has a different target; no changes made')
            if not mapped:
                changes.append(address)
        if apply:
            for address in changes:
                self.compose('exec', '-T', 'mailserver', 'setup', 'alias', 'add', address, target)
            # Service aliases receive mail; they do not grant send-as permission.
            blocked = self.compose('exec', '-T', 'mailserver', 'setup', 'email', 'restrict', 'list', 'send')
            for address in addresses:
                if address != target and not any(line.split()[:1] == [address] for line in blocked.splitlines()):
                    self.compose('exec', '-T', 'mailserver', 'setup', 'email', 'restrict', 'add', 'send', address)
            self.compose('up', '-d', '--force-recreate', '--no-deps', 'mailserver')
        return {'service_aliases_to_add': changes, 'applied': apply, 'sender_policy': 'receive_only'}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--allow-local-test-repository', action='store_true')
    parser.add_argument('--apply', action='store_true', help='Apply explicit retention or service-address changes')
    parser.add_argument('--if-due', action='store_true')
    parser.add_argument('action', choices=('init', 'backup', 'retention', 'restore', 'check', 'service-addresses'))
    parser.add_argument('restore_arguments', nargs='*')
    args = parser.parse_args()
    operation = MailOperations(args.config, args.allow_local_test_repository)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(143)))
    with operation.lock():
        if args.action == 'init': result = operation.init()
        elif args.action == 'backup': result = operation.backup(args.if_due)
        elif args.action == 'retention': result = operation.retention(args.apply)
        elif args.action == 'restore':
            require(len(args.restore_arguments) == 2, 'restore needs SNAPSHOT_ID RESTORE_NAME')
            result = operation.restore(*args.restore_arguments)
        elif args.action == 'service-addresses': result = operation.service_addresses(args.apply)
        else:
            operation.restic('check', '--read-data', timeout=operation.cfg.get('maintenance_timeout_seconds', 3600))
            result = {'repository_integrity': 'ok'}
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError) as error:
        print('Mail operation failed: ' + (str(error) if isinstance(error, ValueError) else 'missing/unreadable input'), file=sys.stderr)
        raise SystemExit(1)
