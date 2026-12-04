import logging
import os
from contextlib import closing

import psycopg2
from fastapi import FastAPI, HTTPException, Response
from psycopg2.extras import RealDictCursor

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Egypt Economic Intelligence Platform",
    description="API for Egyptian economic data and indicators.",
    version="0.2.0",
)

HEALTH_QUERY = "SELECT 1 FROM serving.v_latest_prices LIMIT 1"

# SQLSTATEs that represent genuine database unavailability (task 7.9 reviewer
# feedback): admin shutdown, crash recovery pending, and connection-capacity
# exhaustion. Schema (42P01), permission (42501), authentication (28P01) and
# query errors are deliberately NOT in this set - they must surface instead of
# silently activating the older demo snapshot.
AVAILABILITY_SQLSTATES = frozenset({"57P01", "57P02", "57P03", "53300"})


def _is_availability_failure(exc: Exception) -> bool:
    """True only for connection/availability failures.

    Server-side errors are classified by SQLSTATE: connection-class codes
    (08xxx) and the shutdown/unavailability states above mean the database is
    genuinely unavailable and the demo fallback may serve. A missing view,
    insufficient privileges, an invalid password, or a query error must
    surface instead. Connection-layer failures (refused, timeout, lost) carry
    no SQLSTATE and are treated as availability failures.
    """
    if not isinstance(exc, psycopg2.Error):
        return False
    pgcode = getattr(exc, "pgcode", None)
    if pgcode:
        return pgcode.startswith("08") or pgcode in AVAILABILITY_SQLSTATES
    return isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError))


def _database_targets():
    """Return the primary database followed by the optional demo snapshot.

    The demo fallback target is added only when DEMO_DB_HOST is explicitly
    configured (Demo Failover mode); the default stack needs only the primary.
    """
    connect_timeout = max(1, int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "3")))
    primary = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "5432")),
        "dbname": os.getenv("DB_NAME", "eco"),
        "user": os.getenv("DB_USER", "reader"),
        "password": os.getenv("DB_PASSWORD"),
        "connect_timeout": connect_timeout,
    }
    targets = [("primary", primary)]

    demo_host = os.getenv("DEMO_DB_HOST")
    if demo_host:
        demo = {
            "host": demo_host,
            "port": int(os.getenv("DEMO_DB_PORT", "5432")),
            "dbname": os.getenv("DEMO_DB_NAME", primary["dbname"]),
            "user": os.getenv("DEMO_DB_USER", primary["user"]),
            "password": os.getenv("DEMO_DB_PASSWORD", primary["password"]),
            "connect_timeout": connect_timeout,
        }
        targets.append(("demo_fallback", demo))

    return targets


def _query_database(connection_config, query: str, params=None):
    """Run one read-only query against a single database target."""
    with closing(psycopg2.connect(**connection_config)) as connection:
        connection.set_session(readonly=True)
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]


def fetch_all(query: str, params=None):
    """Read from primary first, then the demo snapshot on genuine unavailability.

    Returns (rows, source_name) so callers can label the response with the
    database that actually served the request. Blocked/schema/permission/query
    errors surface instead of silently serving older snapshot data.

    Falls back to the demo database ONLY on availability failures:
    connection refused/timeout/lost, SQLSTATE class 08 (connection
    exceptions), and server shutdown/unavailability states (57P01, 57P02,
    57P03, 53300).
    """
    last_availability_error = None
    for target_name, connection_config in _database_targets():
        try:
            rows = _query_database(connection_config, query, params)
            return rows, target_name
        except psycopg2.Error as exc:
            if not _is_availability_failure(exc):
                # Schema/permission/authentication/query errors are real
                # defects: surface them instead of silently serving the
                # older demo snapshot while Grafana stays on the primary.
                logger.error(
                    "Non-availability database error from %s (%s); surfacing instead of falling back",
                    target_name,
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=500,
                    detail=f"Database query failed on {target_name} ({type(exc).__name__})",
                ) from exc
            last_availability_error = exc
            logger.warning(
                "Read from %s database unavailable (%s); trying the next configured target",
                target_name,
                type(exc).__name__,
            )

    raise HTTPException(
        status_code=503,
        detail="No configured database could serve this request",
    ) from last_availability_error


@app.get("/health")
def health_check():
    """Report primary/fallback readiness; keep the API healthy when demo data is available.

    Schema/permission/query errors are surfaced as HTTP 500 instead of being
    silently reinterpreted as an availability failure that activates the demo
    snapshot.
    """
    targets = _database_targets()
    availability = {}
    for target_name, connection_config in targets:
        try:
            _query_database(connection_config, HEALTH_QUERY)
            availability[target_name] = True
        except psycopg2.Error as exc:
            if not _is_availability_failure(exc):
                logger.error(
                    "Non-availability database error from %s (%s); surfacing instead of reporting the target unavailable",
                    target_name,
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=500,
                    detail=f"Database query failed on {target_name} ({type(exc).__name__})",
                ) from exc
            logger.debug("Database health probe failed (%s)", type(exc).__name__)
            availability[target_name] = False

    primary_available = availability.get("primary", False)
    demo_available = availability.get("demo_fallback", False)

    if not primary_available and not demo_available:
        raise HTTPException(
            status_code=503,
            detail="Primary and demo fallback databases are unavailable",
        )

    using_fallback = not primary_available and demo_available
    return {
        "status": "degraded" if using_fallback else "ok",
        "active_database": "demo_fallback" if using_fallback else "primary",
        "primary_available": primary_available,
        "demo_fallback_configured": len(targets) > 1,
        "demo_fallback_available": demo_available,
    }


@app.get("/prices/latest")
def get_latest_prices(response: Response):
    rows, source = fetch_all(
        """
        SELECT *
        FROM serving.v_latest_prices
        ORDER BY product_id, source
        """
    )
    response.headers["X-Data-Source"] = source
    return rows


@app.get("/products/{product_id}/history")
def get_product_history(product_id: str, response: Response):
    rows, source = fetch_all(
        """
        SELECT *
        FROM serving.v_product_history
        WHERE product_id = %s
        ORDER BY price_date, source
        """,
        (product_id,),
    )
    response.headers["X-Data-Source"] = source
    return rows


@app.get("/index")
def get_index(response: Response):
    rows, source = fetch_all(
        """
        SELECT *
        FROM serving.v_basket_index
        ORDER BY index_date
        """
    )
    response.headers["X-Data-Source"] = source
    return rows


@app.get("/pipeline/status")
def get_pipeline_status(response: Response):
    rows, source = fetch_all(
        """
        SELECT *
        FROM serving.v_pipeline_status
        ORDER BY source
        """
    )
    response.headers["X-Data-Source"] = source
    return rows
