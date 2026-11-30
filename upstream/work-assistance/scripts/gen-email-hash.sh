#!/bin/bash
# Gen a Dovecot password hash for the k8s mailserver and stash the plaintext
# confidentially in ./.secrets/. Hash is computed INSIDE the mailserver pod so
# the scheme always matches what Dovecot expects.
# ponytail: plaintext lives only in .secrets/ (700/600), never in git/history.
set -euo pipefail
EMAIL="${1:?usage: gen-email-hash.sh <email> [password]}"
PASS="${2:-$(openssl rand -base64 18)}"
POD=$(kubectl -n email-system get pod -l app=mailserver -o jsonpath='{.items[0].metadata.name}')
HASH=$(kubectl -n email-system exec "$POD" -- doveadm pw -s SHA512-CRYPT -p "$PASS" -u "$EMAIL")
mkdir -p .secrets && chmod 700 .secrets
printf '%s\n' "$PASS" > ".secrets/${EMAIL}.pass" && chmod 600 ".secrets/${EMAIL}.pass"
printf '%s|%s\n' "$EMAIL" "$HASH"
echo "plaintext -> .secrets/${EMAIL}.pass (600)" >&2
