#!/usr/bin/env python3
"""Real Compose/OpenSSL and isolated deploy files; Docker mutations/SSH are simulated."""
import fcntl
import hashlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
module = runpy.run_path(str(ROOT / 'mail/scripts/deploy-mail.py'))
Deployment = module['Deployment']
RUNTIME = ROOT / 'mail/runtime/deployment'


class LabDeployment(Deployment):
    running = False
    unhealthy = False
    failure = ''
    wrong_path = False
    old_key = None

    def run(self, *command):
        if command[0] != 'docker' or ('compose' in command and 'config' in command):
            return super().run(*command)
        self.commands.append(command)
        if command[:3] == ('docker', 'network', 'inspect'): return '[]'
        if command[:3] == ('docker', 'context', 'inspect'): return json.dumps('unix:///var/run/docker.sock')
        if command[:2] == ('docker', 'inspect'):
            service = command[2].removeprefix('fixture-')
            mounts = []
            for mount in self.model['services'][service]['volumes']:
                value = {'Type': mount['type'], 'Source': mount.get('source'), 'Destination': mount['target']}
                if mount['type'] == 'volume': value['Name'] = self.model['volumes'][mount['source']]['name']
                if self.wrong_path and value['Destination'] == '/tmp/docker-mailserver': value['Source'] = '/fixture-wrong-path'
                mounts.append(value)
            env = {k: str(v).replace('$$', '$') for k, v in self.model['services'][service]['environment'].items()}
            if self.old_key and service == 'roundcube': env['ROUNDCUBEMAIL_DES_KEY'] = self.old_key
            return json.dumps([{'Mounts': mounts, 'Config': {'Labels': {'com.docker.compose.project': 'btek-mail'},
                'Env': [k + '=' + str(v) for k, v in env.items()]},
                'State': {'Running': True, 'Health': {'Status': 'unhealthy' if self.unhealthy else 'healthy'}}}])
        if 'ps' in command: return 'fixture-' + command[-1] if self.running else ''
        if self.failure and self.failure in command: raise ValueError('Injected deployment failure')
        if 'up' in command: self.running = True
        return ''


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=RUNTIME)
        self.home = Path(self.temp.name)
        self.root = self.home / 'mail'
        self.root.mkdir()
        self.stage = self.root / '.incoming/candidate-0001'
        self.dynamic = self.root / 'runtime/config'
        self.dynamic.mkdir(parents=True)
        (self.dynamic / 'postfix-accounts.cf').write_text('pilot@bteklabs.com|fixture-hash\n')
        (self.dynamic / 'postfix-accounts.cf').chmod(0o600)
        (self.dynamic / 'postfix-virtual.cf').write_text('abuse@bteklabs.com pilot@bteklabs.com\n')
        (self.dynamic / 'dkim.private').write_text('synthetic-DKIM-marker')
        tls = self.root / 'runtime/tls'
        tls.mkdir()
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '3',
            '-subj', '/CN=mail.bteklabs.com', '-addext', 'subjectAltName=DNS:mail.bteklabs.com',
            '-keyout', str(tls / 'privkey.pem'), '-out', str(tls / 'fullchain.pem')], check=True, capture_output=True)
        (tls / 'privkey.pem').chmod(0o600)
        jwks = self.root / 'runtime/keys/btek-roundcube/RS256'
        jwks.mkdir(parents=True)
        (jwks / 'fixture-kid').write_bytes(subprocess.check_output(['openssl', 'pkey', '-in', str(tls / 'privkey.pem'), '-pubout']))
        for p in (jwks, jwks.parent, jwks.parent.parent): p.chmod(0o755)
        (jwks / 'fixture-kid').chmod(0o644)
        self.values = dict(MAIL_HOSTNAME='mail.bteklabs.com', MAIL_PUBLIC_IPV4='192.0.2.10',
            MAIL_POSTMASTER_ADDRESS='postmaster@bteklabs.com', KEYCLOAK_ISSUER='https://sso.bteklabs.com/realms/btek',
            MAIL_CONFIG_DIR=str(self.dynamic), MAIL_TLS_DIR=str(tls), MAIL_JWKS_DIR=str(jwks.parent.parent),
            ROUNDCUBE_DES_KEY=('a$"\\b' * 5)[1:25], ROUNDCUBE_OAUTH_CLIENT_SECRET='Fixture$Client+/=Secret_123456789')
        self.environment = patch.dict(os.environ, {**self.values, 'SSL_CERT_FILE': str(tls / 'fullchain.pem')})
        self.environment.start()
        module['bundle'](self.stage)
        self.cfg = self.home / 'operations.json'
        self.cfg.write_text(json.dumps({'project': 'btek-mail', 'compose_files': [str(self.root / 'compose.yaml')],
            'env_file': str(self.root / '.env'), 'state_directory': str(self.root / 'runtime/operations')}))
        self.cfg.chmod(0o600)
        self.deploy = LabDeployment(self.root, self.stage, 'candidate-0001', self.cfg)
        self.deploy.commands = []
        self.deploy.model = json.loads(self.deploy.compose(self.stage, 'config', '--format', 'json'))
        self.before = {p.name: p.read_bytes() for p in self.dynamic.iterdir()}

    def tearDown(self):
        self.environment.stop()
        self.temp.cleanup()

    def unchanged(self):
        self.assertTrue(self.before == {p.name: p.read_bytes() for p in self.dynamic.iterdir()})

    def test_bundle_and_preflight(self):
        model, _ = self.deploy.preflight()
        env = model['services']['roundcube']['environment']
        self.assertTrue(env['ROUNDCUBEMAIL_DES_KEY'].replace('$$', '$') == self.values['ROUNDCUBE_DES_KEY'])
        self.assertTrue(env['ROUNDCUBEMAIL_OAUTH_CLIENT_SECRET'].replace('$$', '$') == self.values['ROUNDCUBE_OAUTH_CLIENT_SECRET'])
        self.assertFalse((self.stage / 'runtime').exists())
        self.assertFalse((self.stage / 'config/postfix-accounts.cf').exists())
        self.assertFalse((self.stage / 'scripts/__pycache__').exists())
        self.assertEqual((self.stage / '.env').stat().st_mode & 0o777, 0o600)
        self.deploy.apply(True)
        self.assertFalse(any('up' in c or 'pull' in c for c in self.deploy.commands))
        self.unchanged()

    def test_real_container_receives_exact_dotenv_value(self):
        image = runpy.run_path(str(ROOT / 'mail/scripts/mail-operations.py'))['RESTIC']
        path = self.home / 'probe.json'
        path.write_text(json.dumps({'services': {'probe': {'image': image, 'network_mode': 'none',
            'entrypoint': ['sh', '-c', 'printf %s "$$PROBE" | sha256sum'],
            'environment': {'PROBE': '${ROUNDCUBE_DES_KEY}'}}}}))
        command = ['docker', 'compose', '-p', 'btek-mail-deploy-env', '--env-file', str(self.stage / '.env'), '-f', str(path)]
        try:
            result = subprocess.run(command + ['run', '--rm', '--no-deps', 'probe'], capture_output=True, text=True, check=True)
            self.assertTrue(result.stdout.strip().split()[0] == hashlib.sha256(self.values['ROUNDCUBE_DES_KEY'].encode()).hexdigest())
        finally:
            subprocess.run(command + ['down'], capture_output=True, check=True)

    def test_missing_input_and_placeholder(self):
        with patch.dict(os.environ, {'ROUNDCUBE_DES_KEY': ''}):
            with self.assertRaises(ValueError): module['bundle'](self.home / 'bad-bundle')
        path = self.stage / '.env'
        path.write_text(path.read_text().replace(self.values['ROUNDCUBE_OAUTH_CLIENT_SECRET'], 'replace-with-secret'))
        with self.assertRaises(ValueError): self.deploy.preflight()
        self.unchanged()

    def test_missing_file_and_private_permissions(self):
        path = self.dynamic / 'postfix-accounts.cf'
        path.chmod(0o644)
        with self.assertRaises(ValueError): self.deploy.preflight()
        path.chmod(0o600)
        key = self.root / 'runtime/keys/btek-roundcube/RS256/fixture-kid'
        key.unlink()
        with self.assertRaises(ValueError): self.deploy.preflight()

    def test_bad_issuer(self):
        path = self.stage / 'config/dms/oauth2-local.conf.ext'
        path.write_text(path.read_text().replace('https://sso.bteklabs.com/realms/btek', 'https://different.invalid/realm'))
        with self.assertRaises(ValueError): self.deploy.preflight()

    def test_tls_mismatch_and_untrusted(self):
        key = self.root / 'runtime/tls/privkey.pem'
        subprocess.run(['openssl', 'genrsa', '-out', str(key), '2048'], check=True, capture_output=True)
        key.chmod(0o600)
        with self.assertRaises(ValueError): self.deploy.preflight()
        # Chain trust is independently checked by OpenSSL, not only a hostname string.
        with patch.dict(os.environ, {'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt'}):
            with self.assertRaises(ValueError): self.deploy.preflight()

    def test_runtime_path_and_session_key_change(self):
        self.deploy.running = True
        self.deploy.wrong_path = True
        with self.assertRaises(ValueError): self.deploy.preflight()
        self.deploy.wrong_path = False
        self.deploy.old_key = 'different-24-byte-key!!!!'
        with self.assertRaises(ValueError): self.deploy.preflight()
        self.unchanged()

    def test_symlink_destination_refused(self):
        (self.root / 'config').symlink_to(self.dynamic, target_is_directory=True)
        with self.assertRaises(ValueError): self.deploy.preflight()
        self.unchanged()

    def test_shared_backup_and_tls_locks(self):
        with self.deploy.operations.lock():
            with self.assertRaises(ValueError): self.deploy.apply()
        with (self.root / 'runtime/tls/.install.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(ValueError): self.deploy.apply()
        self.assertFalse(any('up' in c or 'pull' in c for c in self.deploy.commands))
        self.unchanged()

    def test_apply_and_checkpoint_preserve_dynamic_files(self):
        self.deploy.apply()
        # Add an obsolete static file; the second release removes it after checkpointing.
        (self.root / 'config/obsolete-static.txt').write_text('old-code')
        old_env = (self.root / '.env').read_bytes()
        self.deploy.release = 'candidate-0002'
        self.deploy.apply()
        checkpoint = self.root / 'runtime/deploy/candidate-0002'
        self.assertTrue((checkpoint / 'config/obsolete-static.txt').exists())
        self.assertFalse((self.root / 'config/obsolete-static.txt').exists())
        self.assertEqual((self.root / 'scripts/install-certificate.sh').stat().st_mode & 0o777, 0o755)
        self.assertTrue((checkpoint / '.env').read_bytes() == old_env)
        self.assertEqual((checkpoint / '.env').stat().st_mode & 0o777, 0o600)
        commands = self.deploy.commands
        self.assertTrue(any('--force-recreate' in c and '--no-deps' in c and '--wait' in c for c in commands))
        self.assertTrue(any('php' in c and 'roundcube' in c for c in commands))
        self.assertFalse(any('down' in c or '--volumes' in c or '--renew-anon-volumes' in c for c in commands))
        self.unchanged()

    def test_failure_keeps_checkpoint_without_data_rollback(self):
        self.deploy.apply()
        self.deploy.release = 'failed-0002'
        self.deploy.failure = 'up'
        with self.assertRaises(ValueError): self.deploy.apply()
        self.assertTrue((self.root / 'runtime/deploy/failed-0002/.env').exists())
        self.assertFalse(any('down' in c for c in self.deploy.commands))
        self.unchanged()

    def test_compatible_checkpoint_reapply(self):
        marker = self.stage / 'config/deploy-marker.txt'
        marker.write_text('old-code')
        self.deploy.apply()
        marker.write_text('new-code')
        self.deploy.release = 'candidate-0002'
        self.deploy.apply()
        rollback_stage = self.root / '.incoming/rollback-0003'
        shutil.copytree(self.root / 'runtime/deploy/candidate-0002', rollback_stage)
        rollback = LabDeployment(self.root, rollback_stage, 'rollback-0003', self.cfg)
        rollback.commands = []
        rollback.model = json.loads(rollback.compose(rollback_stage, 'config', '--format', 'json'))
        rollback.running = True
        rollback.apply()
        self.assertEqual((self.root / 'config/deploy-marker.txt').read_text(), 'old-code')
        self.assertTrue((self.root / 'runtime/deploy/rollback-0003/.env').exists())
        self.unchanged()

    def test_health_failure_is_not_success(self):
        self.deploy.unhealthy = True
        with self.assertRaises(ValueError): self.deploy.apply()
        self.unchanged()

    def test_real_roundcube_sqlite_probe(self):
        self.deploy.apply()
        code = next(c[-1] for c in self.deploy.commands if 'roundcube' in c and 'php' in c)
        image = self.deploy.model['services']['roundcube']['image']
        for valid in (True, False):
            tables = ['users', 'contacts', 'session', 'system'] if valid else ['users']
            setup = "@mkdir('/var/roundcube/db',0700,true);$db=new PDO('sqlite:/var/roundcube/db/fixture.db');"
            setup += ''.join("$db->exec('CREATE TABLE " + table + " (id INTEGER)');" for table in tables)
            result = subprocess.run(['docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'php', image,
                '-r', setup + code], capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, valid)

    def test_ci_transport_scope_and_private_bundle(self):
        bin_dir = self.home / 'bin'
        bin_dir.mkdir()
        log = self.home / 'transport.jsonl'
        stub = '''#!PYTHON
import json,os,sys,tarfile
from pathlib import Path
args=sys.argv[1:]
record={'tool':Path(sys.argv[0]).name,'strict':'StrictHostKeyChecking=yes' in args,'batch':'BatchMode=yes' in args,'target':args[-1]}
identity=Path(args[args.index('-i')+1])
known=Path(next(a.split('=',1)[1] for a in args if a.startswith('UserKnownHostsFile=')))
record['private_keys']=not (identity.stat().st_mode & 0o077 or known.stat().st_mode & 0o077)
if record['tool']=='scp':
 archive=Path(args[-2])
 with tarfile.open(archive) as tar:
  names=[n.removeprefix('./') for n in tar.getnames()]
 record['has_env']='.env' in names
 record['has_deploy']='scripts/deploy-mail.py' in names
 record['has_runbook']='DEPLOY-OPERATIONS.md' in names
 record['has_runtime']=any(n.startswith('runtime/') for n in names)
 record['private_archive']=not archive.stat().st_mode & 0o077
 record['scratch']=str(archive.parent)
with open(os.environ['FAKE_TRANSPORT_LOG'],'a') as out:out.write(json.dumps(record)+'\\n')
if os.environ.get('FAKE_TRANSPORT_FAILURE') and record['tool']=='ssh' and 'python3 -B' in args[-1]:sys.exit(1)
'''.replace('PYTHON', sys.executable, 1)
        for name in ('ssh', 'scp'):
            path = bin_dir / name
            path.write_text(stub)
            path.chmod(0o700)
        environment = {**os.environ, 'PATH': str(bin_dir) + ':' + os.environ['PATH'],
            'DEPLOY_HOST': 'deploy.invalid', 'DEPLOY_USER': 'fixture', 'DEPLOY_PORT': '2222',
            'DEPLOY_PATH': '/opt/fixture/', 'MAIL_OPERATIONS_CONFIG': '/etc/fixture/operations.json',
            'DEPLOY_SSH_PRIVATE_KEY': 'synthetic fixture only', 'DEPLOY_KNOWN_HOSTS': 'synthetic verified fixture entry',
            'GITHUB_SHA': 'a' * 40, 'GITHUB_RUN_ID': '123456', 'GITHUB_RUN_ATTEMPT': '1', 'FAKE_TRANSPORT_LOG': str(log)}
        command = ['bash', 'mail/scripts/deploy-mail-ci.sh']
        result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        records = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertTrue(all(r['strict'] and r['batch'] and r['private_keys'] for r in records))
        archive = next(r for r in records if r['tool'] == 'scp')
        self.assertTrue(archive['has_env'] and archive['has_deploy'] and archive['has_runbook'] and archive['private_archive'])
        self.assertIn('fixture@deploy.invalid:/opt/fixture/mail/.incoming/', archive['target'])
        apply = next(r for r in records if r['tool'] == 'ssh' and ' apply ' in r['target'])
        self.assertIn("--root '/opt/fixture/mail'", apply['target'])
        self.assertFalse(archive['has_runtime'] or Path(archive['scratch']).exists())
        environment['FAKE_TRANSPORT_FAILURE'] = '1'
        result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(v in result.stdout + result.stderr for k, v in self.values.items() if 'SECRET' in k or 'KEY' in k))

    def test_ci_rejects_unsafe_remote_paths_before_transport(self):
        environment = {**os.environ, 'DEPLOY_HOST': 'deploy.invalid', 'DEPLOY_USER': 'fixture',
            'DEPLOY_PORT': '22', 'DEPLOY_PATH': "/opt/mail';touch /tmp/unsafe", 'MAIL_OPERATIONS_CONFIG': '/etc/mail/operations.json'}
        result = subprocess.run(['bash', 'mail/scripts/deploy-mail-ci.sh'], cwd=ROOT, env=environment, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Invalid absolute deploy/config path', result.stderr)

    def test_workflow_separation_and_infra_webmail_input(self):
        import yaml
        mail = yaml.load((ROOT / '.github/workflows/deploy-mail.yml').read_text(), Loader=yaml.BaseLoader)
        infra = yaml.load((ROOT / '.github/workflows/deploy-infra.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(mail['jobs']['deploy']['environment'], 'mail-production')
        self.assertEqual(mail['concurrency']['cancel-in-progress'], 'false')
        self.assertNotEqual(mail['concurrency']['group'], infra['concurrency']['group'])
        self.assertEqual(mail['on']['push']['tags'], ['mail-v*'])
        logging = yaml.load((ROOT / '.github/workflows/deploy-logging.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(logging['jobs']['deploy']['environment']['name'], 'logging-production')
        mail_env = mail['jobs']['deploy']['steps'][1]['env']
        logging_env = logging['jobs']['deploy']['steps'][1]['env']
        infra_env = infra['jobs']['deploy']['steps'][1]['env']
        shared = {key: value for key, value in infra_env.items() if key.startswith('DEPLOY_')}
        self.assertEqual(len(shared), 6)
        for env in (mail_env, logging_env):
            self.assertEqual({key: env[key] for key in shared}, shared)
            self.assertFalse(any(key.startswith(('MAIL_DEPLOY_', 'LOGGING_DEPLOY_')) for key in env))
        self.assertEqual(mail_env['ROUNDCUBE_OAUTH_CLIENT_SECRET'], '${{ secrets.ROUNDCUBE_OAUTH_CLIENT_SECRET }}')
        self.assertEqual(logging_env['LOGGING_GRAFANA_OIDC_CLIENT_SECRET'], '${{ secrets.LOGGING_GRAFANA_OIDC_CLIENT_SECRET }}')
        infra_text = (ROOT / '.github/workflows/deploy-infra.yml').read_text()
        self.assertIn('WEBMAIL_PUBLIC_URL: ${{ vars.WEBMAIL_PUBLIC_URL }}', infra_text)
        self.assertIn('names += ["WEBMAIL_PUBLIC_URL"]', infra_text)


if __name__ == '__main__':
    os.umask(0o077)
    RUNTIME.mkdir(parents=True, exist_ok=True, mode=0o700)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeployTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    (RUNTIME / 'results.json').write_text(json.dumps({'tests': result.testsRun, 'failures': len(result.failures),
        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'errors': len(result.errors), 'real_checks': 'Compose render, OpenSSL, isolated filesystem/checkpoint rollback, network-none env and SQLite containers',
        'simulated': 'Mail service deployment/inspection, SSH/SCP and production'}, indent=2) + '\n')
    raise SystemExit(not result.wasSuccessful())
