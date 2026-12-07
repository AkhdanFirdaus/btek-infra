#!/usr/bin/env python3
"""Reconcile only btek-roundcube in an existing btek realm; secrets come from files."""

import json
import os
from pathlib import Path
import ssl
import stat
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener


CLIENT = 'btek-roundcube'
ROLE = 'mail-user'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def secret_file(variable):
    path = Path(os.environ[variable])
    require(path.is_file() and not stat.S_IMODE(path.stat().st_mode) & 0o077,
            variable + ' must point to an owner-only file (mode 600 or 400)')
    value = path.read_text().strip()
    require(bool(value) and not any(c.isspace() for c in value), variable + ' contains an invalid secret')
    return value


def https_url(value, name):
    parsed = urlparse(value)
    require(parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password
            and not parsed.query and not parsed.fragment, name + ' must be a plain HTTPS URL')
    return value.rstrip('/')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Admin:
    def __init__(self):
        issuer = https_url(os.environ['KEYCLOAK_ISSUER'], 'KEYCLOAK_ISSUER')
        require(urlparse(issuer).path.endswith('/realms/btek'), 'Expected existing realm btek')
        self.base = issuer[:-len('/realms/btek')] + '/admin/realms/btek/'
        self.token = secret_file('KEYCLOAK_ADMIN_TOKEN_FILE')
        context = ssl.create_default_context(cafile=os.environ.get('KEYCLOAK_CA_FILE'))
        self.http = build_opener(ProxyHandler({}), HTTPSHandler(context=context), NoRedirect())

    def call(self, method, path, data=None, missing=False):
        request = Request(self.base + path, method=method,
            headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'},
            data=None if data is None else json.dumps(data).encode())
        try:
            with self.http.open(request, timeout=20) as response:
                body = response.read()
                return json.loads(body) if body else None
        except HTTPError as error:
            if missing and error.code == 404:
                return None
            # Never print API response bodies: client representations may contain secrets.
            raise ValueError(f'Keycloak {method} failed (HTTP {error.code}); check delegated permissions/configuration') from None
        except URLError:
            raise ValueError('Keycloak HTTPS request failed; check connectivity and CA trust') from None


def provision():
    web = https_url(os.environ['WEBMAIL_PUBLIC_URL'], 'WEBMAIL_PUBLIC_URL')
    require(urlparse(web).path in ('', '/'), 'WEBMAIL_PUBLIC_URL must be an origin, without a path')
    admin = Admin()
    matches = admin.call('GET', 'clients?' + urlencode({'clientId': CLIENT}))
    require(len(matches) <= 1, 'Ambiguous mail client')
    config = {'clientId': CLIENT, 'name': 'BTEK Mail', 'enabled': True, 'protocol': 'openid-connect',
        'publicClient': False, 'clientAuthenticatorType': 'client-secret', 'standardFlowEnabled': True,
        'implicitFlowEnabled': False, 'directAccessGrantsEnabled': False, 'serviceAccountsEnabled': False,
        'fullScopeAllowed': False, 'redirectUris': [web + '/index.php/login/oauth'], 'webOrigins': [web]}
    if not matches:
        config['secret'] = secret_file('ROUNDCUBE_OAUTH_CLIENT_SECRET_FILE')
        config['defaultClientScopes'] = ['email', 'profile']
        config['optionalClientScopes'] = []
        config['attributes'] = {'btek-infra.owner': 'mail', 'pkce.code.challenge.method': 'S256',
                                'post.logout.redirect.uris': web + '/'}
        admin.call('POST', 'clients', config)
        matches = admin.call('GET', 'clients?' + urlencode({'clientId': CLIENT}))
        require(len(matches) == 1, 'Mail client creation not confirmed; grant target-specific permissions and retry')
    client = admin.call('GET', 'clients/' + quote(matches[0]['id'], safe=''))
    require(client['clientId'] == CLIENT, 'Unexpected client identity')
    # Updating without the secret field preserves the existing client secret, even on reruns.
    config.pop('secret', None)
    config['attributes'] = {**client.get('attributes', {}), 'btek-infra.owner': 'mail',
        'pkce.code.challenge.method': 'S256', 'post.logout.redirect.uris': web + '/'}
    path = 'clients/' + quote(client['id'], safe='')
    admin.call('PUT', path, config)
    role_path = path + '/roles/' + ROLE
    role = admin.call('GET', role_path, missing=True)
    if role is None:
        admin.call('POST', path + '/roles', {'name': ROLE, 'description': 'May use BTEK Mail'})
        role = admin.call('GET', role_path)

    # Dedicated client mappers keep mail claims out of shared realm client scopes.
    def mapper(name, kind, settings):
        return {'name': 'btek-mail-' + name, 'protocol': 'openid-connect', 'protocolMapper': kind,
                'consentRequired': False, 'config': settings}

    mappers = [
        mapper('subject', 'oidc-sub-mapper', {'access.token.claim': 'true', 'introspection.token.claim': 'true'}),
        mapper('email', 'oidc-usermodel-property-mapper', {'user.attribute': 'email', 'claim.name': 'email',
            'jsonType.label': 'String', 'id.token.claim': 'true', 'access.token.claim': 'true', 'userinfo.token.claim': 'true'}),
        mapper('email-verified', 'oidc-usermodel-property-mapper', {'user.attribute': 'emailVerified',
            'claim.name': 'email_verified', 'jsonType.label': 'boolean', 'id.token.claim': 'true',
            'access.token.claim': 'true', 'userinfo.token.claim': 'true'}),
        mapper('access', 'oidc-usermodel-client-role-mapper', {'usermodel.clientRoleMapping.clientId': CLIENT,
            'claim.name': 'mail_access', 'jsonType.label': 'String', 'multivalued': 'false', 'access.token.claim': 'true'}),
    ]
    existing = {m['name']: m for m in admin.call('GET', path + '/protocol-mappers/models')}
    for item in mappers:
        if item['name'] in existing:
            item['id'] = existing[item['name']]['id']
            admin.call('PUT', path + '/protocol-mappers/models/' + quote(item['id'], safe=''), item)
        else:
            admin.call('POST', path + '/protocol-mappers/models', item)

    # Keycloak 26.8.1 FGAP cannot delegate shared client-scope bindings; bootstrap these once.
    mappings = admin.call('GET', path + '/scope-mappings')
    other_roles = list(mappings.get('realmMappings', []))
    for source, mapping in mappings.get('clientMappings', {}).items():
        other_roles.extend(r for r in mapping['mappings'] if source != CLIENT or r['name'] != ROLE)
    require(not other_roles, 'Unexpected existing role scope mappings; review them manually before retrying')
    admin.call('POST', path + '/scope-mappings/clients/' + quote(client['id'], safe=''), [role])
    print('Provisioned btek-roundcube: dedicated mail mappers, mail-user scope, exact callback and PKCE; existing secret preserved.')


if __name__ == '__main__':
    try:
        provision()
    except (ValueError, KeyError, OSError) as error:
        message = str(error) if isinstance(error, ValueError) else 'Missing or unreadable provisioning inputs'
        print('Provisioning failed: ' + message, file=sys.stderr)
        sys.exit(1)
