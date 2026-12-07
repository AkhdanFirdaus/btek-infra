#!/usr/bin/env python3
"""MAIL-20/24 against disposable Keycloak and the existing btek-docs provisioning logic."""

import hashlib
import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlparse

sys.dont_write_bytecode = True
import acceptance as a


SOURCE = Path(os.environ.get('BTEK_DOCS_DIR', str(a.ROOT.parent / 'btek-docs/btek-docs-app'))).resolve()
a.RUNTIME = a.ROOT / 'mail/runtime/keycloak-provisioning'
a.PROJECT = 'btek-mail-keycloak-test'
a.ISSUER = a.SSO + '/realms/btek'
DOCS = 'https://docs.mail.test:18443'
RUNNER = a.PROJECT + '-docs'
TOKEN = None
TOKEN_EXPIRES = 0


def api(method, path='', data=None, allowed=(200, 201, 204), token=None):
    global TOKEN, TOKEN_EXPIRES
    if token is None:
        if time.time() >= TOKEN_EXPIRES:
            response = a.request(a.session(), 'POST', a.SSO + '/realms/master/protocol/openid-connect/token',
                data={'client_id': 'admin-cli', 'grant_type': 'password', 'username': 'admin',
                      'password': a.credentials()['admin']})
            a.require(response.status_code == 200, 'Fixture admin login failed')
            TOKEN = response.json()['access_token']
            TOKEN_EXPIRES = time.time() + response.json()['expires_in'] - 10
        token = TOKEN
    response = a.request(a.session(), method, a.SSO + '/admin/realms/btek' + ('/' + path if path else ''),
        headers={'Authorization': 'Bearer ' + token}, json=data)
    a.require(response.status_code in allowed, f'Fixture API {method} {path} failed ({response.status_code})')
    return response.json() if response.content else None


def client_id(name):
    values = api('GET', 'clients?clientId=' + name)
    a.require(len(values) == 1, 'Expected exactly one fixture client: ' + name)
    return values[0]['id']


def mail_provision(token=None):
    if token is None:
        api('GET')
        token = TOKEN
    (a.RUNTIME / 'admin-token').write_text(token)
    (a.RUNTIME / 'admin-token').chmod(0o600)
    env = {**os.environ, 'KEYCLOAK_ISSUER': a.ISSUER, 'WEBMAIL_PUBLIC_URL': a.WEB,
        'KEYCLOAK_CA_FILE': str(a.RUNTIME / 'tls/ca.pem'),
        'KEYCLOAK_ADMIN_TOKEN_FILE': str(a.RUNTIME / 'admin-token'),
        'ROUNDCUBE_OAUTH_CLIENT_SECRET_FILE': str(a.RUNTIME / 'client-secret')}
    # DNS mapping is local to the test process; the production CLI has no test-only URL bypass.
    code = "import runpy,sys; sys.path.insert(0,sys.argv[1]); import acceptance; runpy.run_path(sys.argv[2],run_name='__main__')"
    result = subprocess.run([sys.executable, '-B', '-c', code, str(a.ROOT / 'mail/tests'),
        str(a.ROOT / 'mail/scripts/provision-keycloak-client.py')], env=env, capture_output=True, text=True)
    (a.RUNTIME / 'mail-provision.log').write_text(result.stdout + result.stderr)
    a.require(result.returncode == 0, 'Mail provisioner failed; inspect private mail-provision.log')


def docs_provision():
    env = {**os.environ, 'PATH': str(a.RUNTIME / 'bin') + ':' + os.environ['PATH']}
    result = subprocess.run(['bash', str(a.RUNTIME / 'docs-provision.sh')], cwd=SOURCE,
        env=env, capture_output=True, text=True)
    (a.RUNTIME / 'docs-provision.log').write_text(result.stdout + result.stderr)
    a.require(result.returncode == 0, 'Original btek-docs provisioning failed; inspect private docs-provision.log')


def setup():
    a.require((SOURCE / 'scripts/provision-keycloak-realm.sh').is_file(), 'Set BTEK_DOCS_DIR to the existing btek-docs-app checkout')
    a.setup()
    realm_path = a.RUNTIME / 'realm/mail-poc.json'
    realm = json.loads(realm_path.read_text())
    realm.update({'realm': 'btek', 'clients': [], 'roles': {}, 'resetPasswordAllowed': True})
    realm.pop('clientScopes')
    realm['users'][0]['clientRoles'] = {}
    realm_path.write_text(json.dumps(realm))
    realm_path.chmod(0o644)
    (a.RUNTIME / 'client-secret').write_text(a.credentials()['client'])
    tls = a.RUNTIME / 'tls'
    ext = tls / 'extensions.cnf'
    ext.write_text(ext.read_text().replace('DNS:sso.mail.test', 'DNS:sso.mail.test,DNS:docs.mail.test'))
    a.run('openssl', 'x509', '-req', '-days', '3', '-in', str(tls / 'request.csr'), '-CA', str(tls / 'ca.pem'),
        '-CAkey', str(tls / 'ca.key'), '-CAcreateserial', '-extfile', str(ext), '-out', str(tls / 'fullchain.pem'))
    caddy = a.RUNTIME / 'Caddyfile'
    caddy.write_text(caddy.read_text() + f'''https://docs.mail.test:18443 {{
  tls /tls/fullchain.pem /tls/privkey.pem
  reverse_proxy {RUNNER}:3000
}}
''')
    overlay = a.RUNTIME / 'compose.yaml'
    overlay.write_text(overlay.read_text().replace('aliases: [sso.mail.test, webmail.mail.test]',
        'aliases: [sso.mail.test, webmail.mail.test, docs.mail.test]'))
    a.compose('up', '-d', 'keycloak', 'ingress')
    a.wait_for('Keycloak btek fixture', lambda: a.request(a.session(), 'GET', a.ISSUER + '/.well-known/openid-configuration').status_code == 200)


def start_docs():
    infra = a.RUNTIME / 'infra'
    infra.mkdir(mode=0o755)
    for name in ('.env.production', 'compose.yaml'):
        (infra / name).write_text('# Fixture discovery only; no production credentials\n')
        (infra / name).chmod(0o644)
    original = (SOURCE / 'scripts/provision-keycloak-realm.sh').read_text()
    a.require(original.count('infra_dir=/opt/infra\n') == 1, 'Unexpected docs provisioning layout')
    # Only the fixed host path changes in this private copy; all provisioning statements remain verbatim.
    (a.RUNTIME / 'docs-provision.sh').write_text(original.replace('infra_dir=/opt/infra\n', f'infra_dir={infra}\n'))
    binary = a.RUNTIME / 'bin'
    binary.mkdir(mode=0o755)
    keycloak = a.compose('ps', '-q', 'keycloak')
    # Only container discovery is substituted; every exec runs real Bun/kcadm against the fixture.
    wrapper = binary / 'docker'
    wrapper.write_text(f'''#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == compose ]]; then
  case "$*" in
    *"ps -q app") printf '%s\\n' '{RUNNER}' ;;
    *"ps -q keycloak") printf '%s\\n' '{keycloak}' ;;
    *) exit 70 ;;
  esac
elif [[ "$1" == exec ]]; then
  args=("$@")
  shift
  while [[ "$1" == -* ]]; do
    if [[ "$1" == -e ]]; then shift 2; else shift; fi
  done
  [[ "$1" == '{RUNNER}' || "$1" == '{keycloak}' ]] || exit 71
  exec /usr/bin/docker "${{args[@]}}"
else
  exit 72
fi
''')
    wrapper.chmod(0o755)
    server = a.RUNTIME / 'auth-server.ts'
    server.write_text('''import {beginLogin, finishLogin, getSession} from './fixture-auth/oidc.ts';
Bun.serve({port:3000, hostname:'0.0.0.0', async fetch(request) {
  try {
    const path = new URL(request.url).pathname;
    if (path === '/auth/login') return await beginLogin(request);
    if (path === '/auth/callback') return await finishLogin(request);
    const session = getSession(request);
    return Response.json(session ? {authenticated:true, roles:session.roles} : {authenticated:false}, {status:session?200:401});
  } catch { return new Response('Fixture auth handler failed', {status:500}); }
}});
''')
    server.chmod(0o644)
    env = {'APP_PUBLIC_URL': DOCS, 'KEYCLOAK_PUBLIC_URL': a.SSO, 'KEYCLOAK_INTERNAL_URL': a.SSO,
        'OIDC_CLIENT_ID': 'btek-docs-app', 'OIDC_CLIENT_SECRET': secrets.token_urlsafe(24),
        'AUTH_SESSION_SECRET': secrets.token_urlsafe(32), 'NODE_EXTRA_CA_CERTS': '/fixture-ca.pem'}
    (a.RUNTIME / 'docs-env').write_text('\n'.join(k+'='+v for k,v in env.items())+'\n')
    mounts = [(a.RUNTIME / 'tls/ca.pem', '/fixture-ca.pem'),
        (SOURCE / 'src/server/auth', '/app/fixture-auth'), (server, '/app/auth-server.ts')]
    command = ['docker', 'run', '-d', '--name', RUNNER, '--network', a.PROJECT + '-proxy',
        '--env-file', str(a.RUNTIME / 'docs-env'), '--workdir', '/app', '--entrypoint', 'bun']
    for source, target in mounts:
        command.extend(['-v', str(source) + ':' + target + ':ro'])
    a.run(*command, 'btek-docs-app:local', '/app/auth-server.ts')


def docs_login():
    browser = a.session()
    response = a.request(browser, 'GET', DOCS + '/auth/login')
    response = a.login_form(browser, response)
    a.require(response.status_code == 200, 'Actual btek-docs auth callback failed')
    result = response.json()
    a.require(result['authenticated'] and 'btek-docs-user' in result['roles'], 'Actual btek-docs session/role missing')
    a.require(any(c.name == 'btek_session' and c.secure for c in browser.cookies), 'Secure app session cookie missing')


def mail_tokens():
    browser = a.session()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    state = secrets.token_urlsafe(12)
    redirect = a.WEB + '/index.php/login/oauth'
    response = a.request(browser, 'GET', a.ISSUER + '/protocol/openid-connect/auth', params={
        'client_id': 'btek-roundcube', 'response_type': 'code', 'scope': 'openid email profile',
        'redirect_uri': redirect, 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256'})
    form = a.LoginForm(response.text)
    a.require(form.action, 'Mail token login form missing')
    response = a.request(browser, 'POST', form.action, allow_redirects=False,
        data={'username': 'pilot', 'password': a.credentials()['user'], 'credentialId': ''})
    query = parse_qs(urlparse(response.headers.get('Location', '')).query)
    a.require(query.get('state') == [state] and 'code' in query, 'Mail code callback/state missing')
    response = a.request(browser, 'POST', a.ISSUER + '/protocol/openid-connect/token', data={
        'client_id': 'btek-roundcube', 'client_secret': a.credentials()['client'], 'grant_type': 'authorization_code',
        'redirect_uri': redirect, 'code': query['code'][0], 'code_verifier': verifier})
    a.require(response.status_code == 200, 'Mail token exchange failed')
    return response.json()


def delegate(mail_id):
    api('PUT', data={'adminPermissionsEnabled': True})
    api('POST', 'users', {'username': 'mail-operator', 'enabled': True,
        'email': 'operator@mail.test', 'emailVerified': True, 'firstName': 'Mail', 'lastName': 'Operator',
        'credentials': [{'type': 'password', 'value': a.credentials()['user'], 'temporary': False}]})
    user = api('GET', 'users?username=mail-operator&exact=true')[0]['id']
    management = client_id('realm-management')
    roles = [api('GET', f'clients/{management}/roles/query-clients')]
    api('POST', f'users/{user}/role-mappings/clients/{management}', roles)
    permission_client = client_id('admin-permissions')
    prefix = f'clients/{permission_client}/authz/resource-server/'
    api('POST', prefix + 'policy/user', {'name': 'mail-operator-only', 'logic': 'POSITIVE', 'users': [user]})
    api('POST', prefix + 'permission/scope', {'name': 'mail-client-only', 'resourceType': 'Clients',
        'scopes': ['view', 'manage', 'map-roles-client-scope'], 'resources': [mail_id], 'policies': ['mail-operator-only']})
    response = a.request(a.session(), 'POST', a.ISSUER + '/protocol/openid-connect/token',
        data={'client_id': 'admin-cli', 'grant_type': 'password', 'username': 'mail-operator', 'password': a.credentials()['user']})
    a.require(response.status_code == 200, 'Delegated fixture login failed')
    return response.json()['access_token']


def checks():
    source_hashes = {str(path.relative_to(SOURCE)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in [SOURCE / 'scripts/provision-keycloak-realm.sh', SOURCE / 'keycloak/btek-realm.json.template',
                     SOURCE / 'src/server/auth/oidc.ts']}
    (a.RUNTIME / 'source-hashes.json').write_text(json.dumps(source_hashes, indent=2))
    start_docs()
    docs_provision()
    docs_id = client_id('btek-docs-app')
    user = api('GET', 'users?username=pilot&exact=true')[0]['id']
    docs_role = api('GET', f'clients/{docs_id}/roles/btek-docs-user')
    api('POST', f'users/{user}/role-mappings/clients/{docs_id}', [docs_role])
    docs_login()
    a.record('MAIL-24 existing btek-docs provisioning logic and actual auth handlers establish Secure role-authorized session')
    realm_before = api('GET')
    docs_before = api('GET', 'clients/' + docs_id)
    users_before = api('GET', 'users')
    mail_provision()
    mail_id = client_id('btek-roundcube')
    a.require(api('GET') == realm_before, 'Mail provisioning changed realm settings')
    a.require(api('GET', 'clients/' + docs_id) == docs_before and api('GET', 'users') == users_before, 'Mail provisioning changed app/users')
    mail_secret = api('GET', f'clients/{mail_id}/client-secret')['value']
    a.record('MAIL-20 mail creation preserves existing realm, docs client and users')
    limited = delegate(mail_id)
    realm_before = api('GET')
    for method, path, data in [('PUT', '', {'resetPasswordAllowed': True}),
            ('PUT', 'clients/' + docs_id, {'name': 'forbidden'}), ('PUT', 'users/' + user, {'enabled': False}),
            ('GET', f'clients/{docs_id}/client-secret', None)]:
        response = a.request(a.session(), method, a.SSO + '/admin/realms/btek' + ('/' + path if path else ''),
            headers={'Authorization': 'Bearer ' + limited}, json=data)
        a.require(response.status_code == 403, 'Delegated token can mutate unrelated resources')
    a.record('MAIL-20 FGAP denies realm/docs-client/user writes and reading the docs secret')
    api('DELETE', f'clients/{mail_id}/roles/mail-user')
    (a.RUNTIME / 'client-secret').write_text(secrets.token_urlsafe(24))
    mail_provision(limited)
    a.require(api('GET', f'clients/{mail_id}/roles/mail-user')['name'] == 'mail-user', 'Delegated role creation failed')
    a.require(api('GET', f'clients/{mail_id}/client-secret')['value'] == mail_secret, 'Rerun rotated mail secret')
    baseline = api('GET', 'clients/' + mail_id)
    mappers = api('GET', f'clients/{mail_id}/protocol-mappers/models')
    mail_provision(limited)
    a.require(api('GET', 'clients/' + mail_id) == baseline and api('GET', f'clients/{mail_id}/protocol-mappers/models') == mappers,
        'Mail rerun changed client or mapper identities')
    a.require(api('GET') == realm_before and api('GET', 'clients/' + docs_id) == docs_before, 'Mail rerun changed realm/docs client')
    a.record('MAIL-20 delegated role repair/reruns preserve secret, client/mapper UUIDs, realm and docs client')
    for turn in range(2):
        docs_provision()
        a.require(api('GET', 'clients/' + mail_id) == baseline, 'Docs provisioning changed mail client')
        mail_provision(delegate_token())
        a.require(api('GET', 'clients/' + docs_id) == docs_before, 'Mail changed docs client after docs rerun')
        docs_login()
    a.record('MAIL-24 docs/mail alternation twice preserves both clients and actual btek-docs login')
    mail_role = api('GET', f'clients/{mail_id}/roles/mail-user')
    api('POST', f'users/{user}/role-mappings/clients/{mail_id}', [mail_role])
    a.start()
    a.direct_tokens = mail_tokens
    browser, _ = a.web_login()
    a.web_send(browser)
    a.record('MAIL-20 provisioned mail client works with actual Roundcube SSO, inbox and SMTP OAuth')
    docs_login()
    a.record('MAIL-24 btek-docs login still works after Roundcube mail flow')
    for name, digest in source_hashes.items():
        a.require(hashlib.sha256((SOURCE / name).read_bytes()).hexdigest() == digest, 'Source changed during regression test')
    a.record('MAIL-24 original provisioner, realm template and auth source hashes unchanged')


def delegate_token():
    response = a.request(a.session(), 'POST', a.ISSUER + '/protocol/openid-connect/token',
        data={'client_id': 'admin-cli', 'grant_type': 'password', 'username': 'mail-operator', 'password': a.credentials()['user']})
    a.require(response.status_code == 200, 'Delegated token renewal failed')
    return response.json()['access_token']


if __name__ == '__main__':
    os.umask(0o077)
    action = sys.argv[1] if len(sys.argv) > 1 else 'run'
    if action == 'cleanup':
        # This name is fixed to the disposable runner; no other app containers are touched.
        subprocess.run(['docker', 'rm', '-f', RUNNER], capture_output=True)
        a.require(a.RUNTIME.resolve() == a.ROOT / 'mail/runtime/keycloak-provisioning', 'Unexpected cleanup path')
        if (a.RUNTIME / 'compose.yaml').exists():
            a.compose('down', '--volumes', '--remove-orphans')
        if a.RUNTIME.exists():
            shutil.rmtree(a.RUNTIME)
        print('Removed only MAIL-20/24 disposable project and private runtime', flush=True)
    elif action == 'run':
        a.require(not a.RUNTIME.exists(), 'Use cleanup before a fresh run')
        try:
            setup()
            checks()
            a.SUITE_COMPLETE = True
        except Exception as error:
            a.RESULTS.append({'check': 'MAIL-20/24 suite', 'status': 'FAIL', 'error_type': type(error).__name__})
            print('FAIL ' + (str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__), file=sys.stderr)
            sys.exit(1)
        finally:
            if a.RUNTIME.exists():
                a.report()
                if (a.RUNTIME / 'compose.yaml').exists():
                    a.compose('stop')
            subprocess.run(['docker', 'stop', RUNNER], capture_output=True)
    else:
        raise SystemExit('Usage: keycloak-provisioning.py [run|cleanup]')
