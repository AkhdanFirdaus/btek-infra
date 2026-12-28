#!/bin/bash
set -Eeuo pipefail

if [[ -z "$(find /etc/dovecot/keys -type f -print -quit)" ]]; then
  echo "No Keycloak JWKS public keys found under /etc/dovecot/keys" >&2
  exit 1
fi

install -m 0644 \
  /tmp/docker-mailserver/oauth2-local.conf.ext \
  /etc/dovecot/conf.d/auth-oauth2.conf.ext

# Keep admitted submissions durable across Redis/DMS restarts; this Redis is loopback-only.
sed -i -E 's/^appendonly .*/appendonly yes/; s/^appendfsync .*/appendfsync always/' /etc/redis/redis.conf
rspamadm configtest
bash /run/btek-app-smtp/install.sh
