# Clean Installation Verification — Checklist 8.9

**Result: PASS (based on the local execution report supplied by the project team)**  
**Test date:** 2026-12-01  
**Repository:** https://github.com/Ali-Ahmed-Farag/DEPI-Data-Engineering-Graduation-Project

## 1. Test scope and provenance

This report records the clean-install verification performed by OpenCode on a Windows development machine. The execution details below are transcribed from the completed test report supplied to the project review. The assistant did not independently execute the Docker workload on that Windows machine.

The test was performed against a fresh clone of `main` at:

- **Tested branch:** `main`
- **Tested commit:** `2a805db31ebf18632cfd2ee0763175721d434b8f`
- **Clone directory:** `D:\\pr49-clean-install-test\\DEPI-Data-Engineering-Graduation-Project`
- **Compose project:** `eco-pr49-clean`

At the time of verification, PR #49's head was `a69086be8ba4c72b91669f1c8119cb442df4d699`. The tested `main` and PR head differed only in documentation/checklist changes; no application-code changes were reported between them.

## 2. Isolation and safety

The original working tree was `D:\\DEPI-Data-Engineering-Graduation-Project`, branch `feature/r2-metro-dag-docs` at `9a03537`. Its Git working tree was clean before and after the test; the original repository directory was not modified.

Environment details:

- Docker Desktop 29.8.0; Docker Compose v5.5.1.
- Available RAM was initially approximately 330 MB. To avoid memory exhaustion, the three unrelated `ecommerce_*` containers were temporarily stopped and restarted after the test.
- Existing host-port collisions were avoided by remapping the isolated stack to ports `15432`, `18080`, `8000`, and `13000`.
- The Compose file's six fixed `container_name` declarations were cleared through a temporary override.
- The isolated stack used its own Compose project name, project-scoped volumes, and network.
- A fresh local `.env` was generated from `.env.example`; the original `.env` was not read or copied.
- The resolved Compose configuration was inspected before startup to check container names, ports, volumes, and networks.

The isolated stack was later stopped with `docker compose down` (without `-v`). Its volumes were retained for inspection. The three unrelated `ecommerce_*` containers were restarted.

## 3. Fresh installation

The clean clone was created from the repository's remote `main` branch and had a clean Git working tree.

Commands followed the documented installation process:

```powershell
cp .env.example .env
docker compose up -d --build
docker compose ps
```

Startup result:

| Component | Verification | Result |
|---|---|---|
| PostgreSQL | Container healthcheck | PASS — healthy |
| Airflow init | Container exit code | PASS — 0 |
| Airflow scheduler | Health/heartbeat, no restarts or OOM | PASS |
| Airflow webserver | `GET /health` on port 18080 | PASS — HTTP 200 |
| FastAPI | `GET /health` on port 8000 | PASS — `{"status":"ok"}` |
| Grafana | `GET /api/health` on port 13000 | PASS — database `ok`, version 13.3.2 |

No startup errors were reported in the inspected log tails.

## 4. Data visibility — synthetic demo data

The database was checked immediately after Compose startup and was empty:

- `serving.v_latest_prices`: 0 rows.
- `GET /prices/latest`: empty array.

This confirms that `docker compose up -d` starts the services but does not, by itself, populate demo records.

The documented demo procedure in `docs/warehouse.md` was then executed against the isolated development database:

```powershell
docker compose exec postgres psql -U eco_admin -d eco -f /sql/tests/demo_data.sql
```

The resulting records were explicitly identified as **synthetic/mock demo data**, not as real collected economic data.

| Serving view | Result |
|---|---:|
| `serving.v_latest_prices` | 10 rows |
| `serving.v_product_history` | 300 rows |
| `serving.v_basket_index` | 30 rows |
| `serving.v_pipeline_status` | 0 rows (expected; no pipeline had run yet) |

The demo basket index ranged from 100.00 to 111.31. The following API endpoints returned records:

- `GET /prices/latest`
- `GET /products/DEMO-milk/history`
- `GET /index`

Both provisioned Grafana dashboards were present:

- Economic Analytics
- Pipeline Health

## 5. Separate verification — real Metro data

Separately from the synthetic demo-data test, the `metro_daily` DAG was unpaused and manually triggered.

Reported outcome:

- DAG run succeeded in approximately 51 seconds.
- Real Metro Markets prices for 2026-12-01 appeared in serving data.
- Examples included Labanita Full Cream Milk 1L at EGP 59.99 and Whole Chicken 1Kg at EGP 141.99.
- 14/14 reported quality checks passed.
- 0 records were rejected.
- `serving.v_pipeline_status` showed a successful run.

**R4 follow-up:** a single manual trigger was reported to have produced two successful `ops.pipeline_runs` rows approximately four seconds apart. This needs separate investigation; it did not prevent the reported DAG execution from succeeding.

Synthetic demo data and real source data were kept separate in the verification.

## 6. Evidence inventory and limitations

The local evidence directory was reported as:

`D:\\pr49-clean-install-test\\evidence\\`

Reported artifacts:

1. `01_compose_ps.txt`
2. `02_health_checks.txt`
3. `03_fresh_empty_state.txt`
4. `04_serving_views.sql.out.txt`
5. `05_api_prices_latest.json`
6. `06_api_product_history.json`
7. `07_api_index.json`
8. `08_grafana_dashboards.json`
9. `09_metro_real_run.txt`
10–12. Log-tail artifacts (three files; exact names remain in the local evidence directory).

The report and these raw artifacts were reported as saved locally. Only this Markdown report is being committed to the PR; the raw text/JSON artifacts have not been uploaded because they were not available to this GitHub session.

No PNG screenshots were generated because the Grafana image-renderer plugin was unavailable. Dashboard provisioning was checked through the available JSON/API output instead.

## 7. Checklist assessment

**8.9 — PASS**, based on the reported clean clone, isolated Compose startup, service health checks, visible synthetic demo records through SQL/API/Grafana, and a separately successful real `metro_daily` run.

This evidence supports checklist item 8.9. The raw artifact pack remains local and can be attached separately by a team member with access to the Windows test directory.

## 8. Reproduction note

The test used an isolated Compose project and a fresh clone; it did not reuse the original project's database volume or modify the original Git working tree. The original stack was left intact and unrelated containers were restarted after the isolated test.
