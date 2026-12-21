#!/usr/bin/env bash
# Decrypt one backup and restore it into an EMPTY database you name.
# Use a scratch database (local Docker or a new Neon branch) first; never point
# this at live without a reviewed recovery plan.
#
# Usage: RESTORE_DATABASE_URL=... ops/backup/restore-backup.sh <file.dump.gpg> <private-key.asc> <passphrase-file>
set -euo pipefail
umask 077

backup="${1:?encrypted backup file}"
private_key="${2:?private key file}"
passphrase_file="${3:?passphrase file}"
: "${RESTORE_DATABASE_URL:?RESTORE_DATABASE_URL is not set}"

if [[ -f "$backup.sha256" ]]; then (cd "$(dirname "$backup")" && sha256sum --check --quiet "$(basename "$backup").sha256"); fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -m 700 "$work/gnupg"
gpg --homedir "$work/gnupg" --batch --quiet --pinentry-mode loopback \
  --passphrase-file "$passphrase_file" --import "$private_key"
gpg --homedir "$work/gnupg" --batch --quiet --pinentry-mode loopback \
  --passphrase-file "$passphrase_file" --output "$work/restore.dump" --decrypt "$backup"

pg_restore --dbname="$RESTORE_DATABASE_URL" --no-owner --no-privileges --exit-on-error "$work/restore.dump"
echo "Restore finished from $(basename "$backup")"
