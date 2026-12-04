#!/usr/bin/env bash
set -Eeuo pipefail

: "${READER_PASSWORD:?READER_PASSWORD must be set for the demo reader role}"

psql --set=ON_ERROR_STOP=1 \
  --set=reader_password="$READER_PASSWORD" \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE reader LOGIN PASSWORD :'reader_password';
GRANT CONNECT ON DATABASE eco TO reader;
SQL
