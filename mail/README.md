# Mail stack

This Compose project runs Docker Mailserver and Roundcube separately from the infra stack. DMS publishes SMTP on the configured IPv4 address; Roundcube joins the existing `proxy` network as `btek-mail-roundcube`. The public Caddy route is defined in the infra stack; production activation remains tracked in MAIL-17.

## Before starting

1. Copy `.env.example` to `.env`, then set the Roundcube client secret, a random 24-character Roundcube key, and the runtime directories. `.env` is ignored by Git.
2. Put a valid public certificate for `mail.bteklabs.com` at `MAIL_TLS_DIR/fullchain.pem` and `MAIL_TLS_DIR/privkey.pem`.
3. Provision the Keycloak client `btek-roundcube` and the mail role claim described by MAIL-11. Put its signing public key at `MAIL_JWKS_DIR/btek-roundcube/RS256/<kid>` in PEM format. Dovecot refuses to start if the key directory is empty.
4. Ensure the external Docker network `proxy` exists and TCP/25 can be bound on `MAIL_PUBLIC_IPV4`.

Roundcube's registered redirect URI must be exactly `https://webmail.bteklabs.com/index.php/login/oauth`. The claim `mail_access=mail-user` must be present in the signed access token. Dovecot checks that claim and only trusts keys under the authorized-party directory for `btek-roundcube`.

## Validate and start

Run from this directory after all prerequisites are ready:

```sh
docker compose --env-file .env -f compose.yaml config --quiet
docker compose --env-file .env -f compose.yaml up -d
docker compose --env-file .env -f compose.yaml ps
```

Provision each mailbox with the DMS `setup email add` command. Mailbox passwords should be random and not given to users; Dovecot accepts only XOAUTH2/OAUTHBEARER. Mail data, DMS state/configuration, logs, and Roundcube SQLite state use separate persistent storage.

Rspamd is enabled. ClamAV and Fail2ban are disabled for the initial 2-core/4-GB profile; confirm host peak memory and host-firewall policy before a production cutover. DNS changes and production deployment remain separate host operations.

## Public webmail and initial limits

The infra Caddyfile now includes `WEBMAIL_PUBLIC_URL` (default
`https://webmail.bteklabs.com`) with Let's Encrypt HTTPS. Deploy the backend and
verify TLS/SSO first, then deploy/reload infra. Publishing this route before the
backend is ready returns a gateway error. Set DNS for webmail to the ingress host.
The infra workflow preserves the webmail URL on subsequent deployments.

DMS enables quotas with a default of 1 GiB per mailbox and limits the complete
encoded message to 25 MiB. Roundcube uses the same message limit; usable attachment
size is smaller due to MIME encoding. Existing per-mailbox quota overrides still
apply. Verify with `setup quota get user@bteklabs.com` and a delivery over quota.
The proposed 100 outgoing messages/hour/account and disk alerts are not implemented.

## Let's Encrypt for SMTP/IMAP

Use the open source Certbot client on the Ubuntu host with its Cloudflare DNS
plugin. Give the DNS token access only to the required zone; keep its credentials
file mode 600. Do not commit it. Example after installing Certbot and the plugin:

```sh
sudo certbot certonly --dns-cloudflare \
  --dns-cloudflare-credentials /etc/letsencrypt/cloudflare.ini \
  --email YOUR_OPERATOR_EMAIL --agree-tos \
  -d mail.bteklabs.com \
  --deploy-hook '/opt/infra/mail/scripts/install-certificate.sh /opt/infra/mail/runtime/tls /opt/infra/mail/.env'
```

Use absolute runtime paths in the production env. The hook validates expiry and
key matching, switches the certificate pair together, and restarts a running DMS.
First issuance installs files without starting mail. Keep the whole TLS directory
mounted, so renewal is visible inside the container. For an existing manual pair,
move it aside securely before first installation. Old releases remain for rollback;
protect the directory because they contain private keys.

Enable the distribution's Certbot renewal timer and run `sudo certbot renew
--dry-run` to test DNS renewal. Separately test the deploy hook with a valid
certificate, then verify the certificate actually served by SMTP/IMAP after renewal.
Restarting DMS briefly disconnects mail sessions. DNS token, issuance, renewal timer,
and production certificate checks remain host operations.

## Backup policy confirmed on 11 November 2026

Create a backup every 14 days. Retain each snapshot for two calendar years from
its creation; later backups do not extend older snapshots. Include mail data/state,
account/alias configuration, Roundcube SQLite, and recovery secrets (TLS/DKIM and
OAuth/session keys). Encrypt backups and store them outside this host.

Destination, credentials, encryption-key custody and restore-time target are still
needed before an executable backup job can be installed. No automatic mail backup
or deletion job is installed by this change. Test restore before production use;
a normal 14-day interval can lose up to approximately 14 days of changes.
