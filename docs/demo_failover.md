# Demo backup and automatic failover (optional)

This runbook covers the **optional** demo database: a read-only copy restored once from the validated full-source backup, which serves reads when the primary PostgreSQL instance is unavailable. Demo Failover is **disabled by default** - the normal stack neither starts nor needs `demo-postgres`.

## Two operational modes

| | Default mode | Demo Failover mode |
|---|---|---|
| Start command | `docker compose up -d --build` | `docker compose --profile demo-failover up -d --build` |
| Private dump | Not required | Required at `DEMO_BACKUP_PATH` |
| `demo-postgres` | Not created or started | Started (Compose profile) |
| FastAPI target | Primary only | Primary, then demo on availability failures (`DEMO_DB_HOST`) |
| Grafana path | HAProxy → primary | HAProxy → primary, demo as TCP backup |

## Default mode (no private dump)

- `docker compose up -d --build` starts the normal stack: primary PostgreSQL, FastAPI, HAProxy (`db-router`), Grafana and Airflow. `demo-postgres` sits behind the `demo-failover` Compose profile, so the default configuration does not create or start it.
- No `eco_real_backup.dump` download and no `backups/` directory are needed. Even though `.env` keeps the default `DEMO_BACKUP_PATH`, the demo service and its backup mount are excluded from the resolved default configuration.
- The API reads Primary only. `/health` reports `active_database = primary` and `demo_fallback_configured = false`.
- Grafana reaches the primary through HAProxy (`db-router:5432`). HAProxy discovers Docker service IPs at runtime (`init-addr none` in `docker/haproxy/haproxy.cfg`), so it starts normally without the demo container.

## Demo Failover mode

### 1. Prepare and validate the backup

Download `eco_real_backup.dump` from the [team Google Drive folder](https://drive.google.com/drive/folders/1O-u_dPB6MqnOICOzNCt_DY_t5YcwQLYS?usp=drive_link) through the team's approved channel, and place it at the configured `DEMO_BACKUP_PATH` (default `./backups/eco_real_backup.dump`).

PowerShell verification:

```powershell
New-Item -ItemType Directory -Force backups | Out-Null
Get-FileHash .\backups\eco_real_backup.dump -Algorithm SHA256
(Get-Item .\backups\eco_real_backup.dump).Length
```

Expected SHA-256:
`0E27E508A6CBE4762E4A36601832CA076768DF9BD2904B50F40E413CBC078F98`

Expected size: `1309340` bytes.

The binary dump is intentionally ignored by Git. Do not commit it.

### 2. Configure Grafana and FastAPI failover

FastAPI needs both settings to fall back to the bundled demo database:

- **Compose profile `demo-failover`** creates and starts the `demo-postgres` container (with its own `demo-pgdata` volume).
- **`DEMO_DB_HOST=demo-postgres` in `.env`** makes the FastAPI add the demo database as a fallback target. Without it the API keeps talking to the primary only, even when the demo container is running.

With only the profile enabled, HAProxy can use the demo as Grafana’s TCP
backup. FastAPI continues to read from the primary unless `DEMO_DB_HOST` is set.

Then start:

```powershell
docker compose --profile demo-failover up -d --build
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

On first start, `demo-postgres` verifies the mounted dump's exact size and SHA-256 before running `pg_restore`, into its own persistent `demo-pgdata` volume - never the primary `pgdata` volume. A missing or mismatched dump makes the demo initialization fail closed (the backup bind mount uses `create_host_path: false`, so Docker does not silently create a directory for a missing file). The demo service is not published to a host port, and Compose considers it healthy only after the read-only `reader` account can query `serving.v_latest_prices`.

The `api` and `db-router` can start independently of the demo restore.
Compose reports the demo’s SQL readiness, while HAProxy uses its own TCP
checks to decide whether the demo backend can receive traffic.

### 3. Verify automatic failover safely

This test stops only the primary PostgreSQL container. It does not delete or reset any volume.

Check the demo’s SQL readiness before stopping the primary:

```powershell
docker compose --profile demo-failover ps demo-postgres
```

Continue only once `demo-postgres` shows `healthy`.

```powershell
docker compose stop postgres
Start-Sleep -Seconds 6
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod http://localhost:8000/prices/latest
```

Expected health response while primary is stopped:

- `status = degraded`
- `active_database = demo_fallback`
- `primary_available = false`
- `demo_fallback_available = true`

The API endpoints return rows from the verified demo snapshot. Grafana uses `db-router:5432`; HAProxy checks PostgreSQL TCP availability every 2 seconds and selects the `backup` server after the primary has two failed checks. HAProxy can select the demo as soon as its TCP checks pass.

Bring the primary back:

```powershell
docker compose start postgres
Start-Sleep -Seconds 8
Invoke-RestMethod http://localhost:8000/health
```

The API prefers primary again as soon as it is queryable. HAProxy returns new Grafana connections to primary after two successful checks.

### 4. FastAPI fallback: availability errors only

FastAPI falls back to the demo database **only** on recognized database availability/connection failures (`_is_availability_failure` in `api/main.py`). It does **not** fall back on any PostgreSQL query error.

**Eligible for fallback:**

| Error | SQLSTATE | Example cause |
|---|---|---|
| Connection-layer failure (no SQLSTATE) | none | connection refused, timeout, lost connection (`OperationalError` / `InterfaceError`) |
| Connection exception class | `08xxx` | e.g. `08006` connection failure |
| Admin shutdown | `57P01` | `postgres` stopped with `docker compose stop` |
| Crash shutdown / recovery in progress | `57P02` | server crash recovery |
| Cannot connect now | `57P03` | server starting up |
| Too many connections | `53300` | connection-capacity exhaustion |

**NOT eligible - surfaced as HTTP 500, the demo is never tried:**

| Error | SQLSTATE | Why it must surface |
|---|---|---|
| Undefined table/view | `42P01` | missing serving view = schema defect, not unavailability |
| Insufficient privilege | `42501` | permission defect |
| Invalid password | `28P01` | credential defect |
| Syntax error | `42601` | query/application defect |
| Any other query/application error | - | real defects must not silently serve stale Demo data |

- When **both** configured databases are unavailable, the API returns **HTTP 503**; it does not claim a working fallback.
- `/health` applies the same classification: a non-availability error is surfaced as HTTP 500 instead of being silently reinterpreted as unavailability that activates the demo.
- Tests enforcing this policy live in `tests/test_demo_failover.py` (SQLSTATE classification, health accuracy, no-demo-config, request isolation).

### 5. `X-Data-Source` response header

Successful responses from the four data endpoints carry an `X-Data-Source` header showing which database actually served the request:

| Endpoint | Header values |
|---|---|
| `/prices/latest` | `primary` or `demo_fallback` |
| `/products/{product_id}/history` | `primary` or `demo_fallback` |
| `/index` | `primary` or `demo_fallback` |
| `/pipeline/status` | `primary` or `demo_fallback` |

- `primary`: the response came from the primary database.
- `demo_fallback`: the response came from the frozen demo snapshot.
- The header is set **per request** (each endpoint receives the response object and sets it from the database that served that read) - there is no shared global state.
- Error responses (HTTP 500 / 503) do not carry the header, and `/health` does not either - `/health` reports the active database in its JSON body instead.

Verification example:

```powershell
curl.exe -i http://localhost:8000/prices/latest
# look for:  x-data-source: primary
```

### 6. Two separate failover mechanisms

- **FastAPI application-level fallback:** per read, tries the primary then the demo target, switching only on availability failures (section 4). It is enabled by `DEMO_DB_HOST`.
- **HAProxy TCP routing (Grafana):** `db-router` prefers the primary PostgreSQL server and uses the demo server as a TCP `backup`. It checks TCP availability (`inter 2s fall 2 rise 2`). Compose separately checks whether the demo reader can query the serving view. HAProxy does not use that status, so it can send Grafana connections to a TCP-reachable backend even when a view is missing or a query fails. A schema-level problem on the primary may need manual Grafana datasource failover.

This is **not database replication**: the demo database is a frozen snapshot restored once from the backup, and the primary keeps accepting writes. Airflow remains connected directly to the primary and never writes into the demo database.

### 7. Important boundaries

- Do **not** run `docker compose down -v` as part of a recovery test. It deletes the primary PostgreSQL, Airflow, and Grafana volumes.
- Do not point Airflow's metadata connection or `eco_db` write connection at the demo database. The demo snapshot is for read-only presentation traffic.
- Source/API failure (Metro, FX/Gold API, World Bank, or CBE) does **not** trigger database failover: a failed extraction does not replace the last successful warehouse snapshot; the existing primary DWH snapshot remains the source of truth.
- The demo archive is restored only when the `demo-pgdata` volume is empty. Replacing the file on disk does not overwrite an already initialized demo database. If the first restore fails, correct the archive and remove **only the demo volume** before retrying; never remove the primary `pgdata` volume. In PowerShell, identify the exact volume with `docker volume ls` (the name ends in `_demo-pgdata`) and remove only that volume after stopping the demo service.

## Verified end-to-end failover test (2026-12-03/04)

Executed on branch `feature/demo-backup-failover` @ `0574f2e` (workstation with
an **empty primary DWH** - `fact_price = 0`, which makes the data source
unambiguous: primary serves `[]`, demo serves 14 rows). All results below were
captured with raw HTTP bodies and direct SQL, not inferred from HTTP 200 alone.

| Phase | Actual result |
|---|---|
| Baseline | `/health` = `ok`, `active_database = primary`, both DBs healthy; `/prices/latest` = `[]` (primary empty - correct) |
| **Primary failure** (`docker compose stop postgres`) | failover detected **~6.1 s** after the stop command; `/health` = `degraded / demo_fallback`; `/prices/latest` = HTTP 200 with **14 real rows** from the demo snapshot |
| **HAProxy routing (primary down)** | read-only query through `db-router:5432` → **14 rows** (HAProxy routed the new connection to the `demo` backup server) |
| **Primary recovery** (`docker compose start postgres`) | healthy again in ~6 s; API back to `ok / primary` after **~2.7 s**; `/prices/latest` = `[]` again |
| **HAProxy failback** | returns to primary after convergence (`rise 2` × `inter 2s`, ~4–6 s): immediately after restart the router may still serve the demo for a few seconds, then new connections go to primary (verified 0 rows at +4s/+8s/+12s) |
| **Total database failure** (both stopped) | `/health` and `/prices/latest` both return **HTTP 503** - the intended behavior, not 500/timeout |
| Final recovery | all services healthy/Up again; demo `serving.v_latest_prices` still **14 rows** (snapshot intact); Airflow scheduler/web recovered after the temporary primary outage |

Notes from the same test run:

- **FastAPI app-level fallback and HAProxy routing are two separate
  mechanisms** and were tested independently: FastAPI tries primary then demo
  directly (per-read failover); HAProxy routes Grafana connections by TCP
  health checks only. A TCP check cannot detect a schema/view problem while
  the server still accepts connections - that gap is covered by the
  SQL-level healthcheck on the demo container itself.
- **This is NOT database replication.** The demo database is a frozen
  snapshot restored once from the backup; the primary keeps accepting
  writes. No replication was tested or exists.
- The first-start failure mode observed during bring-up: a **missing dump
  file** made Docker create a directory at the bind-mount path (short bind
  syntax), the restore aborted, and the container restarted with skipped
  initialization (unhealthy permanently). Fixed in `docker-compose.yml` with
  the long bind syntax and `bind.create_host_path: false` (fail closed when
  the dump is missing).
- Logs during all phases showed error type names only (e.g.
  `OperationalError`); no credentials or secrets were printed.

## Service overview

| Component | Primary path | Fallback behavior |
|---|---|---|
| FastAPI | `postgres:5432/eco` | Retries reads against `demo-postgres` **only on availability failures**; requires `DEMO_DB_HOST` (opt-in) |
| Grafana | `db-router:5432` → primary PostgreSQL | HAProxy switches to the demo PostgreSQL server on TCP failure |
| Airflow | Direct primary PostgreSQL | No failover to demo; pipeline writes remain isolated |
