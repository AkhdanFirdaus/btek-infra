# Mail client provisioning (MAIL-20 / MAIL-24)

Complete the [read-only realm readiness worksheet](READINESS.md) for MAIL-05
before production provisioning/acceptance. It separates current public discovery
evidence from unverified realm/user/MFA/admin settings; it does not change them.

Run `mail/scripts/provision-keycloak-client.py` from WSL with Python 3. It uses
the standard library and verified HTTPS. It only reconciles `btek-roundcube` in
an **existing** realm `btek`; it never creates/imports a realm, changes realm
settings, manages users, grants user roles, or touches another application's
client. HTTP errors stop the run; 401/403 are not treated as missing resources.

The client uses confidential Authorization Code + PKCE S256, the exact callback
`WEBMAIL_PUBLIC_URL/index.php/login/oauth`, and an exact root post-logout URI.
Implicit flow, direct grants, service accounts, and Full Scope Allowed are off.
Mail mappers live in the client's **dedicated scope** (the client protocol-mapper
API), including `sub`, `email`, `email_verified`, and the flat `mail_access` claim
from its `mail-user` role. Only that role is added to the client's role scope.
Unexpected visible role scope mappings require manual review; the script does
not remove them or delete unrelated mappers/roles.

## Operator prerequisites and least privilege

1. Identify the existing production realm. For strict per-client delegation,
   first create a confidential client stub named `btek-roundcube` and securely
   retain its generated secret. This gives FGAP a concrete UUID to protect.
   Do not import the realm template.
2. On that stub, bind only existing shared `email` and `profile` default scopes
   and no optional scopes. Keycloak 26.8.1 FGAP client permissions do not authorize
   management of shared scope bindings; the restricted principal cannot see all
   of their metadata either. These are operator bootstrap steps. Reruns preserve
   bindings; mail never modifies shared scope objects. A newly created client
   gets the two named default scopes and no optional scopes at creation.
3. Enable Fine-Grained Admin Permissions v2 for the realm if needed. Create a
   dedicated provisioning principal, preferably a service account used only by
   the operator. Grant `realm-management` role `query-clients` and FGAP **Clients**
   scopes `view`, `manage`, and `map-roles-client-scope` for **only the
   btek-roundcube UUID**. A User policy can reference the principal's service-account
   user. Do not grant `view-clients`, `manage-clients`, `realm-admin`, `manage-realm`,
   or `manage-users`.
4. Obtain a short-lived access token for that principal and save it to an
   owner-only file (400/600). Keep the provisioning credential/token on the
   operator side; neither belongs in Roundcube's environment or mounts.
5. Decide and configure email verification, user email-edit policy, and MFA
   separately; emitting `email_verified` does not enforce these policies
   (MAIL-05/09/11). User mailbox provisioning and granting `mail-user` are separate
   operator operations ([MAIL-21 lifecycle runbook](../MAILBOX-OPERATIONS.md)).

The CLI supports creating an absent client with a supplied initial secret, but
the caller needs explicitly authorized creation and subsequent target-management
permissions. Per-client FGAP cannot be bound to a UUID before it exists; the
stub-first procedure avoids broad client-management permissions. The local test
uses fixture admin rights only for first creation, then restricted credentials
for role repair and reruns, with server-side denial of unrelated writes and
access to the Docs client secret.

```sh
export KEYCLOAK_ISSUER=https://sso.bteklabs.com/realms/btek
export WEBMAIL_PUBLIC_URL=https://webmail.bteklabs.com
export KEYCLOAK_ADMIN_TOKEN_FILE=/secure/mail-operator.token
# Required only when creating an absent client:
export ROUNDCUBE_OAUTH_CLIENT_SECRET_FILE=/secure/roundcube.secret
python3 mail/scripts/provision-keycloak-client.py
```

For a private CA, set `KEYCLOAK_CA_FILE` to the trusted CA bundle. Verification
cannot be disabled. Redirects and ambient HTTP proxies are disabled for Admin API
calls so the bearer token is not forwarded elsewhere.

An existing client's secret is **never sent in an update or regenerated**, even
if the initial-secret file changes. Copy the actual client secret into the mail
runtime separately; deliberate rotation remains MAIL-30. Existing client/mapper
UUIDs, user-role assignments, and unrelated client attributes are preserved.
This is not a transaction: a failed/expired-token run can leave some mail settings
applied; correct the permissions/input and rerun. There is no automatic rollback
or deletion of clients, users, or shared scopes.

## Coexistence with btek-docs

The existing `btek-docs-app/scripts/provision-keycloak-realm.sh` owns
`btek-docs-app`, its `btek-docs-user` role/mapper, and these five realm fields:

| Realm field | Value applied by btek-docs |
| --- | --- |
| `realm` | `btek` |
| `enabled` | `true` |
| `registrationAllowed` | `false` |
| `loginWithEmailAllowed` | `true` |
| `resetPasswordAllowed` | `false` |

Mail never writes these fields or authentication flows. Docs provisioning also
writes its own client secret from `OIDC_CLIENT_SECRET`, which must remain
consistent with its app runtime. It can create a missing realm, so inspect the
actual production realm and admin access before running it.

The regression runs the existing Docs provisioning statements verbatim, changing
only its fixed `/opt/infra` path in a private copy to the fixture directory.
Container discovery uses a whitelist wrapper; real Bun rendering and real
Keycloak `kcadm.sh` execute from WSL. The app container has no host Docker socket.
The test adapter runs actual Docs `beginLogin`, `finishLogin`, and `getSession`
functions, including nonce/state/PKCE checks and the signed Secure cookie,
before/after alternating provisioners. It does not run the full frontend/database
or prove production acceptance.

References: [Keycloak 26.8.1 delegated permissions](https://www.keycloak.org/docs/26.8.1/server_admin/index.html#_fine_grained_permissions),
[dedicated client scope](https://www.keycloak.org/docs/26.8.1/server_admin/index.html#_client_scopes).
