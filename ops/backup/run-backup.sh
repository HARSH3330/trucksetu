#!/usr/bin/env bash
# Take one encrypted, verified logical backup of the TransivoX database.
#
# Needs: BACKUP_DATABASE_URL (read-only backup role, direct non-pooled host),
#        pg_dump/pg_restore >= the server major version, gpg.
# Writes: $BACKUP_OUTPUT_DIR/transivox-db-<UTC stamp>.dump.gpg and a .sha256 file.
# Never prints the connection string or any table data.
set -euo pipefail
umask 077

: "${BACKUP_DATABASE_URL:?BACKUP_DATABASE_URL is not set}"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
public_key="${BACKUP_PUBLIC_KEY:-$script_dir/transivox-backup-public-key.asc}"
output_dir="${BACKUP_OUTPUT_DIR:-backup-out}"
min_tables="${BACKUP_MIN_TABLES:-50}"
min_bytes="${BACKUP_MIN_BYTES:-100000}"

[[ -s "$public_key" ]] || { echo "Backup public key not found" >&2; exit 1; }
mkdir -p "$output_dir"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
plain="$work/transivox-db-$stamp.dump"
encrypted="$output_dir/transivox-db-$stamp.dump.gpg"

echo "pg_dump: $(pg_dump --version)"
pg_dump --dbname="$BACKUP_DATABASE_URL" --format=custom --compress=9 --no-password --file="$plain"

# Check the dump is readable and complete enough before trusting it.
pg_restore --list "$plain" > "$work/toc.txt"
table_data=$(grep -c ' TABLE DATA ' "$work/toc.txt" || true)
grep -q ' TABLE DATA public alembic_version ' "$work/toc.txt" \
  || { echo "Dump has no alembic_version data; refusing it" >&2; exit 1; }
bytes=$(wc -c < "$plain")
if (( table_data < min_tables )); then echo "Dump has only $table_data tables with data (need $min_tables)" >&2; exit 1; fi
if (( bytes < min_bytes )); then echo "Dump is only $bytes bytes (need $min_bytes)" >&2; exit 1; fi

gpg_home="$work/gnupg"
mkdir -m 700 "$gpg_home"
gpg --homedir "$gpg_home" --batch --quiet --import "$public_key"
gpg --homedir "$gpg_home" --batch --yes --trust-model always \
  --recipient-file "$public_key" --encrypt --output "$encrypted" "$plain"

(cd "$output_dir" && sha256sum "$(basename "$encrypted")" > "$(basename "$encrypted").sha256")
echo "Backup OK: $(basename "$encrypted"), tables with data: $table_data, dump bytes: $bytes, encrypted bytes: $(wc -c < "$encrypted")"
