# Manual check, NOT for pytest (needs the live DB and temporarily inserts a bad row into raw.html_pages).
# Run from the project root (PowerShell):
# Get-Content tests\integration\run_rejected_check.py -Raw | docker compose exec -T -w /opt/airflow airflow-scheduler python -
from src.common import ops_log
from src.transform.static_site_staging import load_static_site_staging

BAD_URL = "https://integration-test.invalid/bad-page"

with ops_log.get_conn() as conn, conn.cursor() as cur:
    cur.execute(
        "INSERT INTO raw.html_pages (source, url, http_status, html) "
        "VALUES ('static_site', %s, 200, %s)",
        (BAD_URL, "<html><body>no product data here</body></html>"),
    )

run_id = ops_log.start_run("integration_test", "static_site")
try:
    rows = load_static_site_staging(run_id=run_id)
    print("rows written:", rows)

    with ops_log.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT stage, reason FROM ops.records_rejected WHERE run_id = %s",
            (run_id,),
        )
        found = cur.fetchall()
    print("rejected for run_id", run_id, ":", found)
    assert found, "FAIL: nothing logged in ops.records_rejected"
except BaseException as exc:
    ops_log.finish_run(run_id, "failed", error_message=str(exc)[:1000])
    raise
else:
    ops_log.finish_run(run_id, "success", records_count=0)
    print("PASS")
finally:
    # cleanup only
    with ops_log.get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM raw.html_pages WHERE url = %s", (BAD_URL,))