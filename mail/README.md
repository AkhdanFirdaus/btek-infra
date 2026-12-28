# Mail stack

Applications on the same Docker host can use [dedicated application SMTP](APP-SMTP.md):
internal port 2525, mandatory STARTTLS and separate per-app username/password.
Create/rotate/revoke credentials with `scripts/app-smtp.py`; attach consumers only
to `btek-mail-apps` using the provided Compose override. These credentials provide
send-only access and never grant IMAP/password access to organizational mailboxes.

This Compose project runs Docker Mailserver and Roundcube separately from the infra stack. DMS publishes SMTP on the configured IPv4 address; Roundcube joins the existing `proxy` network as `btek-mail-roundcube`. The public Caddy route is defined in the infra stack; production activation remains tracked in MAIL-17.

## Before starting

Use [Host readiness](HOST-READINESS.md) for MAIL-03 production peak/capacity
evidence and [Realm readiness](keycloak/READINESS.md) for MAIL-05 identity, MFA
and delegated administration checks. Public discovery and idle snapshots alone
do not close those gates; record actual operator results before production acceptance.

1. Copy `.env.example` to `.env`, then set the Roundcube client secret, a random 24-character Roundcube key, and the runtime directories. `.env` is ignored by Git.
2. Put a valid public certificate for `mail.bteklabs.com` at `MAIL_TLS_DIR/fullchain.pem` and `MAIL_TLS_DIR/privkey.pem`.
3. Provision the Keycloak client `btek-roundcube` using the [operator runbook](keycloak/README.md) and verify the mail role claim described by MAIL-11. Put its signing public key at `MAIL_JWKS_DIR/btek-roundcube/RS256/<kid>` in PEM format. Dovecot refuses to start if the key directory is empty.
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

Untuk langkah praktis membuat alamat baru pada deployment yang sudah berjalan,
ikuti [Membuat email baru](CREATE-MAILBOX.md): identitas Keycloak, akun DMS,
kuota, client role dan pemeriksaan login/kirim-terima.

Follow [Mailbox lifecycle](MAILBOX-OPERATIONS.md) for onboarding, offboarding,
aliases and canonical email changes. Retention/forwarding/disposal decisions are
operator gates; none is automated. Receiving aliases may also permit SMTP send-as
and OAuth alias login, so verify the separate identity/sender controls there.

For the independent GitHub workflow, host preflight, protected code/env checkpoints,
upgrade/rollback and secret rotation, follow [Deploy operations](DEPLOY-OPERATIONS.md).
The workflow uses environment `mail-production` and `mail-v*` tags; runtime account,
alias, DKIM, TLS, JWKS and data volumes are prepared on the host and preserved.
Backend health success still requires pilot SSO/refresh/send acceptance before ingress.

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
apply. Verify with `doveadm quota get -u user@bteklabs.com` and a delivery over quota.
The local Dovecot override pins `quota_storage_size = 1G` because this DMS image
converts the Postfix byte limit through decimal MB and otherwise produces 1073M.
After installing the updated config, recreate only mailserver in a maintenance
window, then verify `doveconf -h quota_storage_size` reports `1G` and a mailbox
without an explicit override reports STORAGE limit `1048576` KiB. Existing account
overrides remain authoritative; do not reset them in bulk to change the default.
Authenticated submission is limited to **100 admissions in each rolling 60-minute
window per SASL account**. Disk-capacity alerts remain MAIL-26 and are not installed.

### Two-stage webmail activation (MAIL-17)

The selected access policy is public HTTPS + SSO. First install/provision the mail
backend, valid mail certificate and JWKS, then recreate it with the repository's
configs/scripts and check readiness. Preserve existing runtime account/alias files,
keys, SQLite and named volumes when copying artifacts; never replace them with
empty templates. From the repository root:

```sh
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail config --quiet
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail up -d --wait
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail exec -T mailserver bash /run/btek-mail/healthcheck.sh
```

For changed DMS setup/configuration on an existing container, use a scheduled
`up -d --force-recreate --no-deps mailserver` with the same runtime/volumes; a
plain restart skips most DMS setup. Prove issuer reachability, valid served TLS,
and a pilot SSO/inbox/send flow before changing ingress. Then validate and reload
Caddy from the infra directory:

```sh
docker compose --env-file .env.production -p btek-infra exec -T caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose --env-file .env.production -p btek-infra exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

Set `WEBMAIL_PUBLIC_URL` in infra production inputs before that reload. Its default
is `https://webmail.bteklabs.com`; the infra workflow persists it in the generated
env file. Caddy's reverse-proxy alias is `btek-mail-roundcube`; no Roundcube host
port or Rspamd admin UI is published. Confirm DNS points to this ingress and TLS
is valid using the actual public hostname. Local tests substitute a trusted local
certificate, not public ACME issuance. Deployment/acceptance on the real host
remain operator gates; changing code does not perform either stage.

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

Use absolute runtime paths in the production env. The hook validates the system-
trusted certificate chain, hostname (default `mail.bteklabs.com`), at least 24 hours
of remaining validity, and key matching. It serializes concurrent runs with
`flock`, switches the certificate pair together, and restarts a running DMS.
First issuance installs files without starting mail. Keep the whole TLS directory
mounted, so renewal is visible inside the container. For an existing manual pair,
move it aside securely before first installation. Old releases remain for rollback;
protect the directory because they contain private keys.

Enable the distribution's Certbot renewal timer and run `sudo certbot renew
--dry-run` to test DNS renewal. Separately test the deploy hook with a valid
certificate, then verify the certificate actually served by SMTP/IMAP after renewal.
Restarting DMS briefly disconnects mail sessions. DNS token, issuance, renewal timer,
and production certificate checks remain host operations.

For a different configured mail hostname, pass it as the hook's third argument.
A private CA may be supplied through OpenSSL's `SSL_CERT_FILE`; do not disable
verification or trust an ACME staging chain in production. Invalid or mismatched
input is rejected before the active pair changes. A restart failure returns an
error; inspect service health and the certificate actually served before declaring
renewal successful. Keep protected old releases for manual rollback: switch the
`current` pointer back to a reviewed complete release, restart only `mailserver`,
then recheck the served pair. Do not mix files from different releases.

## Submission and runtime policy (MAIL-19)

Rspamd 4.1.5 is enabled, including checks on authenticated mail. ClamAV remains
disabled for the initial resource profile; spam filtering does not provide an
antivirus guarantee. Keep `SPOOF_PROTECTION=1`; alias/envelope caveats and
receive-only procedures are in [Mailbox lifecycle](MAILBOX-OPERATIONS.md).

The custom Rspamd postfilter uses a Redis Lua sorted-set admission operation,
not the native token-bucket ratelimit module. It removes events at least 60 minutes
old, admits only when fewer than 100 remain, and atomically adds one event. The
key is the lower-case **authenticated SASL account**, independent of envelope
sender, recipient count, or local/recipient whitelist. Unauthenticated inbound
mail does not use this account limit. Already spam-rejected/deferred scans are
not admitted. The count concerns submission admissions, not guaranteed delivery:
a later MTA failure or lost client response can consume an admission. Retrying
does not refund it. Exhaustion returns temporary SMTP failure; clients must retry.
No background queue or automatic resending is added.

Redis is internal to DMS, bound to loopback, with AOF and `appendfsync always`.
Its data persists in mail state and survives recreate. Redis failure temporarily
defers authenticated submissions; Postfix `milter_default_action=tempfail` also
defers mail when Rspamd is unavailable, including inbound mail. This favors policy
enforcement over availability; monitor service/queue health and do not clear the
production Redis database or these keys to bypass limits. Loss/rollback of the
Redis state would lose admission history and requires an explicit recovery plan.
If recent history is unknown, keep authenticated submission unavailable for at
least 60 minutes after the last possible admission before reopening it. Stopping
Postfix also interrupts inbound SMTP; record that maintenance window and recheck
health before resuming. Include Redis mail-state data in consistent backups.

Rspamd's controller is loopback-only and privileged File/Path/Shm inputs are
disabled. No Redis/controller ports are exposed to the host. DMS health checks
required supervised services, Redis PING, controller HTTP ping, SMTP/IMAPS
listeners. Startup can take time; a listener alone is not complete readiness.
Docker logs rotate at 10 MiB × 3 per service. Mail/Rspamd file logs rotate daily,
with seven rotations. DMS limits remain 1 CPU/1 GiB; Roundcube 0.2 CPU/192 MiB.
Confirm host peak memory/I/O and disk alerts under representative load before
production (MAIL-03/26); the local tests do not prove the host's capacity.

## Backup policy confirmed on 11 November 2026

Create a backup every 14 days. Retain each snapshot for two calendar years from
its creation; later backups do not extend older snapshots. Include mail data/state,
account/alias configuration, Roundcube SQLite, and recovery secrets (TLS/DKIM and
OAuth/session keys). Encrypt backups and store them outside this host.

The selected destination is `sftp:libra@202.83.121.172:/home/libra/backups`.
The supplied `/home/libra/.ssh/` directory is on the backup server; a separate
client identity on the mail host is still required. Encryption-key custody and
recovery storage, RTO, and alert ownership/receiver remain mandatory inputs.
See [BACKUP-OPERATIONS.md](BACKUP-OPERATIONS.md), `operations.example.json`,
`scripts/mail-operations.py`, `scripts/mail-monitor.py` and `systemd/` for
encrypted consistent snapshots, isolated restores, retention and monitoring.
No production job is installed. A normal 14-day interval can lose approximately
14 days of changes; hourly deadline checks may add an hour before the next run.

## Local SSO and network acceptance checks

See [tests/README.md](tests/README.md) for the repeatable MAIL-12/31 suite. It uses
the pinned images, disposable accounts, verified local TLS, and isolated Docker
resources. Production acceptance remains a separate operation. Public JWKS files
must be readable by Dovecot: the tested permissions are 755 on the key directories
and 644 on public key files. Keep private keys and secrets restricted.

### Revoking mail access

Dovecot validates signed JWTs locally. Removing `mail-user`, disabling a Keycloak
user, or ending Keycloak sessions does not invalidate an already issued JWT at
Dovecot. New authentication with that JWT remains possible until its `exp`;
established IMAP sessions can survive beyond that time. The local suite measures
this with 45-second tokens and an authentication cache size of zero. This is a
test setting, not a production token lifetime or an immediate-logout guarantee.

1. Remove the user's mail role (or disable the user), then end their Keycloak
   sessions. This prevents subsequent refresh from restoring mail access.
2. Disconnect existing IMAP sessions, from the `mail/` directory:

   ```sh
   docker compose --env-file .env -f compose.yaml exec -T mailserver doveadm kick user@bteklabs.com
   ```

3. An unexpired JWT can reconnect. After the maximum remaining issued-token
   lifetime (including configured clock tolerance), kick again and verify new
   IMAP and SMTP authentication is rejected. The measured IMAP revocation bound
   is token expiry followed by explicit termination of established IMAP sessions.
   `doveadm kick` does not terminate Postfix SMTP connections; stopping/restarting
   `mailserver` terminates both protocols and interrupts all mail users. The suite
   does not measure the lifetime of an already authenticated SMTP connection.
4. If access must stop before token expiry, stop `mailserver` temporarily; this
   interrupts mail for all users. Restore it only after the affected tokens have
   expired and authentication rejection has been checked.

Roundcube refreshes on requests that access mail or send messages, and on its
refresh/keep-alive hooks. Its refresh threshold subtracts the configured refresh
interval and a safety margin, or ten seconds for tokens shorter than that
interval. A refresh HTTP 4xx ends the local session. A transient Keycloak outage
retains the session and permits another refresh attempt on a later request.
Measure the actual production token lifetime and revocation bound in MAIL-34.
