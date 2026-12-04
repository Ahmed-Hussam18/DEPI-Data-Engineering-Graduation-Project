#!/usr/bin/env bash
set -Eeuo pipefail

BACKUP_FILE="${DEMO_BACKUP_FILE:-/backups/eco_real_backup.dump}"
EXPECTED_SHA256="${DEMO_BACKUP_SHA256:?DEMO_BACKUP_SHA256 must be set}"
EXPECTED_SIZE="${DEMO_BACKUP_SIZE:?DEMO_BACKUP_SIZE must be set}"

if [[ ! -f "$BACKUP_FILE" ]]; then
  echo "ERROR: Demo backup not found: $BACKUP_FILE" >&2
  echo "Download eco_real_backup.dump from the team Drive folder before starting Docker Compose." >&2
  exit 1
fi

ACTUAL_SIZE="$(wc -c < "$BACKUP_FILE" | tr -d '[:space:]')"
ACTUAL_SHA256="$(sha256sum "$BACKUP_FILE" | awk '{print tolower($1)}')"
EXPECTED_SHA256="$(printf '%s' "$EXPECTED_SHA256" | tr '[:upper:]' '[:lower:]')"

if [[ "$ACTUAL_SIZE" != "$EXPECTED_SIZE" ]]; then
  echo "ERROR: Demo backup size mismatch. Expected $EXPECTED_SIZE bytes, got $ACTUAL_SIZE." >&2
  exit 1
fi

if [[ "$ACTUAL_SHA256" != "$EXPECTED_SHA256" ]]; then
  echo "ERROR: Demo backup SHA-256 mismatch." >&2
  echo "Expected: $EXPECTED_SHA256" >&2
  echo "Actual:   $ACTUAL_SHA256" >&2
  exit 1
fi

pg_restore --list "$BACKUP_FILE" >/dev/null
echo "Verified demo backup: $ACTUAL_SIZE bytes, SHA-256 $ACTUAL_SHA256"

pg_restore \
  --single-transaction \
  --exit-on-error \
  --no-owner \
  --no-acl \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  "$BACKUP_FILE"

echo "Demo backup restored successfully into $POSTGRES_DB."
