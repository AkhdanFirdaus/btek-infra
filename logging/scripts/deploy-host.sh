#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$1
release=$2
deploy_dir=$root/logging/runtime/deploy
live=$root/logging/runtime/caddy
revision=${release##*/}
if [[ ! $revision =~ ^release\.[a-zA-Z0-9]{8}$ || $release != "$deploy_dir/$revision" || ! -d $release || -L $release ]]; then
  echo 'Invalid logging release directory.' >&2
  exit 1
fi

infra=(docker compose --project-name btek-infra --env-file "$root/.env.production" -f "$root/compose.yaml")
caddy=("${infra[@]}" exec -T caddy caddy)
routes=(ingest.users monitoring.caddy logs-ingest.caddy)
previous=()
backend_changed=false
ingress_changed=false
backup=$release/prior-ingress

compose_release() {
  local directory=$1
  shift
  GRAFANA_OIDC_SECRET_FILE="$directory/grafana-oidc-secret" docker compose --project-name btek-logging \
    --env-file /dev/null -f "$directory/central/compose.yaml" "$@"
}

install_route() {
  local source=$1 name=$2
  install -m 600 -- "$source" "$live/.$name.$revision" &&
  mv -f -- "$live/.$name.$revision" "$live/$name"
}

restore() {
  local status=$? failed=false name
  trap - EXIT
  (( status != 0 )) || return 0
  set +e
  if $ingress_changed; then
    for name in "${routes[@]}"; do
      if [[ -f $backup/$name ]]; then
        install_route "$backup/$name" "$name" || failed=true
      else
        rm -f -- "$live/$name" || failed=true
      fi
    done
    "${caddy[@]}" validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
      "${caddy[@]}" reload --config /etc/caddy/Caddyfile --adapter caddyfile || failed=true
  fi
  if $backend_changed; then
    if (( ${#previous[@]} )); then
      "${previous[@]}" up -d --wait --wait-timeout 90 || failed=true
    else
      compose_release "$release" down || failed=true
    fi
  fi
  if $failed; then
    echo 'Logging rollback needs operator attention. The staged files were retained.' >&2
  else
    rm -rf -- "$release"
  fi
  exit "$status"
}
trap restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ ! -d $live || ! -w $live || -L $live ]]; then
  echo 'Prepare a writable logging/runtime/caddy directory on Taurus before running this workflow.' >&2
  exit 1
fi
caddy_id=$("${infra[@]}" ps -q caddy)
test -n "$caddy_id" || { echo 'Deploy infrastructure and start Caddy first.' >&2; exit 1; }
mounted=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/logging"}}{{.Source}}{{end}}{{end}}' "$caddy_id")
if [[ -z $mounted || $(realpath -- "$mounted") != "$(realpath -- "$live")" ]]; then
  echo 'Caddy is missing the logging route mount. Deploy the updated infrastructure first.' >&2
  exit 1
fi
if ! "${infra[@]}" exec -T caddy grep -Fxq 'import /etc/caddy/logging/*.caddy' /etc/caddy/Caddyfile; then
  echo 'Caddyfile is missing the logging site import. Deploy the updated infrastructure first.' >&2
  exit 1
fi
docker network inspect btek-infra_logging-ingress >/dev/null
"${caddy[@]}" validate --config /etc/caddy/Caddyfile --adapter caddyfile

prior=$(readlink -- "$deploy_dir/current" || true)
retired=$(readlink -- "$deploy_dir/previous" || true)
if [[ -n $prior ]]; then
  if [[ ! $prior =~ ^release\.[a-zA-Z0-9]{8}$ || $prior == "$revision" ||
        ! -f $deploy_dir/$prior/central/compose.yaml ]]; then
    echo 'Cannot locate the previous logging release for rollback.' >&2
    exit 1
  fi
  previous=(compose_release "$deploy_dir/$prior")
elif [[ -n $(docker ps -q --filter label=com.docker.compose.project=btek-logging) ]]; then
  manual=$root/logging/central
  if [[ ! -f $manual/compose.yaml || ! -f $manual/.env ]]; then
    echo 'Existing logging stack has no recorded release or manual Compose configuration for rollback.' >&2
    exit 1
  fi
  previous=(docker compose --project-name btek-logging --env-file "$manual/.env" -f "$manual/compose.yaml")
fi

mkdir -- "$backup"
for name in "${routes[@]}"; do
  if [[ -f $live/$name ]]; then
    install -m 600 -- "$live/$name" "$backup/$name"
  fi
done
# The private release directory limits host access. The Grafana UID can read bind mounts.
chmod 0444 "$release/grafana-oidc-secret"
chmod a+r "$release/central/"{loki.yaml,grafana.ini}
chmod -R a+rX "$release/central/provisioning"
compose_release "$release" config --quiet
compose_release "$release" run --rm --no-deps loki -config.file=/etc/loki/config.yaml -verify-config=true
backend_changed=true
compose_release "$release" up -d --wait --wait-timeout 90
for endpoint in http://loki:3100/ready http://grafana:3000/api/health; do
  ready=false
  for attempt in {1..45}; do
    if "${infra[@]}" exec -T caddy wget -q -T 2 -O /dev/null "$endpoint"; then
      ready=true
      break
    fi
    sleep 2
  done
  if ! $ready; then
    printf 'Logging backend not ready from Caddy: %s\n' "$endpoint" >&2
    exit 1
  fi
done

ingress_changed=true
install_route "$release/ingest.users" ingest.users
for name in monitoring.caddy logs-ingest.caddy; do
  install_route "$release/ingress/$name" "$name"
done
"${caddy[@]}" validate --config /etc/caddy/Caddyfile --adapter caddyfile
"${caddy[@]}" reload --config /etc/caddy/Caddyfile --adapter caddyfile
if [[ -n $prior ]]; then
  ln -s -- "$prior" "$release/previous"
  mv -Tf -- "$release/previous" "$deploy_dir/previous"
fi
ln -s -- "$revision" "$release/current"
mv -Tf -- "$release/current" "$deploy_dir/current"
trap - EXIT
rm -rf -- "$backup"
if [[ $retired =~ ^release\.[a-zA-Z0-9]{8}$ && $retired != "$prior" && $retired != "$revision" ]]; then
  rm -rf -- "$deploy_dir/$retired"
fi
echo 'Logging stack deployed and Caddy reloaded.'
