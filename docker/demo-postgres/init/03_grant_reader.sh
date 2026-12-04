#!/usr/bin/env bash
set -Eeuo pipefail

psql --set=ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
GRANT CONNECT ON DATABASE eco TO reader;
GRANT USAGE ON SCHEMA serving TO reader;
GRANT SELECT ON ALL TABLES IN SCHEMA serving TO reader;
SQL

echo "Read-only access to serving views granted to reader."
