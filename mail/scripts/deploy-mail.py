#!/usr/bin/env python3
"""Stage and deploy mail code only; dynamic runtime data is never synchronized."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ('config', 'scripts', 'keycloak', 'monitoring', 'systemd', 'tests')
FILES = ('compose.yaml', '.env.example', 'operations.example.json')
INPUTS = ('MAIL_HOSTNAME', 'MAIL_PUBLIC_IPV4', 'MAIL_POSTMASTER_ADDRESS', 'KEYCLOAK_ISSUER',
          'MAIL_CONFIG_DIR', 'MAIL_TLS_DIR', 'MAIL_JWKS_DIR', 'ROUNDCUBE_DES_KEY', 'ROUNDCUBE_OAUTH_CLIENT_SECRET')
VOLUMES = {'/var/mail': 'btek-mail-data', '/var/mail-state': 'btek-mail-state',
           '/var/log/mail': 'btek-mail-logs', '/var/roundcube/db': 'btek-mail-roundcube-db'}


def require(value, message):
    if not value: raise ValueError(message)


def private(path):
    require(path.is_file() and not stat.S_IMODE(path.stat().st_mode) & 0o077, 'Missing/private-file permission check failed')


def artifacts(root):
    paths = [root / name for name in FILES] + list(root.glob('*.md'))
    for directory in DIRECTORIES:
        require((root / directory).is_dir(), 'Missing deploy artifact directory: ' + directory)
        paths += [p for p in (root / directory).rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    for path in paths:
        require(path.is_file() and not path.is_symlink() and not any(p.is_symlink() for p in path.parents if p != root.parent),
                'Missing artifact or symlink in release')
    return paths


def copy_code(source, destination, prune=False):
    paths = artifacts(source)
    if prune:
        incoming = {p.relative_to(source) for p in paths}
        for directory in DIRECTORIES:
            for old in (destination / directory).rglob('*'):
                require(not old.is_symlink(), 'Symlink in managed destination')
                if old.is_file() and old.relative_to(destination) not in incoming: old.unlink()
    for path in paths:
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + '.deploy-tmp')
        shutil.copyfile(path, temporary)
        temporary.chmod(0o755 if target.suffix == '.sh' else 0o644)
        temporary.replace(target)


def bundle(destination):
    require(not destination.exists(), 'Bundle destination must be new')
    destination.mkdir(parents=True, mode=0o700)
    copy_code(ROOT, destination)
    values = {name: os.environ.get(name, '') for name in INPUTS}
    require(all(values.values()), 'Missing mail production variable/secret')
    require(all('\n' not in v and '\r' not in v and '\x00' not in v for v in values.values()), 'Multiline input is not supported')
    # Single-quoted dotenv values prevent variable expansion inside client secrets.
    require(all(not v.endswith('\\') for v in values.values()), 'Trailing backslash is not supported in dotenv inputs')
    (destination / '.env').write_text(''.join(k + "='" + v.replace("'", "\\'") + "'\n" for k, v in values.items()))
    (destination / '.env').chmod(0o600)


class Deployment:
    def __init__(self, root, stage, release, operations):
        self.root, self.stage = root, stage
        require(root.is_absolute() and len(root.parts) > 2 and root.resolve() == root, 'Deploy root must be an absolute canonical path')
        require(stage.is_absolute() and stage.resolve() == stage and stage.is_relative_to(root / '.incoming'), 'Stage must be below deploy root/.incoming')
        require(re.fullmatch(r'[a-zA-Z0-9-]{8,100}', release), 'Invalid release ID')
        self.release = release
        self.log = stage / 'deploy-error.log'
        module = runpy.run_path(str(stage / 'scripts/mail-operations.py'))
        self.operations = module['MailOperations'](str(operations))
        require(not any(operations.resolve().is_relative_to(root / d) or self.operations.state.resolve().is_relative_to(root / d)
                        for d in DIRECTORIES), 'Operations config/state must be outside managed code')
        require(self.operations.project == 'btek-mail' and self.operations.cfg['compose_files'] == [str(root / 'compose.yaml')]
                and self.operations.cfg['env_file'] == str(root / '.env'), 'Operations config must lock this exact mail project')

    def run(self, *args):
        environment = os.environ.copy()
        for name in INPUTS: environment.pop(name, None)
        result = subprocess.run(args, capture_output=True, text=True, timeout=600, env=environment)
        if result.returncode:
            self.log.write_text(result.stdout + result.stderr)
            self.log.chmod(0o600)
            raise ValueError('Deployment command failed; inspect private stage/deploy-error.log on host')
        return result.stdout.strip()

    def compose(self, location, *args):
        return self.run('docker', 'compose', '--env-file', str(location / '.env'), '-p', 'btek-mail',
                        '-f', str(location / 'compose.yaml'), *args)

    def preflight(self):
        private(self.stage / '.env')
        artifacts(self.stage)
        require((self.root / 'runtime/deploy').resolve() == self.root / 'runtime/deploy', 'Checkpoint path must not contain symlinks')
        for directory in DIRECTORIES:
            path = self.root / directory
            require(not path.is_symlink() and not any(p.is_symlink() for p in path.rglob('*')), 'Symlink in managed destination')
        model = json.loads(self.compose(self.stage, 'config', '--format', 'json'))
        require(set(model['services']) == {'mailserver', 'roundcube'}, 'Only mail services may be deployed')
        dms = model['services']['mailserver']
        rc = model['services']['roundcube']
        require(all(re.fullmatch(r'[^\s]+@sha256:[a-f0-9]{64}', s['image']) for s in model['services'].values()), 'Mail images must be pinned by digest')
        require(model['networks']['proxy'].get('external') and model['networks']['proxy']['name'] == 'proxy', 'Expected existing infra proxy network')
        require(model['networks']['app_smtp'].get('internal') and model['networks']['app_smtp']['name'] == 'btek-mail-apps',
                'Application SMTP requires its own internal network')
        self.run('docker', 'network', 'inspect', 'proxy')
        endpoint = json.loads(self.run('docker', 'context', 'inspect', '--format', '{{json .Endpoints.docker.Host}}'))
        require(endpoint.startswith('unix://') and (not os.environ.get('DOCKER_HOST') or os.environ['DOCKER_HOST'].startswith('unix://')),
                'Deployment requires the local Docker daemon')
        # Compose config escapes literal dollars for round-tripping its YAML/JSON output.
        env = {k: v.replace('$$', '$') if isinstance(v, str) else v for k, v in rc['environment'].items()}
        for name in ('ROUNDCUBEMAIL_DES_KEY', 'ROUNDCUBEMAIL_OAUTH_CLIENT_SECRET'):
            value = env[name]
            require(not value.lower().startswith(('replace', 'changeme', 'example')) and value.isascii(), 'Placeholder/invalid Roundcube secret')
        require(len(env['ROUNDCUBEMAIL_DES_KEY']) == 24 and len(env['ROUNDCUBEMAIL_OAUTH_CLIENT_SECRET']) >= 24, 'Invalid Roundcube key/client-secret length')
        require(re.fullmatch(r'[A-Za-z0-9._~+/=$-]{24,}', env['ROUNDCUBEMAIL_OAUTH_CLIENT_SECRET']),
                'Client secret contains characters unsupported by the image PHP config generator')
        if (self.root / 'compose.yaml').exists():
            private(self.root / '.env')
            previous = json.loads(self.compose(self.root, 'config', '--format', 'json'))
            old_key = previous['services']['roundcube']['environment']['ROUNDCUBEMAIL_DES_KEY'].replace('$$', '$')
            require(old_key == env['ROUNDCUBEMAIL_DES_KEY'], 'Session key differs from existing env; rotate separately')
        host = dms['hostname']
        require(re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)+', host), 'Invalid mail hostname')
        issuer = env['KEYCLOAK_ISSUER']
        parsed = urlparse(issuer)
        require(parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.query and not parsed.fragment, 'Issuer must be HTTPS without credentials/query')
        oauth = (self.stage / 'config/dms/oauth2-local.conf.ext').read_text()
        require(re.search(r'^\s*issuers\s*=\s*' + re.escape(issuer) + r'\s*$', oauth, re.M), 'Issuer differs from Dovecot local JWT configuration')
        require(dms['environment']['OAUTH2_INTROSPECTION_URL'] == issuer + '/protocol/openid-connect/userinfo', 'Issuer mismatch')
        require(dms['environment']['ACCOUNT_PROVISIONER'] == 'FILE', 'File account backend required')
        require(not rc.get('ports') and len(dms.get('ports', [])) == 1, 'Only SMTP/25 may be published')
        port = dms['ports'][0]
        require(port['target'] == 25 and str(port['published']) == '25' and ipaddress.ip_address(port['host_ip']).version == 4, 'Invalid SMTP binding')
        require(port['host_ip'] != '0.0.0.0', 'Bind SMTP to the selected host IPv4')
        mounts = [m for s in model['services'].values() for m in s['volumes']]
        for destination, name in VOLUMES.items():
            selected = [m for m in mounts if m['target'] == destination]
            require(len(selected) == 1 and selected[0]['type'] == 'volume' and model['volumes'][selected[0]['source']]['name'] == name, 'Persistent volume layout changed')
        dynamic = {}
        for destination in ('/tmp/docker-mailserver', '/run/dms-tls', '/etc/dovecot/keys'):
            mount = next(m for m in mounts if m['target'] == destination)
            path = Path(mount['source'])
            require(mount['type'] == 'bind' and path.is_absolute() and path.is_dir() and path.resolve() == path, 'Runtime directory must exist at a canonical absolute path')
            require(not any(path.is_relative_to(self.root / d) or (self.root / d).is_relative_to(path) for d in DIRECTORIES)
                    and not path.is_relative_to(self.root / '.incoming'), 'Runtime directories must be separate from deploy artifacts')
            dynamic[destination] = path
        require(len(set(dynamic.values())) == 3 and not any(a != b and a.is_relative_to(b) for a in dynamic.values() for b in dynamic.values()), 'Runtime directories must be separate')
        for mount in mounts:
            if mount['type'] == 'bind': require(Path(mount['source']).exists(), 'Missing bind mount artifact')
        account_file = dynamic['/tmp/docker-mailserver'] / 'postfix-accounts.cf'
        private(account_file)
        accounts = [row.split('|', 1) for row in account_file.read_text().splitlines() if row and not row.startswith('#')]
        require(accounts and all(len(row) == 2 and '@' in row[0] and row[1] for row in accounts), 'Provision at least one canonical pilot mailbox before deploy')
        keys = list((dynamic['/etc/dovecot/keys'] / 'btek-roundcube/RS256').glob('*'))
        require(keys and all(p.is_file() for p in keys), 'Missing authorized-party RS256 JWKS public keys')
        for key in keys: self.run('openssl', 'pkey', '-pubin', '-in', str(key), '-noout')
        jwks = dynamic['/etc/dovecot/keys']
        require(all(p.stat().st_mode & 0o005 == 0o005 for p in (jwks, jwks / 'btek-roundcube', jwks / 'btek-roundcube/RS256'))
                and all(k.stat().st_mode & 0o004 for k in keys), 'Public JWKS directories/keys must be readable by Dovecot')
        tls = dynamic['/run/dms-tls']
        private(tls / 'privkey.pem')
        self.run('openssl', 'x509', '-in', str(tls / 'fullchain.pem'), '-checkend', '86400', '-noout')
        self.run('openssl', 'verify', '-purpose', 'sslserver', '-verify_hostname', host,
                 '-untrusted', str(tls / 'fullchain.pem'), str(tls / 'fullchain.pem'))
        cert = self.run('openssl', 'x509', '-in', str(tls / 'fullchain.pem'), '-pubkey', '-noout')
        key = self.run('openssl', 'pkey', '-in', str(tls / 'privkey.pem'), '-pubout')
        require(cert == key, 'TLS certificate/key mismatch')
        # Existing container mounts are authoritative; a changed runtime path would hide live data.
        for service in ('mailserver', 'roundcube'):
            identity = self.compose(self.stage, 'ps', '-a', '-q', service)
            if identity:
                info = json.loads(self.run('docker', 'inspect', identity))[0]
                require(info['Config']['Labels']['com.docker.compose.project'] == 'btek-mail', 'Wrong source project')
                if service == 'roundcube':
                    previous_env = dict(v.split('=', 1) for v in info['Config']['Env'] if '=' in v)
                    require(previous_env['ROUNDCUBEMAIL_DES_KEY'] == env['ROUNDCUBEMAIL_DES_KEY'],
                            'Session encryption key change requires a separate maintenance procedure')
                for mount in info['Mounts']:
                    dest = mount['Destination']
                    if dest in dynamic: require(mount['Source'] == str(dynamic[dest]), 'Existing runtime directory differs; migrate manually')
                    if dest in VOLUMES: require(mount.get('Name') == VOLUMES[dest], 'Existing data volume differs; migrate manually')
        return model, tls

    def apply(self, check_only=False):
        with self.operations.lock():
            model, tls = self.preflight()
            with (tls / '.install.lock').open('a') as lock:
                try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError: raise ValueError('Certificate renewal active; retry later') from None
                self.preflight()  # Revalidate the pair while holding the renewal lock.
                if check_only: return {'preflight': 'ok'}
                self.compose(self.stage, 'pull', '--quiet')
                checkpoint = self.root / 'runtime/deploy' / self.release
                require(not checkpoint.exists(), 'Release checkpoint already exists')
                checkpoint.mkdir(parents=True, mode=0o700)
                if (self.root / 'compose.yaml').exists():
                    private(self.root / '.env')
                    copy_code(self.root, checkpoint)
                    shutil.copyfile(self.root / '.env', checkpoint / '.env')
                    (checkpoint / '.env').chmod(0o600)
                (checkpoint / 'candidate-images.json').write_text(json.dumps({n: v['image'] for n, v in model['services'].items()}))
                copy_code(self.stage, self.root, prune=True)
                shutil.copyfile(self.stage / '.env', self.root / '.env.deploy-tmp')
                (self.root / '.env.deploy-tmp').chmod(0o600)
                (self.root / '.env.deploy-tmp').replace(self.root / '.env')
                # Bind-mounted files may have new inodes; recreate both services without touching volumes.
                self.compose(self.root, 'up', '-d', '--force-recreate', '--no-deps', '--wait', '--wait-timeout', '240', 'mailserver', 'roundcube')
                self.compose(self.root, 'exec', '-T', 'mailserver', 'bash', '/run/btek-mail/healthcheck.sh')
                self.compose(self.root, 'exec', '-T', 'roundcube', 'php', '-r',
                    "$f=glob('/var/roundcube/db/*.db');if(count($f)!==1)exit(1);"
                    "$d=new PDO('sqlite:'.$f[0]);$d->setAttribute(PDO::ATTR_ERRMODE,PDO::ERRMODE_EXCEPTION);"
                    "if($d->query('PRAGMA quick_check')->fetchColumn()!=='ok')exit(1);"
                    "foreach(['users','contacts','session','system'] as $t)$d->query('SELECT 1 FROM '.$t.' LIMIT 1');")
                for name in ('mailserver', 'roundcube'):
                    identity = self.compose(self.root, 'ps', '-a', '-q', name)
                    info = json.loads(self.run('docker', 'inspect', identity))[0]
                    require(info['State']['Running'] and info['State']['Health']['Status'] == 'healthy', 'Post-deploy service is not healthy')
                return {'deployed': self.release, 'checkpoint': str(checkpoint), 'pilot_acceptance_pending': True}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('bundle', 'preflight', 'apply'))
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--release')
    parser.add_argument('--operations-config', type=Path)
    args = parser.parse_args()
    if args.action == 'bundle':
        bundle(args.stage)
        print('Mail code and private candidate env staged')
    else:
        require(args.root and args.release and args.operations_config, 'root/release/operations-config are required')
        deployment = Deployment(args.root, args.stage, args.release, args.operations_config)
        print(json.dumps(deployment.apply(args.action == 'preflight')))


if __name__ == '__main__':
    try: main()
    except (ValueError, OSError, KeyError, StopIteration, subprocess.TimeoutExpired):
        # Do not echo config values, stdout, stderr, or exceptions that can contain secrets.
        print('Mail deployment failed. Check required inputs and private host stage/deploy-error.log; no automatic data rollback.', file=sys.stderr)
        raise SystemExit(1)
