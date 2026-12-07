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
export SSL_CERT_FILE="$tmp/lineage/fullchain.pem"
"$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" mail.test >/dev/null
first=$(readlink "$tmp/tls/current")
test -r "$tmp/tls/fullchain.pem"
test "$(stat -c %a "$tmp/tls/privkey.pem" --dereference)" = 600
"$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" mail.test >/dev/null
second=$(readlink "$tmp/tls/current")
test "$first" != "$second"
"$root/scripts/install-certificate.sh" "$tmp/concurrent" "$tmp/mail.env" mail.test >/dev/null &
cert_job1=$!
"$root/scripts/install-certificate.sh" "$tmp/concurrent" "$tmp/mail.env" mail.test >/dev/null &
cert_job2=$!
wait "$cert_job1"
wait "$cert_job2"
openssl x509 -in "$tmp/concurrent/fullchain.pem" -noout >/dev/null
test "$(stat -c %a "$tmp/concurrent/privkey.pem" --dereference)" = 600
if "$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" wrong.test >/dev/null 2>&1; then
  echo 'Wrong hostname was accepted' >&2; exit 1
fi
test "$(readlink "$tmp/tls/current")" = "$second"
if env -u SSL_CERT_FILE "$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" mail.test >/dev/null 2>&1; then
  echo 'Untrusted certificate was accepted' >&2; exit 1
fi
test "$(readlink "$tmp/tls/current")" = "$second"
mkdir "$tmp/near-expiry"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=mail.test \
  -keyout "$tmp/near-expiry/privkey.pem" -out "$tmp/near-expiry/fullchain.pem" 2>/dev/null
if env RENEWED_LINEAGE="$tmp/near-expiry" SSL_CERT_FILE="$tmp/near-expiry/fullchain.pem" \
  "$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" mail.test >/dev/null 2>&1; then
  echo 'Certificate with less than 24h remaining was accepted' >&2; exit 1
fi
test "$(readlink "$tmp/tls/current")" = "$second"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$tmp/lineage/privkey.pem" 2>/dev/null
if "$root/scripts/install-certificate.sh" "$tmp/tls" "$tmp/mail.env" mail.test >/dev/null 2>&1; then
  echo 'Mismatched key was accepted' >&2; exit 1
fi
test "$(readlink "$tmp/tls/current")" = "$second"
echo 'Certificate installation, renewal, concurrency, hostname, chain, near-expiry and key-mismatch checks passed'
