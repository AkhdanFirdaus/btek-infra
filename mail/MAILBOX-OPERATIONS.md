# Mailbox lifecycle: MAIL-21 / MAIL-22 / MAIL-23

For the pinned DMS 16.0.1/Dovecot 2.4.1 FILE provisioner and Keycloak OAuth
configuration in this repository. These are operator-run procedures, not an
automatic account sync. Creating an SSO user does not create a mailbox or grant
mail access. The [client provisioner](keycloak/README.md) deliberately cannot
manage users; identity changes require a separately authorized Keycloak operator.

## Required decision and change record

**Confirmed 7 December 2026: offboarding policy is UNSET; an operator decision is
required.** There is no automatic deletion, archiving, forwarding, address reuse,
or mailbox retirement. Preserve existing data and routing while a decision is
pending; access revocation does not imply a retention/disposal decision.

Record identity, authorization and known decisions before real actions. New
onboarding and canonical migration require a completed policy record. Revoking
access to an existing account may proceed while disposition is UNSET, preserving
data/routing and leaving archive/deletion/forwarding blocked. Do not put user
inventories, mailbox exports, tokens, or password hashes in Git.

| Field | Required decision/evidence |
| --- | --- |
| Change owner, reason, approver, maintenance window | Named operator and approved account action |
| Identity | Stable Keycloak user UUID, verified human ownership, canonical email |
| Address inventory | Canonical mailbox, receiving aliases, permitted envelope senders, retired/reserved addresses; one owner per mailbox |
| Offboarding intake | Continue current intake, reject, or approved forwarding; UNSET blocks routing changes |
| Forwarding | Explicit recipient, purpose, approval and end date; UNSET means no new forward |
| Mailbox retention/archive | Duration, review/disposal date, archive location/access, responsible person; UNSET blocks archive/deletion/retirement |
| Legal hold | Named decision; a hold prevents disposal regardless of ordinary retention |
| Backup/restore | Verified encrypted off-host backup and recovery evidence before migration/retirement/deletion (MAIL-27/28) |
| Revocation | Actual maximum remaining JWT lifetime, clock tolerance, session termination and negative-login evidence |
| Completion/rollback | Commands, sanitized results, routing/data checks, rollback owner and trigger |

The confirmed backup schedule (14 days, each snapshot retained two years) is
**not** a mailbox retention policy. No retention duration or deletion date is
inferred from it. A local rehearsal does not satisfy production backup/restore.

## Command context and identity checks

Run in the repository root on the intended Ubuntu host. The examples target the
production project; review the host, env file and addresses before execution:

```sh
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail config --quiet
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail ps
dms() {
  docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail exec -T mailserver "$@"
}
dms setup email list
dms setup alias list
dms setup email restrict list send
dms setup email restrict list receive
```

Inventory genuine account addresses separately from Dovecot userdb aliases:

```sh
dms sh -c 'cut -d "|" -f1 /tmp/docker-mailserver/postfix-accounts.cf'
```

Use lower-case, reviewed organization addresses for this initial deployment.
Reject collisions with existing accounts, alias sources, alias destinations,
reserved/retired addresses, and **any** Keycloak user's canonical email, including
disabled/federated users. Do not resolve conflicts by deleting an existing user
or mailbox. Keep an alias-to-canonical inventory; avoid chains, catch-alls,
multiple targets, and external targets in the initial simple-alias workflow.

Before granting `mail-user`, require unique, verified email and prevent users
from editing their email themselves. Have the realm administrator enforce the
email attribute's write permission for admins only (coordinate the realm-wide
effect with Docs), and verify it on the real user flow. Merely setting
`emailVerified=true` without verifying ownership is not verification. MFA and
the production identity checks remain MAIL-05/09/11/34.

**Important DMS behavior:** with quotas enabled, an alias can have a synthetic
Dovecot userdb entry. The local test authenticates an OAuth token whose email is
that alias into the target mailbox. Therefore, `doveadm user alias@...` is not
proof of a separate mailbox. Never assign receiving aliases as another SSO
user's email or give that user `mail-user`. Check against the genuine FILE
account list before every grant, reactivation, or canonical email change.

## MAIL-21 — Onboarding

For the Indonesian step-by-step guide on an existing deployment, see
[Membuat email baru](CREATE-MAILBOX.md). That guide runs from `/opt/infra/mail`;
the commands below retain the repository-root context defined above.

1. Complete the decision record and production prerequisites above. Locate the
   existing Keycloak user by stable UUID; verify `enabled`, unique canonical
   email, ownership verification, and the required MFA policy. Do not create a
   second identity for an existing person. Leave the mail role unassigned.
2. Confirm the new address is unused in both systems and in the reserved-address
   inventory. Create the mailbox with the official interactive CLI. Generate a
   random local password in a password manager and enter it at the hidden prompt;
   do not type it as a shell argument or enable shell tracing. Never give this
   password to the user or copy their Keycloak password:

   ```sh
   MAIL_ADDRESS=user@bteklabs.com
   docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail exec mailserver setup email add "$MAIL_ADDRESS"
   dms setup quota set "$MAIL_ADDRESS" 1G
   dms doveadm user "$MAIL_ADDRESS"
   dms doveadm quota get -u "$MAIL_ADDRESS"
   ```

   DMS account/quota/alias updates propagate asynchronously. Wait for userdb and
   quota results to match; CLI exit 0 alone is insufficient. A 1 GiB STORAGE
   limit is shown as 1048576 KiB by this Dovecot. There is no `setup quota get`
   subcommand in the pinned image. If the address already exists, inspect it;
   do not recreate it or reset its local password as a retry.
3. Add any approved aliases using the procedure below. Verify the actual target,
   sender policy and data ownership before activating access.
4. In Keycloak Users → the recorded user UUID → Role mapping, assign the **client**
   role `btek-roundcube / mail-user`. Do not use a similarly named realm role,
   default role, domain-wide group grant, or a role on `btek-docs-app`.
5. Start a fresh webmail login: inbox, canonical sender, submission and receipt
   must work; a roleless user and mailbox-password login must fail. Check quota,
   aliases and sender denials. External delivery is a separate MAIL-32 test.
   Record results and the unchanged UUID. If verification fails, remove the mail
   role and use the revocation procedure; retain data for investigation.

### Receiving aliases and sender permission are separate decisions

The default DMS sender-login maps include virtual aliases. Adding a receiving
alias can therefore also permit its recipient to use that alias as an SMTP
**envelope sender**. `SPOOF_PROTECTION=1` alone does not make aliases receive-only.

For an approved **receive-only** alias, deny its sender first, schedule/recreate
DMS so the submission restriction chain is rebuilt, then publish the alias:

```sh
MAIL_ALIAS=team@bteklabs.com
MAIL_ADDRESS=user@bteklabs.com
dms setup email restrict add send "$MAIL_ALIAS"
docker compose --env-file mail/.env -f mail/compose.yaml -p btek-mail up -d --force-recreate --no-deps mailserver
dms postconf -h mua_sender_restrictions
dms postconf -h dms_smtpd_sender_restrictions
dms setup alias add "$MAIL_ALIAS" "$MAIL_ADDRESS"
dms postmap -q "$MAIL_ALIAS" texthash:/etc/postfix/virtual
```

Wait for DMS health, SMTP/IMAPS and the alias map, then test delivery **and a new
authenticated submission**: alias MAIL FROM must be rejected, canonical MAIL
FROM must work. The live `restrict` CLI updates the top-level sender chain;
submission has its own override. Do not assume a successful live command already
changed port 587. DMS skips most setup on a restart of the same container;
`--force-recreate` reruns native setup, placing the sender deny map before permits
in the shared sender chain used by submission. Keep the same runtime/volumes;
do not use `down -v`. Recreate and the negative test are required for this runbook.
Recreate disconnects all mail users. A duplicate alias/restriction may return an
error: inspect current state instead of ignoring errors or adding another target.

If send-as is explicitly approved, record that separately before omitting or
removing the alias sender denial. To remove an alias, use the exact approved pair:
`dms setup alias del "$MAIL_ALIAS" "$MAIL_ADDRESS"`, wait for the map to update,
then test rejection/delivery. Keep retired aliases reserved; removal does not
authorize another identity to take the address.

These sender checks govern SMTP MAIL FROM. They do not prove enforcement of the
message's RFC 5322 From header or authorize a Roundcube identity/delegation.
Additional header/send-as policy needs separate configuration and tests.

## MAIL-22 — Offboarding and access revocation

1. Record the UUID, current email, all aliases/sender permissions, pending mail,
   existing routing and approved retention decision. Preserve a recovery snapshot
   where required. If disposition is UNSET, do not delete accounts or introduce
   a forward. Preserve existing mailbox data/routing while revoking access.
2. Remove only the user's `btek-roundcube / mail-user` role for mail-only removal.
   Remove inherited grants too. Disable the Keycloak user only for an approved
   whole-identity offboarding; that affects Docs and other applications. End the
   user's Keycloak sessions under the approved scope/window; signing out all SSO
   sessions also signs the user out of other clients.
3. Add sender denials for the canonical address and every approved send-as alias,
   and terminate existing IMAP connections:

   ```sh
   dms setup email restrict add send "$MAIL_ADDRESS"
   dms doveadm kick "$MAIL_ADDRESS"
   ```

   Restriction changes require the submission-chain verification/recreate above.
   They are **not** an IMAP OAuth login block. Password rotation does not revoke
   OAuth JWTs. A changed role, disabled user, or Keycloak logout does not invalidate
   an already issued locally validated JWT before its expiry.
4. Wait out the maximum remaining issued-token lifetime plus clock tolerance,
   then kick again and recreate DMS in the agreed window to terminate SMTP as well
   as IMAP sessions. Verify expired/roleless tokens and fresh login are rejected,
   outbound sender denials are effective, and stored mail is unchanged.
   `doveadm kick` alone does not terminate authenticated Postfix SMTP sessions.
   The 45-second test lifespan is not a production value. If access must stop
   immediately before expiry, stop `mailserver` temporarily; all mail users are
   interrupted, and it must stay stopped until affected tokens cannot reconnect.
5. Apply only the separately approved intake decision. Receive rejection uses
   `setup email restrict add receive ADDRESS`, but produces SMTP rejection rather
   than a queue/hold and must be tested for **every** receiving alias too. A
   canonical-only deny may not cover aliases checked before expansion. Forwarding
   transfers access to mail and requires a named destination, approval and end
   date; do not derive it from an organizational domain or job title.
6. Keep the identity/email tombstone and review date. Do not re-enable a retired
   identity against an address that now routes to someone else's mailbox.

### Retirement/archive/deletion: blocked until disposition is approved

`setup email del -n ADDRESS` keeps mailbox files, but removes the account,
associated aliases and per-account quota. It is **not** a harmless login toggle,
does not terminate existing sessions by itself, and is not an off-host backup.
Use it only after revocation, a tested recovery snapshot and a signed retirement
or migration decision; snapshot/reconstruct all alias and quota metadata too.

The destructive `setup email del -y` also removes mailbox data. There is no
automatic invocation in this project/runbook. It requires a separate approved
disposal action after retention/hold checks and verified recovery. Archiving
likewise requires an approved location, encryption, access policy and restore
evidence. Current UNSET decisions block all these actions on real accounts.

## MAIL-23 — Canonical email change (same person, same SSO UUID)

For a new receiving name only, use an approved alias and keep the canonical
identity unchanged. DMS has no account-rename subcommand: `setup email update`
changes a password, not an address. Do not move mail directories or edit a user's
email while access is live.

For a true canonical change, record ownership of both addresses, new quota,
every alias/sender permission, old-address disposition, rollback, and the same
Keycloak UUID. Production requires verified backup/restore first. Contacts,
preferences and other Roundcube SQLite state are separate from Dovecot mail:
plan a verified export/import or settings recreation for the new webmail user;
do not blindly reassign SQLite user IDs. Sieve/home files also need separate
review. The copy below migrates mailbox messages/folders, not all application data.

1. Keep the new address reserved and unused. Revoke the old mail grant and
   sessions; wait out old tokens and terminate connections as above. This must
   happen **before** the old address can become an alias of the new mailbox.
2. Create a separate new mailbox with a random local password, set its quota and
   wait for userdb. Do not give either identity mail access yet. Require a truly
   empty migration target; record source/destination message counts and folders.
3. Drain the Postfix queue, then pause its supervised service (Dovecot remains
   running for administrative copying). Review the maintenance impact first:

   ```sh
   dms postqueue -p
   dms supervisorctl stop postfix
   dms supervisorctl status postfix
   ```

   Require an empty queue and STOPPED state. Remote senders may retry during the
   outage; a receive REJECT rule is not a substitute for this quiescent window.
   No user may write to either mailbox while copying.
4. With these **example addresses only**, explicitly verify the destination path
   matches the new account and contains no independent mail:

   ```sh
   OLD_ADDRESS=old.user@bteklabs.com
   NEW_ADDRESS=new.user@bteklabs.com
   dms doveadm user "$OLD_ADDRESS"
   dms doveadm user "$NEW_ADDRESS"
   dms doveadm mailbox status -u "$NEW_ADDRESS" messages '*'
   dms doveadm backup -u "$OLD_ADDRESS" maildir:/var/mail/bteklabs.com/new.user
   dms doveadm quota recalc -u "$NEW_ADDRESS"
   ```

   `doveadm backup` is a one-way mirror: it can remove target-only mail. Never
   reuse it after the target accepts mail, against an existing user's mailbox,
   or with a guessed path. Require exit 0 and verify message counts/content,
   folders, flags/subscriptions and quota; exit 2 is not a clean completed copy.
5. Under the **approved** keep-data/old-receiving-alias disposition only: snapshot
   old metadata; remove the old account with `setup email del -n "$OLD_ADDRESS"`;
   verify old files are retained and the genuine old account is gone. Re-add only
   approved old aliases to the new canonical mailbox, including an optional old
   receiving name, using `setup alias add`. Reapply receive-only sender denials.
   Do not create a second real account for the old alias or silently reuse it.
6. On the same Keycloak UUID, change email to the new canonical address after
   ownership verification. Confirm uniqueness and admin-only editing again; then
   grant only its `mail-user` role. Confirm old JWTs are expired before resuming
   routing. Verify Postfix stayed STOPPED throughout config changes, then start it
   with `dms supervisorctl start postfix`. Wait for health/maps and test new SSO,
   preserved mail, quota, old-address delivery and negative sender/identity cases.
7. Keep old data and the address tombstone for the approved period. Rollback is
   a separate quiescent operation: revoke new access, preserve new arrivals,
   restore the approved routing/account/quota snapshot, reverify old ownership,
   then regrant access. Do not mirror backwards over mail received after cutover.

## Verification and references

Run the disposable rehearsal described in [tests/README.md](tests/README.md).
It uses fake accounts and local TLS; it does not execute these procedures on
production accounts or approve a real retention/forwarding decision.

- [DMS v16 account/alias/quota behavior](https://docker-mailserver.github.io/docker-mailserver/v16.0/config/account-management/overview/)
- [Dovecot 2.4.1 one-way backup semantics](https://doc.dovecot.org/2.4.1/core/man/doveadm-backup.1.html)
- [Measured token/session revocation](README.md#revoking-mail-access)
