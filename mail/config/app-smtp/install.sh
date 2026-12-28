#!/usr/bin/env bash
# Called by DMS after native setup, and by the credential CLI before postfix reload.
set -Eeuo pipefail
umask 077
source_dir=/tmp/docker-mailserver/app-smtp/current
[[ -d $source_dir ]] || exit 0
for file in sasldb2 senders allowed; do
  [[ -s $source_dir/$file ]] || { echo 'Incomplete application SMTP generation' >&2; exit 1; }
done
install -d -m 0750 -o root -g postfix /etc/postfix/app-smtp
install -d -m 0755 /etc/postfix/sasl
for file in sasldb2 senders allowed; do
  install -m 0640 -o root -g postfix "$source_dir/$file" "/etc/postfix/app-smtp/$file.new"
  mv -f "/etc/postfix/app-smtp/$file.new" "/etc/postfix/app-smtp/$file"
done
install -m 0640 -o root -g postfix /run/btek-app-smtp/app-smtp.conf /etc/postfix/sasl/app-smtp.conf
postconf 'cyrus_sasl_config_path = /etc/postfix/sasl'
postconf -M '2525/inet=2525 inet n - n - 20 smtpd'
while IFS= read -r setting; do
  [[ -n $setting ]] && postconf -P "2525/inet/$setting"
done < /run/btek-app-smtp/listener.cf
postfix check
