#!/usr/bin/env bash
set -euo pipefail
dms-healthcheck
[[ $(timeout 3 redis-cli -h 127.0.0.1 PING) = PONG ]]
reply=$(curl --fail --silent --max-time 3 http://127.0.0.1:11334/ping | tr -d '\r\n')
[[ ${reply,,} = pong ]]
timeout 3 bash -c 'exec 3<>/dev/tcp/127.0.0.1/25; exec 4<>/dev/tcp/127.0.0.1/993'
if [[ -d /tmp/docker-mailserver/app-smtp/current ]]; then
  timeout 3 bash -c 'exec 3<>/dev/tcp/127.0.0.1/2525'
fi
