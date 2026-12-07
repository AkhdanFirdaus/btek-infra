#!/usr/bin/env bash
# Certbot deploy hook: install a complete pair, then restart only the running mailserver.
set -euo pipefail
umask 077
lineage=${RENEWED_LINEAGE:?Run as a Certbot deploy hook with RENEWED_LINEAGE set}
target=${1:?Usage: install-certificate.sh ABSOLUTE_TLS_DIRECTORY ABSOLUTE_MAIL_ENV_FILE}
env_file=${2:?An absolute mail env file is required}
hostname=${3:-mail.bteklabs.com}
[[ $target = /* && $env_file = /* ]] || { echo 'Paths must be absolute' >&2; exit 1; }
cd "$(dirname "$0")/.."
openssl x509 -in "$lineage/fullchain.pem" -checkend 86400 -noout
openssl verify -purpose sslserver -verify_hostname "$hostname" \
  -untrusted "$lineage/fullchain.pem" "$lineage/fullchain.pem"
cert_key=$(openssl x509 -in "$lineage/fullchain.pem" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum)
private_key=$(openssl pkey -in "$lineage/privkey.pem" -pubout -outform DER | sha256sum)
[[ $cert_key = "$private_key" ]] || { echo 'Certificate/key mismatch' >&2; exit 1; }
mkdir -p "$target/releases"
exec 9>"$target/.install.lock"
flock -x 9
# Reject unexpected existing files before changing either public link.
for name in fullchain.pem privkey.pem; do
  if [[ -e $target/$name || -L $target/$name ]]; then
    [[ -L $target/$name && $(readlink "$target/$name") = current/$name ]] || {
      echo "Move existing $target/$name aside before first installation" >&2; exit 1;
    }
  fi
done
release=$(mktemp -d "$target/releases/cert-XXXXXXXX")
install -m 644 "$lineage/fullchain.pem" "$release/fullchain.pem"
install -m 600 "$lineage/privkey.pem" "$release/privkey.pem"
for name in fullchain.pem privkey.pem; do
  [[ -L $target/$name ]] || ln -s "current/$name" "$target/$name"
done
link="$target/.current-$(basename "$release")"
ln -s "releases/$(basename "$release")" "$link"
mv -Tf "$link" "$target/current"
if docker compose --env-file "$env_file" -f compose.yaml ps --status running --services | grep -qx mailserver; then
  docker compose --env-file "$env_file" -f compose.yaml restart mailserver
fi
