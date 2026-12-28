#!/usr/bin/env python3
"""Disposable MAIL-12/31 integration test. Requires Docker, openssl, requests, cryptography."""

import base64
import hashlib
import imaplib
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import socket
import ssl
import subprocess
import sys
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'mail/runtime/acceptance'
PROJECT = 'btek-mail-acceptance'
WEB = 'https://webmail.mail.test:18443'
SSO = 'https://sso.mail.test:18443'
ISSUER = SSO + '/realms/mail-poc'
EMAIL = 'pilot@mail.test'
RESULTS = []
SUITE_COMPLETE = False
ORIGINAL_DNS = socket.getaddrinfo


def local_dns(host, *args, **kwargs):
    # Only the harness resolves reserved .test names to its loopback ingress.
    return ORIGINAL_DNS('127.0.0.1' if str(host).endswith('.mail.test') else host, *args, **kwargs)


socket.getaddrinfo = local_dns


def run(*args, stdin=None):
    result = subprocess.run(args, input=stdin, text=True, capture_output=True)
    if result.returncode:
        # Command arguments and output can contain disposable credentials/tokens.
        raise RuntimeError(f'{args[0]} failed (exit {result.returncode}); inspect local runtime privately')
    return result.stdout.strip()


def compose(*args, stdin=None):
    return run('docker', 'compose', '--env-file', str(RUNTIME / 'mail.env'),
               '-p', PROJECT, '-f', str(ROOT / 'mail/compose.yaml'),
               '-f', str(RUNTIME / 'compose.yaml'), *args, stdin=stdin)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def record(name, **details):
    RESULTS.append({'check': name, 'status': 'PASS', **details})
    print('PASS ' + name + (' ' + json.dumps(details) if details else ''), flush=True)


def wait_for(label, check, seconds=180):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if check():
                return
        except (requests.RequestException, RuntimeError, OSError):
            pass
        time.sleep(2)
    raise RuntimeError('Timed out waiting for ' + label)


def session():
    value = requests.Session()
    value.trust_env = False
    value.verify = str(RUNTIME / 'tls/ca.pem')
    return value


def request(client, method, url, **kwargs):
    return client.request(method, url, timeout=15, **kwargs)


def claims(token):
    return json.loads(base64.urlsafe_b64decode(token.split('.')[1] + '=='))


class LoginForm(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.action = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('id') == 'kc-form-login':
            self.action = attrs['action']


def setup():
    require(not RUNTIME.exists(), 'Runtime exists; run cleanup first (only disposable acceptance state is removed)')
    RUNTIME.mkdir(parents=True, mode=0o700)
    os.chmod(RUNTIME, 0o700)
    for name in ('tls', 'config', 'keys', 'realm', 'roundcube'):
        (RUNTIME / name).mkdir()
    values = {'admin': secrets.token_urlsafe(24), 'user': secrets.token_urlsafe(24),
              'client': secrets.token_urlsafe(24), 'mailbox': secrets.token_urlsafe(24)}
    (RUNTIME / 'credentials.json').write_text(json.dumps(values))
    tls = RUNTIME / 'tls'
    run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '3',
        '-addext', 'keyUsage=critical,keyCertSign,cRLSign',
        '-subj', '/CN=Mail acceptance CA', '-keyout', str(tls / 'ca.key'), '-out', str(tls / 'ca.pem'))
    run('openssl', 'req', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=mail.mail.test',
        '-keyout', str(tls / 'privkey.pem'), '-out', str(tls / 'request.csr'))
    (tls / 'extensions.cnf').write_text('subjectAltName=DNS:mail.mail.test,DNS:webmail.mail.test,DNS:sso.mail.test\nextendedKeyUsage=serverAuth\n'
        'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n'
        'subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n')
    run('openssl', 'x509', '-req', '-days', '3', '-in', str(tls / 'request.csr'),
        '-CA', str(tls / 'ca.pem'), '-CAkey', str(tls / 'ca.key'), '-CAcreateserial',
        '-extfile', str(tls / 'extensions.cnf'), '-out', str(tls / 'fullchain.pem'))
    for key in tls.glob('*.key'):
        key.chmod(0o600)
    (tls / 'privkey.pem').chmod(0o600)
    (RUNTIME / 'mail.env').write_text('\n'.join([
        'MAIL_HOSTNAME=mail.mail.test', 'MAIL_PUBLIC_IPV4=127.0.0.1',
        'MAIL_POSTMASTER_ADDRESS=postmaster@mail.test', f'KEYCLOAK_ISSUER={ISSUER}',
        f'MAIL_CONFIG_DIR={RUNTIME}/config', f'MAIL_TLS_DIR={tls}', f'MAIL_JWKS_DIR={RUNTIME}/keys',
        'ROUNDCUBE_DES_KEY=' + secrets.token_hex(12), 'ROUNDCUBE_OAUTH_CLIENT_SECRET=' + values['client'],
        'KC_BOOTSTRAP_ADMIN_PASSWORD=' + values['admin'], '']) )
    mapper = lambda name, kind, config: {'name': name, 'protocol': 'openid-connect',
                                       'protocolMapper': kind, 'config': config}
    mappers = [
        mapper('subject', 'oidc-sub-mapper', {'access.token.claim': 'true', 'introspection.token.claim': 'true'}),
        mapper('email', 'oidc-usermodel-property-mapper', {'user.attribute': 'email', 'claim.name': 'email',
            'jsonType.label': 'String', 'id.token.claim': 'true', 'access.token.claim': 'true', 'userinfo.token.claim': 'true'}),
        mapper('verified', 'oidc-usermodel-property-mapper', {'user.attribute': 'emailVerified', 'claim.name': 'email_verified',
            'jsonType.label': 'boolean', 'id.token.claim': 'true', 'access.token.claim': 'true', 'userinfo.token.claim': 'true'}),
        mapper('mail-access', 'oidc-usermodel-client-role-mapper', {'usermodel.clientRoleMapping.clientId': 'btek-roundcube',
            'claim.name': 'mail_access', 'jsonType.label': 'String', 'multivalued': 'false', 'access.token.claim': 'true'}),
    ]
    realm = {'realm': 'mail-poc', 'enabled': True, 'sslRequired': 'external', 'registrationAllowed': False,
        'accessTokenLifespan': 45, 'ssoSessionIdleTimeout': 600, 'ssoSessionMaxLifespan': 900,
        'eventsEnabled': True, 'eventsExpiration': 3600,
        'clientScopes': [{'name': name, 'protocol': 'openid-connect'} for name in ('email', 'profile')],
        'roles': {'client': {'btek-roundcube': [{'name': 'mail-user'}]}},
        'clients': [{'clientId': 'btek-roundcube', 'enabled': True, 'protocol': 'openid-connect',
            'publicClient': False, 'secret': values['client'], 'standardFlowEnabled': True,
            'directAccessGrantsEnabled': False, 'serviceAccountsEnabled': False, 'implicitFlowEnabled': False,
            'redirectUris': [WEB + '/index.php/login/oauth', WEB + '/probe'], 'webOrigins': [WEB],
            'attributes': {'pkce.code.challenge.method': 'S256', 'post.logout.redirect.uris': WEB + '/*'},
            'defaultClientScopes': ['email', 'profile'], 'protocolMappers': mappers}],
        'users': [{'username': 'pilot', 'email': EMAIL, 'emailVerified': True, 'enabled': True,
            'firstName': 'Mail', 'lastName': 'Pilot',
            'credentials': [{'type': 'password', 'value': values['user'], 'temporary': False}],
            'clientRoles': {'btek-roundcube': ['mail-user']}}]}
    (RUNTIME / 'realm/mail-poc.json').write_text(json.dumps(realm))
    (RUNTIME / 'oauth2-local.conf.ext').write_text(
        (ROOT / 'mail/config/dms/oauth2-local.conf.ext').read_text().replace('https://sso.bteklabs.com/realms/btek', ISSUER))
    for path in (ROOT / 'mail/config/roundcube').glob('*.php'):
        (RUNTIME / 'roundcube' / path.name).write_text(path.read_text())
    (RUNTIME / 'roundcube/zz-poc.inc.php').write_text("""<?php
$config['trusted_host_patterns'] = ['^webmail\\.mail\\.test$'];
$config['imap_conn_options']['ssl']['cafile'] = '/run/poc-ca.pem';
$config['smtp_conn_options']['ssl']['cafile'] = '/run/poc-ca.pem';
""")
    (RUNTIME / 'ca.ini').write_text('openssl.cafile=/run/poc-ca.pem\ncurl.cainfo=/run/poc-ca.pem\n')
    (RUNTIME / 'Caddyfile').write_text('''{
  admin off
  auto_https disable_redirects
}
https://sso.mail.test:18443 {
  tls /tls/fullchain.pem /tls/privkey.pem
  reverse_proxy keycloak:8080
}
https://webmail.mail.test:18443 {
  tls /tls/fullchain.pem /tls/privkey.pem
  handle /probe {
    respond "Authorization callback probe"
  }
  handle {
    reverse_proxy btek-mail-roundcube:80
  }
}
''')
    # Replace all explicitly named production resources, not only the Compose project name.
    (RUNTIME / 'compose.yaml').write_text(f'''services:
  mailserver:
    restart: "no"
    ports: !override
      - "127.0.0.1:11993:993"
      - "127.0.0.1:11587:587"
    volumes:
      - {RUNTIME}/oauth2-local.conf.ext:/tmp/docker-mailserver/oauth2-local.conf.ext:ro
  roundcube:
    restart: "no"
    volumes:
      - {RUNTIME}/roundcube:/var/roundcube/config:ro
      - {RUNTIME}/ca.ini:/usr/local/etc/php/conf.d/poc-ca.ini:ro
      - {tls}/ca.pem:/run/poc-ca.pem:ro
  keycloak:
    image: quay.io/keycloak/keycloak@sha256:3f3c5f8e03c614774b4bd9173b88391fefa4153bfc010d8012d59ad825377332
    command: [start-dev, --import-realm]
    environment:
      KC_BOOTSTRAP_ADMIN_USERNAME: admin
      KC_BOOTSTRAP_ADMIN_PASSWORD: ${{KC_BOOTSTRAP_ADMIN_PASSWORD}}
      KC_HOSTNAME: {SSO}
      KC_PROXY_HEADERS: xforwarded
      KC_HTTP_ENABLED: "true"
    volumes:
      - {RUNTIME}/realm:/opt/keycloak/data/import:ro
    networks: [proxy]
  ingress:
    image: caddy:2.11.7-alpine
    ports: ["127.0.0.1:18443:18443"]
    volumes:
      - {RUNTIME}/Caddyfile:/etc/caddy/Caddyfile:ro
      - {tls}:/tls:ro
    networks:
      proxy:
        aliases: [sso.mail.test, webmail.mail.test]
networks:
  app_smtp:
    name: {PROJECT}-apps
  mail:
    name: {PROJECT}-mail
  proxy:
    name: {PROJECT}-proxy
    external: false
volumes:
  mail_data:
    name: {PROJECT}-data
  mail_state:
    name: {PROJECT}-state
  mail_logs:
    name: {PROJECT}-logs
  roundcube_db:
    name: {PROJECT}-roundcube-db
''')
    (RUNTIME / 'realm').chmod(0o755)
    (RUNTIME / 'roundcube').chmod(0o755)
    for path in (RUNTIME / 'roundcube').glob('*.php'):
        path.chmod(0o644)
    for path in ('realm/mail-poc.json', 'tls/ca.pem', 'ca.ini'):
        (RUNTIME / path).chmod(0o644)


def start():
    compose('config', '--quiet')
    model = json.loads(compose('config', '--format', 'json'))
    require(all(v['name'].startswith(PROJECT) for v in model['volumes'].values()), 'Production volume name in test model')
    require(all(v['name'].startswith(PROJECT) for v in model['networks'].values()), 'Production network name in test model')
    require(all(p.get('host_ip') == '127.0.0.1' for s in model['services'].values() for p in s.get('ports', [])), 'Non-loopback binding')
    record('MAIL-31 isolated Compose: separate volumes/networks and loopback-only ports')
    compose('up', '-d', 'keycloak', 'ingress')
    client = session()
    wait_for('Keycloak realm HTTPS discovery', lambda: request(client, 'GET', ISSUER + '/.well-known/openid-configuration').status_code == 200)
    jwks = request(client, 'GET', ISSUER + '/protocol/openid-connect/certs').json()
    for key in jwks['keys']:
        if key.get('alg') == 'RS256':
            decode = lambda x: int.from_bytes(base64.urlsafe_b64decode(x + '=='), 'big')
            public = rsa.RSAPublicNumbers(decode(key['e']), decode(key['n'])).public_key()
            path = RUNTIME / 'keys/btek-roundcube/RS256' / key['kid']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
            path.chmod(0o644)
    for path in [RUNTIME / 'keys', *(RUNTIME / 'keys').rglob('*')]:
        if path.is_dir():
            path.chmod(0o755)
    credentials = json.loads((RUNTIME / 'credentials.json').read_text())
    compose('run', '--rm', '--no-deps', 'mailserver', 'setup', 'email', 'add', EMAIL, credentials['mailbox'])
    compose('up', '-d', 'mailserver', 'roundcube')
    wait_for('DMS and Roundcube', lambda: 'healthy' in compose('ps', '--format', 'json') and request(client, 'GET', WEB).status_code == 200)
    wait_for('IMAPS', lambda: tls_port(11993))
    record('MAIL-31 HTTPS ingress and IMAPS ready with CA/hostname verification')


def tls_port(port):
    with socket.create_connection(('127.0.0.1', port), timeout=3) as raw:
        with ssl.create_default_context(cafile=str(RUNTIME / 'tls/ca.pem')).wrap_socket(raw, server_hostname='mail.mail.test'):
            return True


def credentials():
    return json.loads((RUNTIME / 'credentials.json').read_text())


def login_form(client, response):
    form = LoginForm(response.text)
    require(form.action is not None, 'Keycloak login form missing')
    return request(client, 'POST', form.action, data={'username': 'pilot', 'password': credentials()['user'], 'credentialId': ''})


def web_login():
    client = session()
    response = login_form(client, request(client, 'GET', WEB + '/'))
    require(web_state(client)['logged_in'], 'Roundcube did not create an authenticated session')
    require('mail' in response.text and 'Inbox' in response.text, 'Inbox page missing')
    return client, response


def web_state(client):
    sid = next((c.value for c in client.cookies if c.name == 'roundcube_sessid'), '')
    code = '''<?php
session_start();
$files = glob('/var/roundcube/db/*.db');
$db = new PDO('sqlite:' . $files[0]);
$query = $db->prepare('SELECT vars FROM session WHERE sess_id = ?');
$query->execute([SID]);
$vars = $query->fetchColumn();
if ($vars) { session_decode(base64_decode($vars)); }
$token = $_SESSION['oauth_token'] ?? [];
echo json_encode(['logged_in' => isset($_SESSION['user_id']),
    'created' => $token['created_at'] ?? null, 'expires' => $token['expires'] ?? null,
    'refresh_expires' => $token['refresh_expires'] ?? null]);
session_abort();
'''.replace('SID', json.dumps(sid))
    return json.loads(compose('exec', '-T', 'roundcube', 'php', stdin=code))


def direct_tokens():
    client = session()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    state = secrets.token_urlsafe(12)
    redirect = WEB + '/probe'
    response = request(client, 'GET', ISSUER + '/protocol/openid-connect/auth', params={
        'client_id': 'btek-roundcube', 'response_type': 'code', 'scope': 'openid email profile',
        'redirect_uri': redirect, 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256'})
    response = login_form(client, response)
    query = parse_qs(urlparse(response.url).query)
    require(query.get('state') == [state] and 'code' in query, 'Authorization Code + PKCE did not return code/state')
    result = request(client, 'POST', ISSUER + '/protocol/openid-connect/token', data={
        'client_id': 'btek-roundcube', 'client_secret': credentials()['client'], 'grant_type': 'authorization_code',
        'redirect_uri': redirect, 'code': query['code'][0], 'code_verifier': verifier})
    require(result.status_code == 200, 'Code exchange failed')
    return result.json()


def refresh(tokens):
    return request(session(), 'POST', ISSUER + '/protocol/openid-connect/token', data={
        'client_id': 'btek-roundcube', 'client_secret': credentials()['client'],
        'grant_type': 'refresh_token', 'refresh_token': tokens['refresh_token']})


def admin(method, path, **kwargs):
    client = session()
    response = request(client, 'POST', SSO + '/realms/master/protocol/openid-connect/token',
        data={'client_id': 'admin-cli', 'grant_type': 'password', 'username': 'admin', 'password': credentials()['admin']})
    require(response.status_code == 200, 'Disposable Keycloak admin authentication failed')
    response = request(client, method, SSO + '/admin/realms/mail-poc/' + path,
        headers={'Authorization': 'Bearer ' + response.json()['access_token']}, **kwargs)
    require(response.status_code < 300, 'Disposable Keycloak admin operation failed')
    return response


def imap_login(token, allowed=True):
    connection = imaplib.IMAP4_SSL('mail.mail.test', 11993,
        ssl_context=ssl.create_default_context(cafile=str(RUNTIME / 'tls/ca.pem')), timeout=10)
    payload = f'user={EMAIL}\x01auth=Bearer {token}\x01\x01'.encode()
    first = True

    def respond(challenge):
        nonlocal first
        value = payload if first else b''
        first = False
        return value

    try:
        connection.authenticate('XOAUTH2', respond)
    except imaplib.IMAP4.error:
        connection.shutdown()
        require(not allowed, 'IMAP rejected a valid token')
        return None
    require(allowed, 'IMAP accepted a forbidden token')
    require(connection.select('INBOX')[0] == 'OK', 'Cannot open inbox')
    return connection


def wait_until(epoch):
    while time.time() <= epoch:
        time.sleep(min(1, epoch - time.time() + 0.05))


def csrf(response):
    token = re.search(r'"request_token"\s*:\s*"([^"]+)"', response.text)
    require(token is not None, 'Roundcube CSRF token missing')
    return token.group(1)


class ComposeFields(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.fields = {}
        self.sender = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('name'):
            self.fields[attrs['name']] = attrs.get('value', '')
        if tag == 'select':
            self.sender = attrs.get('name') == '_from'
        if tag == 'option' and self.sender and ('_from' not in self.fields or 'selected' in attrs):
            self.fields['_from'] = attrs['value']

    def handle_endtag(self, tag):
        if tag == 'select':
            self.sender = False


def web_send(client):
    response = request(client, 'GET', WEB + '/?_task=mail&_action=compose')
    fields = ComposeFields(response.text).fields
    require(fields.get('_id') and fields.get('_from'), 'Compose identifier/sender missing')
    subject = 'MAIL-12-web-' + secrets.token_hex(6)
    fields.update({'_task': 'mail', '_action': 'send', '_token': csrf(response),
        '_to': EMAIL, '_subject': subject, '_message': 'Roundcube OAuth send after refresh', '_is_html': '0'})
    before = web_state(client)
    wait_until(before['expires'] + 1)
    response = request(client, 'POST', WEB + '/?_task=mail&_action=send', data=fields)
    require(response.status_code == 200, 'Roundcube send request failed')
    after = web_state(client)
    require(after['created'] > before['created'], 'Send did not trigger expired-token refresh')
    connection = imap_login(direct_tokens()['access_token'])

    def delivered():
        connection.select('INBOX')
        return bool(connection.search(None, 'HEADER', 'Subject', subject)[1][0])

    try:
        wait_for('Roundcube-sent message', delivered, seconds=30)
    finally:
        connection.logout()
    record('MAIL-12 Roundcube compose/send automatically refreshes token and delivers SMTP OAuth message')


def test_basic():
    client, response = web_login()
    record('MAIL-12 Roundcube SSO Authorization Code + PKCE and inbox over verified HTTPS')
    token = direct_tokens()
    require(claims(token['access_token']).get('mail_access') == 'mail-user', 'Mail role missing from token')
    connection = imap_login(token['access_token'])
    subject = 'MAIL-12-' + secrets.token_hex(6)
    with smtplib.SMTP('mail.mail.test', 11587, timeout=15) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context(cafile=str(RUNTIME / 'tls/ca.pem')))
        smtp.ehlo()
        smtp.auth('XOAUTH2', lambda challenge=None: f'user={EMAIL}\x01auth=Bearer {token["access_token"]}\x01\x01')
        require(not smtp.sendmail(EMAIL, [EMAIL], f'From: {EMAIL}\r\nTo: {EMAIL}\r\nSubject: {subject}\r\n\r\nOAuth test\r\n'), 'SMTP recipient refused')

    def delivered():
        connection.select('INBOX')
        return bool(connection.search(None, 'HEADER', 'Subject', subject)[1][0])

    wait_for('SMTP message in inbox', delivered, seconds=30)
    connection.logout()
    record('MAIL-12 SMTP XOAUTH2 STARTTLS send and IMAP verified TLS receive')
    before = web_state(client)
    wait_until(before['expires'] + 1)
    response = request(client, 'GET', WEB + '/?_task=mail')
    after = web_state(client)
    require(after['logged_in'] and after['created'] > before['created'], 'Roundcube did not automatically refresh')
    record('MAIL-12 automatic Roundcube refresh on IMAP request',
        token_ttl_seconds=token['expires_in'], refresh_due_seconds=before['expires'] - before['created'],
        observed_refresh_seconds=after['created'] - before['created'])
    web_send(client)
    response = request(client, 'GET', WEB + '/?_task=logout')
    require(response.status_code == 403, 'Logout without CSRF was not rejected')
    require(web_state(client)['logged_in'], 'CSRF rejection destroyed authenticated session')
    response = request(client, 'GET', WEB + '/?_task=mail')
    response = request(client, 'GET', WEB + '/?' + urlencode({'_task': 'logout', '_token': csrf(response)}))
    require(not web_state(client)['logged_in'], 'Roundcube local session survived logout')
    prompt = request(client, 'GET', ISSUER + '/protocol/openid-connect/auth', params={
        'client_id': 'btek-roundcube', 'response_type': 'code', 'scope': 'openid',
        'redirect_uri': WEB + '/probe', 'prompt': 'none', 'state': 'logout-check',
        'code_challenge': 'a' * 43, 'code_challenge_method': 'S256'})
    require(parse_qs(urlparse(prompt.url).query).get('error') == ['login_required'], 'Keycloak SSO session survived Roundcube logout')
    record('MAIL-12 logout rejects missing CSRF; UI logout ends local and Keycloak SSO sessions')


def test_network():
    run('docker', 'compose', '--env-file', str(ROOT / '.env.example'), '-f', str(ROOT / 'compose.yaml'), 'config', '--quiet')
    production = json.loads(run('docker', 'compose', '--env-file', str(ROOT / 'mail/.env.example'),
        '-f', str(ROOT / 'mail/compose.yaml'), 'config', '--format', 'json'))
    require(set(production['services']['mailserver']['networks']) == {'mail', 'app_smtp'}, 'DMS network mismatch')
    require(production['networks']['app_smtp']['internal'], 'Application SMTP network must be internal')
    require(set(production['services']['roundcube']['networks']) == {'mail', 'proxy'}, 'Roundcube network mismatch')
    published = [(name, p['target']) for name, service in production['services'].items() for p in service.get('ports', [])]
    require(published == [('mailserver', 25)], 'Unexpected production mail ports')
    run('docker', 'run', '--rm', '--network', 'none', '-v', str(ROOT / 'Caddyfile') + ':/etc/caddy/Caddyfile:ro',
        '-e', 'KEYCLOAK_PUBLIC_URL=https://sso.bteklabs.com', '-e', 'RUSTFS_S3_PUBLIC_URL=https://s3.bteklabs.com',
        '-e', 'RUSTFS_CONSOLE_PUBLIC_URL=https://storage.bteklabs.com',
        'caddy:2.11.7-alpine', 'caddy', 'adapt', '--config', '/etc/caddy/Caddyfile', '--validate')
    for name, expected in [('mailserver', {PROJECT + '-mail', PROJECT + '-apps'}), ('roundcube', {PROJECT + '-mail', PROJECT + '-proxy'})]:
        container = json.loads(run('docker', 'inspect', compose('ps', '-q', name)))[0]
        require(set(container['NetworkSettings']['Networks']) == expected, 'Unexpected runtime network for ' + name)
    record('MAIL-31 infra/mail Compose and production Caddy validate; runtime networks match isolation model')
    output = compose('exec', '-T', 'mailserver', 'doveconf', '-h', 'auth_cache_size')
    require(output == '0', 'Unexpected Dovecot authentication cache')
    record('MAIL-12 Dovecot auth cache disabled', auth_cache_size=output)
    checks = '''<?php
$url = getenv('KEYCLOAK_ISSUER') . '/.well-known/openid-configuration';
$data = file_get_contents($url);
if (!$data || !isset(json_decode($data, true)['end_session_endpoint'])) { exit(1); }
$socket = stream_socket_client('ssl://mail.mail.test:993', $errno, $error, 10,
    STREAM_CLIENT_CONNECT, stream_context_create(['ssl' => ['cafile' => '/run/poc-ca.pem', 'verify_peer' => true, 'verify_peer_name' => true]]));
if (!$socket) { exit(2); }
fclose($socket);
echo 'HTTPS discovery/logout endpoint and IMAPS verified';
'''
    compose('exec', '-T', 'roundcube', 'php', stdin=checks)
    record('MAIL-31 Roundcube to issuer HTTPS discovery and DMS IMAPS across isolated networks')
    # Mail network intentionally keeps egress; this probes public DNS/HTTPS without changing the realm.
    compose('exec', '-T', 'mailserver', 'curl', '--fail', '--silent', '--output', '/dev/null',
        'https://sso.bteklabs.com/realms/btek/.well-known/openid-configuration')
    record('MAIL-31 DMS public DNS and HTTPS egress to production discovery (read-only)')


def test_revocation():
    user = admin('GET', 'users', params={'username': 'pilot', 'exact': 'true'}).json()[0]['id']
    client_id = admin('GET', 'clients', params={'clientId': 'btek-roundcube'}).json()[0]['id']
    role = admin('GET', f'clients/{client_id}/roles/mail-user').json()
    role_path = f'users/{user}/role-mappings/clients/{client_id}'
    client, _ = web_login()
    token = direct_tokens()
    held = imap_login(token['access_token'])
    admin('DELETE', role_path, json=[role])
    try:
        imap_login(token['access_token']).logout()
        refreshed = refresh(token)
        require(refreshed.status_code == 200, 'Role removal unexpectedly prevented token refresh')
        require(claims(refreshed.json()['access_token']).get('mail_access') != 'mail-user', 'Revoked role still in new token')
        imap_login(refreshed.json()['access_token'], allowed=False)
        before = web_state(client)
        wait_until(before['expires'] + 1)
        request(client, 'GET', WEB + '/?_task=mail')
        after = web_state(client)
        require(after['created'] > before['created'], 'Roundcube role-removal refresh not exercised')
        wait_until(claims(token['access_token'])['exp'] + 1)
        imap_login(token['access_token'], allowed=False)
        require(held.noop()[0] == 'OK', 'Established IMAP session ended on token expiration')
        record('MAIL-12 role removal rejects refreshed tokens; old token expires; established IMAP survives',
            old_token_ttl_seconds=token['expires_in'], roundcube_session_retained=after['logged_in'])
        compose('exec', '-T', 'mailserver', 'doveadm', 'kick', EMAIL)
        try:
            held.noop()
        except (imaplib.IMAP4.error, OSError):
            pass
        else:
            raise AssertionError('doveadm kick did not disconnect established IMAP')
        record('MAIL-12 doveadm kick terminates established IMAP session')
    finally:
        admin('POST', role_path, json=[role])
        held.shutdown()

    client, _ = web_login()
    token = direct_tokens()
    admin('PUT', f'users/{user}', json={'enabled': False})
    try:
        imap_login(token['access_token']).logout()
        require(refresh(token).status_code == 400, 'Disabled user refresh not rejected')
        before = web_state(client)
        wait_until(before['expires'] + 1)
        request(client, 'GET', WEB + '/?_task=mail')
        require(not web_state(client)['logged_in'], 'Roundcube session survived refresh 4xx')
        record('MAIL-12 disabled user: old JWT accepted until expiry, refresh 400 destroys Roundcube session')
    finally:
        admin('PUT', f'users/{user}', json={'enabled': True})

    client, _ = web_login()
    admin('POST', f'users/{user}/logout')
    before = web_state(client)
    wait_until(before['expires'] + 1)
    request(client, 'GET', WEB + '/?_task=mail')
    require(not web_state(client)['logged_in'], 'Keycloak logout did not invalidate Roundcube refresh')
    record('MAIL-12 Keycloak admin logout: next refresh ends Roundcube session')


def test_outage():
    client, _ = web_login()
    token = direct_tokens()
    before = web_state(client)
    compose('stop', 'keycloak')
    try:
        imap_login(token['access_token']).logout()
        request(client, 'GET', WEB + '/?_task=mail')
        require(web_state(client)['logged_in'], 'Valid session unexpectedly ended immediately on outage')
        wait_until(before['expires'] + 1)
        request(client, 'GET', WEB + '/?_task=mail')
        state = web_state(client)
        require(state['logged_in'] and state['created'] == before['created'], 'Outage did not retain unrefreshed session')
        wait_until(claims(token['access_token'])['exp'] + 1)
        imap_login(token['access_token'], allowed=False)
        request(client, 'GET', WEB + '/?_task=mail')
        require(web_state(client)['created'] == before['created'], 'Token refreshed during outage')
        record('MAIL-12 Keycloak outage: valid JWT works, refresh fails, session retained, expired JWT rejected')
    finally:
        compose('start', 'keycloak')
        probe = session()
        wait_for('Keycloak recovery', lambda: request(probe, 'GET', ISSUER + '/.well-known/openid-configuration').status_code == 200)
    request(client, 'GET', WEB + '/?_task=mail')
    state = web_state(client)
    require(state['logged_in'] and state['created'] > before['created'], 'Roundcube did not recover after transient outage')
    record('MAIL-12 Roundcube retries refresh and recovers after Keycloak restart')


def report():
    (RUNTIME / 'results.json').write_text(json.dumps({'timestamp_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'scope': 'isolated local WSL; no production deployment', 'suite_complete': SUITE_COMPLETE,
        'checks': RESULTS}, indent=2) + '\n')


def tests():
    global SUITE_COMPLETE
    for check in (test_network, test_basic, test_revocation, test_outage):
        try:
            check()
        except Exception as error:
            RESULTS.append({'check': check.__name__, 'status': 'FAIL', 'error_type': type(error).__name__})
            raise
    SUITE_COMPLETE = True


def cleanup():
    import shutil
    require(RUNTIME.resolve() == ROOT / 'mail/runtime/acceptance', 'Unexpected cleanup path')
    if (RUNTIME / 'compose.yaml').exists():
        compose('down', '--volumes', '--remove-orphans')
    if RUNTIME.exists():
        shutil.rmtree(RUNTIME)
    print('Removed only disposable acceptance project and runtime', flush=True)


if __name__ == '__main__':
    os.umask(0o077)
    action = sys.argv[1] if len(sys.argv) > 1 else 'run'
    if action == 'cleanup':
        cleanup()
    elif action == 'run':
        if RUNTIME.exists():
            raise SystemExit('Runtime already exists; use cleanup before run (existing evidence retained)')
        try:
            setup()
            start()
            tests()
        except Exception as error:
            # Do not print exception URLs/arguments, which may include OAuth codes.
            reason = str(error) if isinstance(error, (AssertionError, RuntimeError)) else 'inspect private runtime state'
            print('FAIL ' + type(error).__name__ + ': ' + reason, file=sys.stderr)
            sys.exit(1)
        finally:
            if RUNTIME.exists():
                report()
                if (RUNTIME / 'compose.yaml').exists():
                    compose('stop')
    else:
        raise SystemExit('Usage: acceptance.py [run|cleanup]')
