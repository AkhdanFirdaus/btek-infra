#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/lineage" "$tmp/bin"
printf '#!/bin/sh\nexit 0\n' > "$tmp/bin/docker"
chmod +x "$tmp/bin/docker"
export PATH="$tmp/bin:$PATH" RENEWED_LINEAGE="$tmp/lineage"
openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj /CN=mail.test \
  -keyout "$tmp/lineage/privkey.pem" -out "$tmp/lineage/fullchain.pem" 2>/dev/null
"$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" >/dev/null
first=$(readlink "$tmp/tls/current")
test -r "$tmp/tls/fullchain.pem"
test "$(stat -c %a "$tmp/tls/privkey.pem" --dereference)" = 600
"$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" >/dev/null
second=$(readlink "$tmp/tls/current")
test "$first" != "$second"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$tmp/lineage/privkey.pem" 2>/dev/null
if "$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" >/dev/null 2>&1; then
  echo 'Mismatched key was accepted' >&2; exit 1
fi
test "$(readlink "$tmp/tls/current")" = "$second"
echo 'Certificate installation, renewal and mismatch rejection passed'
