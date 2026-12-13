#!/usr/bin/env bash
set -euo pipefail
umask 077
# All SSH command arguments interpolated into the remote shell are restricted below.
python3 - <<'PY'
import os, re
for key in ('DEPLOY_HOST', 'DEPLOY_USER'):
    assert re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*', os.environ.get(key, '')), 'Invalid SSH host/user'
base_path = os.environ.get('DEPLOY_PATH', '')
assert re.fullmatch(r'(?:/[a-zA-Z0-9_][a-zA-Z0-9_.-]*)+/?', base_path), 'Invalid absolute deploy/config path'
operations_path = os.environ.get('MAIL_OPERATIONS_CONFIG', '')
assert re.fullmatch(r'/[a-zA-Z0-9_./-]+', operations_path) and len(operations_path.split('/')) > 2 and all(p not in ('.', '..') for p in operations_path.split('/')), 'Invalid absolute deploy/config path'
assert os.environ.get('DEPLOY_PORT', '').isdigit() and 0 < int(os.environ['DEPLOY_PORT']) < 65536, 'Invalid SSH port'
for key in ('DEPLOY_SSH_PRIVATE_KEY', 'DEPLOY_KNOWN_HOSTS'):
    assert os.environ.get(key, '').strip(), 'Missing mail SSH credentials/verified known_hosts'
PY
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
printf '%s\n' "$DEPLOY_SSH_PRIVATE_KEY" > "$scratch/identity"
printf '%s\n' "$DEPLOY_KNOWN_HOSTS" > "$scratch/known_hosts"
chmod 600 "$scratch/identity" "$scratch/known_hosts"
python3 -B mail/scripts/deploy-mail.py bundle --stage "$scratch/bundle"
# Quiet validation never prints the rendered model or credentials into CI.
if ! docker compose --env-file "$scratch/bundle/.env" -f "$scratch/bundle/compose.yaml" -p btek-mail config --quiet >"$scratch/compose.log" 2>&1; then
  echo 'Mail Compose validation failed; no SSH deployment attempted' >&2
  exit 1
fi
tar -czf "$scratch/release.tgz" -C "$scratch/bundle" .
release="${GITHUB_SHA:0:12}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
[[ $release =~ ^[a-zA-Z0-9-]{8,100}$ ]] || { echo 'Invalid release identity' >&2; exit 1; }
remote="$DEPLOY_USER@$DEPLOY_HOST"
mail_path="${DEPLOY_PATH%/}/mail"
stage="$mail_path/.incoming/$release"
options=(-i "$scratch/identity" -o "UserKnownHostsFile=$scratch/known_hosts" -o StrictHostKeyChecking=yes -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10)
ssh "${options[@]}" -p "$DEPLOY_PORT" "$remote" "umask 077; mkdir -p '$mail_path/.incoming'; mkdir '$stage'"
scp "${options[@]}" -P "$DEPLOY_PORT" "$scratch/release.tgz" "$remote:$stage/release.tgz"
ssh "${options[@]}" -p "$DEPLOY_PORT" "$remote" "umask 077; tar -xzf '$stage/release.tgz' -C '$stage'; rm '$stage/release.tgz'; python3 -B '$stage/scripts/deploy-mail.py' apply --root '$mail_path' --stage '$stage' --release '$release' --operations-config '$MAIL_OPERATIONS_CONFIG'"
# Keep code/errors for investigation; remove the redundant candidate secret after success.
ssh "${options[@]}" -p "$DEPLOY_PORT" "$remote" "rm '$stage/.env'"
