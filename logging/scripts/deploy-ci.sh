#!/usr/bin/env bash
set -euo pipefail
umask 077

required=(
  DEPLOY_HOST DEPLOY_USER DEPLOY_PORT DEPLOY_PATH
  DEPLOY_SSH_PRIVATE_KEY DEPLOY_KNOWN_HOSTS
  LOGGING_GRAFANA_OIDC_CLIENT_SECRET LOGGING_INGEST_USERS
)
for name in "${required[@]}"; do
  if [[ -z ${!name:-} ]]; then
    printf 'Missing logging deployment input: %s\n' "$name" >&2
    exit 1
  fi
done

host=$DEPLOY_HOST
user=$DEPLOY_USER
port=$DEPLOY_PORT
root=${DEPLOY_PATH%/}
if [[ ! $host =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ || ! $user =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ ||
      ! $root =~ ^(/[a-zA-Z0-9_][a-zA-Z0-9_.-]*)+$ || ! $port =~ ^[0-9]{1,5}$ ]] ||
   (( 10#$port < 1 || 10#$port > 65535 )); then
  echo 'Invalid logging deployment host, user, absolute infra path, or SSH port.' >&2
  exit 1
fi
if [[ $LOGGING_GRAFANA_OIDC_CLIENT_SECRET == *$'\n'* || $LOGGING_GRAFANA_OIDC_CLIENT_SECRET == *$'\r'* ]]; then
  echo 'Grafana OIDC client secret must be one line.' >&2
  exit 1
fi

# Accept only username and bcrypt pairs so the credential file cannot add Caddy directives.
declare -A seen=()
user_line='^([a-zA-Z0-9][a-zA-Z0-9._-]*)[[:blank:]]+(\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53})$'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -m 700 "$work/release" "$work/release/central" "$work/release/ingress"
while IFS= read -r line; do
  line=${line%$'\r'}
  [[ -n $line ]] || continue
  if [[ ! $line =~ $user_line ]]; then
    echo 'LOGGING_INGEST_USERS requires one username and bcrypt hash per line.' >&2
    exit 1
  fi
  agent=${BASH_REMATCH[1]}
  if [[ -v seen[$agent] ]]; then
    echo 'LOGGING_INGEST_USERS contains a duplicate username.' >&2
    exit 1
  fi
  seen[$agent]=1
  printf '%s %s\n' "$agent" "${BASH_REMATCH[2]}" >> "$work/release/ingest.users"
done <<< "$LOGGING_INGEST_USERS"
test -s "$work/release/ingest.users" || { echo 'At least one Alloy credential is required.' >&2; exit 1; }

printf '%s\n' "$DEPLOY_SSH_PRIVATE_KEY" > "$work/key"
printf '%s\n' "$DEPLOY_KNOWN_HOSTS" > "$work/known_hosts"
printf '%s' "$LOGGING_GRAFANA_OIDC_CLIENT_SECRET" > "$work/release/grafana-oidc-secret"
cp logging/central/{compose.yaml,loki.yaml,grafana.ini} "$work/release/central/"
cp -R logging/central/provisioning "$work/release/central/"
cp logging/ingress/{monitoring.caddy,logs-ingest.caddy} "$work/release/ingress/"
cp logging/scripts/deploy-host.sh "$work/release/"
ssh_command=(ssh -T -p "$port" -l "$user" -i "$work/key" -o IdentitiesOnly=yes -o BatchMode=yes
  -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$work/known_hosts" "$host")
deploy_dir=$root/logging/runtime/deploy
release=$("${ssh_command[@]}" "umask 077; mkdir -p '$deploy_dir' && chmod 700 '$deploy_dir' && mktemp -d '$deploy_dir/release.XXXXXXXX'")
release_name=${release##*/}
if [[ ! $release_name =~ ^release\.[a-zA-Z0-9]{8}$ || $release != "$deploy_dir/$release_name" ]]; then
  echo 'Unexpected deployment staging path from Taurus.' >&2
  exit 1
fi
if ! tar -C "$work/release" -cf - . | "${ssh_command[@]}" "umask 077; tar -xf - -C '$release'"; then
  "${ssh_command[@]}" "rm -rf -- '$release'" || true
  exit 1
fi
"${ssh_command[@]}" "bash '$release/deploy-host.sh' '$root' '$release'"
