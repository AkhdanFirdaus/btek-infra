# Mail acceptance checks (MAIL-12 / MAIL-31)

Run from the repository root in WSL with Docker Compose supporting `!override`
(tested with v5.1.3), OpenSSL, Python 3, `requests`, and `cryptography` available:

```sh
python3 mail/tests/acceptance.py run
```

This uses the pinned mail images and the repository's Compose/configuration,
with an isolated Keycloak realm, local CA, and Caddy HTTPS ingress. It generates
credentials and certificates in ignored `mail/runtime/acceptance/` (mode 700).
Only `127.0.0.1:18443`, `:11993`, and `:11587` are published. The test resolves
reserved `.mail.test` names inside the Python process and Docker network; it
does not change host DNS, public DNS, or production Keycloak. TLS peer and
hostname verification stay enabled. The realm uses 45-second tokens so expiry
and refresh can be exercised in a few minutes.

The checks cover SSO/inbox, SMTP OAuth delivery, automatic refresh on IMAP and
webmail send, CSRF/logout, disabled users, revoked roles, active IMAP sessions,
explicit session termination, Keycloak outage/recovery, Compose/Caddy validation,
runtime network membership, and DNS/HTTPS egress. A read-only request is made to
the public production OIDC discovery endpoint; all identity changes and test
messages remain local.

`results.json` in the ignored runtime directory contains only sanitized check
results. A run stops its test containers on exit and keeps state for diagnosis.
To remove this disposable project, its volumes, and credentials, then run again:

```sh
python3 mail/tests/acceptance.py cleanup
python3 mail/tests/acceptance.py run
```

This is an HTTP browser-flow simulation through real HTTPS, not a graphical
browser test. It does not prove production DNS/PTR, inbound/outbound SMTP/25,
firewall policy, certificates, deployment, or the production SSO matrix (MAIL-04,
MAIL-18, MAIL-34). Production token/session lifetimes must be measured separately.

## Keycloak provisioning and Docs coexistence (MAIL-20 / MAIL-24)

```sh
python3 -B mail/tests/keycloak-provisioning.py run
# Before a fresh rerun, removes only this suite's disposable resources:
python3 -B mail/tests/keycloak-provisioning.py cleanup
```

This suite reuses the TLS/Compose helpers above, with separate project
`btek-mail-keycloak-test` and ignored directory `mail/runtime/keycloak-provisioning/`.
The original acceptance stack must be stopped because loopback test ports are
reused. It requires the sibling checkout `btek-docs/btek-docs-app` (or set
`BTEK_DOCS_DIR`) and a local `btek-docs-app:local` image containing Bun and its
installed `openid-client`. Build that image using the Docs repo instructions if
absent. The sibling checkout is only read.

Checks cover mail creation, delegated role repair/reruns, secret preservation,
FGAP v2 denials for realm/other-client/user writes and reading the Docs secret,
and alternating Docs/mail provisioning. The adapter serves actual Docs auth
functions from the sibling source, verifying a real callback and Secure session
cookie, then tests Roundcube SSO and SMTP OAuth with the provisioned mail client.
Only the Docs script's fixed infra path changes in a private copy; container
discovery is whitelisted to fixture containers. No Docker socket is mounted in
the auth container. Source hashes and sanitized results remain in the private
runtime directory; all fixture containers stop at the end.

## Mailbox lifecycle rehearsal (MAIL-21 / MAIL-22 / MAIL-23)

```sh
python3 -B mail/tests/mailbox-lifecycle.py run
python3 -B mail/tests/mailbox-lifecycle.py cleanup
```

Requires the same Python/Docker dependencies as the acceptance suite and free
loopback test ports. Uses separate project `btek-mail-lifecycle` and private,
ignored `mail/runtime/mailbox-lifecycle/`. Other acceptance stacks must be stopped.
The rehearsal exercises official DMS account/quota/alias commands, role-gated
OAuth, alias login/send-as behavior, receive-only sender rejection after recreate,
offboarding without data deletion, and copying to a fresh canonical mailbox while
Postfix is paused. Account removal uses `-n` only on synthetic fixture data; old
files are verified retained. It simulates an explicit keep-data/local-alias
decision for that fixture, not an organization retention policy. All messages and
alias targets remain local. Sanitized results are saved in the private runtime;
containers stop on exit. Production migration, Roundcube contacts/preferences,
and archive/backup retention are not validated by this rehearsal.

## Ingress, served TLS and policy (MAIL-17 / MAIL-18 / MAIL-19)

```sh
bash mail/tests/certificate-hook.sh
python3 -B mail/tests/mail-policy.py run
python3 -B mail/tests/mail-policy.py cleanup
```

Uses separate project `btek-mail-policy` and private ignored runtime
`mail/runtime/mail-policy/`, with the same dependencies and loopback test ports.
Other acceptance stacks must be stopped. The Caddy webmail block comes from the
real Caddyfile; only local TLS and a code-flow probe are substituted. The fixture
uses 600-second OAuth tokens to cover saturation; production lifetimes are not
changed. It sends only to a synthetic local mailbox and checks strict concurrent
Redis admission, 100/101 SMTP behavior, persistence/recreate, Redis/Rspamd outage,
size/quota/spam policy, logs/resources/controller isolation, and a new certificate
actually served by DMS after the real installation hook restarts it.

The hook test covers hostname, trust chain, mismatched key and concurrent installs.
Certificate material is generated using a local CA. No Cloudflare token, live
ACME issuance, public DNS change, production reload, external recipient, or host
capacity acceptance is involved. Results and private certs/counters stay in the
ignored runtime; all fixture containers stop on exit.

## Monitoring and encrypted restore (MAIL-26–28)

```sh
python3 -B mail/tests/backup-restore.py
python3 -B mail/tests/backup-restore.py cleanup
```

Requires the dependencies above and the pinned Restic helper image in
`scripts/mail-operations.py` (pull it first). Uses private ignored runtime
`mail/runtime/backup-restore`, source project `btek-mail-backup-source`, restore
project `btek-mail-restore-fixture`, and the same loopback ports as acceptance.
Other fixtures must be stopped. It verifies required operator input gates,
postmaster/abuse aliases and null-envelope/unknown-recipient SMTP handling,
consistent encrypted snapshots, failure resume, wrong-password rejection,
14-day scheduling, per-snapshot two-calendar-year retention with foreign-project
protection, monitoring thresholds, and restore into new volumes/internal networks.
Only the lab override then starts restored services with a fresh ingress and
disposable source Keycloak. The final checks cover a real mailbox message, aliases,
SQLite contacts/preferences, DKIM/TLS/JWKS, Redis and fresh SSO web login, with a
300-second **fixture-only** RTO. All messages stay local. Results are redacted in
`backup-results.json`; private material and restored data remain until cleanup.
The suite also checks the TLS installer lock, original stopped/running state,
unexpected mount refusal, pending snapshots and retention failure monitoring.
`python3 -B mail/tests/backup-restore.py safety` repeats those checks against an
existing fixture without rebuilding it (appends results).
Cleanup refuses unexpected paths/volume labels and removes only fixture resources.
Production SFTP connectivity/capacity, real secret escrow, host-loss recovery,
full Keycloak restore, external DSN delivery, alert routing and production RTO
acceptance remain operator gates. See [BACKUP-OPERATIONS.md](../BACKUP-OPERATIONS.md).

## Application SMTP username/password

```sh
python3 -B mail/tests/app-smtp.py
python3 -B mail/tests/app-smtp.py cleanup
```

Uses project `btek-mail-app-smtp-test`, ignored runtime `mail/runtime/app-smtp`,
the acceptance loopback ports and extra loopback 12525 (production publishes no
2525 port). Requires the acceptance dependencies and a local `btek-docs-app:local`
image; `BTEK_DOCS_IMAGE`/`BTEK_DOCS_DIR` select another local image/checkout.
The real SMTP transport and installed Nodemailer from that checkout are mounted
read-only into the Bun fixture. No app source/dependencies are modified.
Other mail fixtures must be stopped. Cases cover TLS/auth, wrong password,
authorization-ID impersonation, unauthenticated relay, envelope/header spoofing,
null sender, DKIM/local delivery, proxy network isolation, btek-docs sending,
no IMAP/password access, preserved OAuth login, Redis/Rspamd outage, per-app
rolling-limit persistence, rotation/revocation and source network composition.
The rate boundary seeds remaining slots directly in the fixture Redis after
real admissions; it does not send 100 messages. Only synthetic local recipients
are used. CA/leaf extensions also satisfy strict TLS verification in the newer
Python version bundled with DMS. Fixture containers stop on exit; results and
private credentials remain until scoped cleanup. Backup/restore suite additionally
seeds an app credential and verifies authentication after encrypted restore.

## Exact default quota regression (MAIL-19)

```sh
python3 -B mail/tests/quota-default.py
python3 -B mail/tests/quota-default.py cleanup
```

Uses separate project `btek-mail-quota-default`, ignored private runtime
`mail/runtime/quota-default`, and the acceptance loopback ports (other fixtures
must be stopped). Verifies a fresh mailbox has exactly 1G / 1048576 KiB, an
explicit 2M account override survives recreate, account data and a mailbox folder
remain, and fresh OAuth IMAP login works before/after recreate. Source runtime
and volumes are isolated; fixture containers stop on exit. The broader policy
suite also asserts the exact default before setting any per-account quota.

## Deployment and operating procedures (MAIL-29–30)

```sh
python3 -B mail/tests/deployment.py
bash -n mail/scripts/deploy-mail-ci.sh
```

Requires Python/PyYAML, OpenSSL, Docker Compose and the pinned Restic image already
used by backup tests. Private temporary cases live under `mail/runtime/deployment/`
and clean themselves; a sanitized `results.json` remains. Real Compose rendering,
TLS checks and filesystem staging/checkpoint/compatible rollback are exercised.
A disposable `btek-mail-deploy-env` container with `network_mode: none`, no mounts
and no published ports checks dotenv fidelity without printing values. Separate
network-none one-off Roundcube containers exercise the SQLite probe against valid
and incomplete table sets. SSH/SCP,
network discovery, live-container inspect, image pulls/recreate and health responses
are simulated for orchestration tests. No real deployment host or production
volume is touched. The tests cover private artifact transport, unsafe-path refusal,
workflow environment/concurrency separation, infra webmail variable preservation,
runtime/DES-key drift refusal, locks, checkpoint/failure behavior and preservation
of synthetic account/alias/DKIM files. Fresh production SSO/refresh/send and real
schema upgrades/rotation remain operator acceptance in [deploy operations](../DEPLOY-OPERATIONS.md).
