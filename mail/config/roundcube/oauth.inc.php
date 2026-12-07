<?php

$issuer = rtrim((string) getenv('KEYCLOAK_ISSUER'), '/');

$config['oauth_provider'] = 'generic';
$config['oauth_provider_name'] = 'Keycloak';
$config['oauth_client_id'] = 'btek-roundcube';
$config['oauth_client_secret'] = getenv('ROUNDCUBEMAIL_OAUTH_CLIENT_SECRET');
$config['oauth_issuer'] = $issuer;
$config['oauth_config_uri'] = $issuer . '/.well-known/openid-configuration';
$config['oauth_auth_uri'] = $issuer . '/protocol/openid-connect/auth';
$config['oauth_token_uri'] = $issuer . '/protocol/openid-connect/token';
$config['oauth_identity_uri'] = $issuer . '/protocol/openid-connect/userinfo';
$config['oauth_jwks_uri'] = $issuer . '/protocol/openid-connect/certs';
$config['oauth_scope'] = 'openid email profile';
$config['oauth_identity_fields'] = ['email'];
$config['oauth_pkce'] = 'S256';
$config['oauth_cache'] = 'db';
$config['oauth_login_redirect'] = true;
$config['oauth_verify_peer'] = true;

$config['use_https'] = true;
$config['trusted_host_patterns'] = ['^webmail\.bteklabs\.com$'];
$config['imap_conn_options'] = [
    'ssl' => [
        'verify_peer' => true,
        'verify_peer_name' => true,
    ],
];
$config['smtp_conn_options'] = [
    'ssl' => [
        'verify_peer' => true,
        'verify_peer_name' => true,
    ],
];
