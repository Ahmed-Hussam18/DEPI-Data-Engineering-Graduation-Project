"""FastAPI failover tests: database selection, error classification, health
accuracy, and the X-Data-Source response header (PR #68 reviewer feedback).

Everything runs against fakes: no database, no network, no Docker.
"""
import psycopg2.errors
import pytest
from fastapi import HTTPException

from api import main

# ------------------------------------------------------------------ fakes


class FakeResponse:
    """Minimal stand-in for fastapi.Response used when calling endpoint
    functions directly (no HTTP layer needed)."""

    def __init__(self):
        self.headers = {}


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        self.query = query

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows
        self.readonly = False
        self.closed = False

    def set_session(self, readonly=False):
        self.readonly = readonly

    def cursor(self, cursor_factory=None):
        return FakeCursor(self.rows)

    def close(self):
        self.closed = True


def configure_databases(monkeypatch):
    monkeypatch.setenv("DB_HOST", "primary-db")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_NAME", "eco")
    monkeypatch.setenv("DB_USER", "reader")
    monkeypatch.setenv("DB_PASSWORD", "primary-password")
    monkeypatch.setenv("DEMO_DB_HOST", "demo-postgres")
    monkeypatch.setenv("DEMO_DB_PORT", "5432")
    monkeypatch.setenv("DEMO_DB_NAME", "eco")
    monkeypatch.setenv("DEMO_DB_USER", "reader")
    monkeypatch.setenv("DEMO_DB_PASSWORD", "demo-password")


class RecordingConnect:
    """Fake psycopg2.connect that records hosts and raises per-host errors."""

    def __init__(self, host_errors):
        self.host_errors = host_errors  # host -> exception (or None)
        self.hosts = []

    def __call__(self, **config):
        self.hosts.append(config["host"])
        exc = self.host_errors.get(config["host"])
        if exc is not None:
            raise exc
        return FakeConnection([{"product_id": "DEMO-1", "price": 42}])


def monkeypatch_connect(monkeypatch, host_errors):
    recorder = RecordingConnect(host_errors)
    monkeypatch.setattr(main.psycopg2, "connect", recorder)
    return recorder


# ------------------------------------------------------- classifier helpers


def connection_refused():
    """Client-side connection failure: no SQLSTATE (pgcode = None)."""
    return psycopg2.OperationalError("connection refused")


def _pg_error(base_cls, sqlstate, message):
    """Build an error whose pgcode matches a real server response.

    psycopg2 error classes constructed directly carry pgcode = None; a real
    server response sets it from libpq. Subclassing overrides the read-only
    member descriptor so the classifier sees the actual SQLSTATE.
    """
    class _PgError(base_cls):
        pgcode = sqlstate

    return _PgError(message)


def undefined_table_error():
    return _pg_error(psycopg2.errors.UndefinedTable, "42P01",
                     'relation "serving.v_latest_prices" does not exist')


def insufficient_privilege_error():
    return _pg_error(psycopg2.errors.InsufficientPrivilege, "42501",
                     "permission denied for view v_latest_prices")


def invalid_password_error():
    return _pg_error(psycopg2.OperationalError, "28P01",
                     'password authentication failed for user "reader"')


def syntax_error():
    return _pg_error(psycopg2.errors.SyntaxError, "42601",
                     "syntax error at or near")


# --------------------------------------------------- 1. database selection


def test_primary_selected_when_healthy(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(monkeypatch, {"primary-db": None, "demo-postgres": None})

    rows, source = main.fetch_all("SELECT 42")

    assert rows == [{"product_id": "DEMO-1", "price": 42}]
    assert source == "primary"
    assert recorder.hosts == ["primary-db"]  # demo never contacted


def test_demo_selected_on_primary_connection_failure(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": connection_refused(),
            "demo-postgres": None,
        },
    )

    __rows, source = main.fetch_all("SELECT 42")

    assert source == "demo_fallback"
    assert recorder.hosts == ["primary-db", "demo-postgres"]


def test_503_when_both_databases_unavailable(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": connection_refused(),
            "demo-postgres": connection_refused(),
        },
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert error.value.status_code == 503


def test_no_demo_target_when_demo_db_host_unset(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch.delenv("DEMO_DB_HOST")
    recorder = monkeypatch_connect(
        monkeypatch, {"primary-db": psycopg2.OperationalError("primary is unavailable")}
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert error.value.status_code == 503
    assert recorder.hosts == ["primary-db"]  # no demo attempt


def test_normal_primary_operation_without_demo_configuration(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch.delenv("DEMO_DB_HOST")
    recorder = monkeypatch_connect(monkeypatch, {"primary-db": None})

    __rows, source = main.fetch_all("SELECT 42")

    assert source == "primary"
    assert recorder.hosts == ["primary-db"]


# --------------------------------------- 2. error classification (SQLSTATE)


def test_sqlstate_class_08_triggers_fallback(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": psycopg2.errors.ConnectionFailure("connection exception"),
            "demo-postgres": None,
        },
    )

    __rows, source = main.fetch_all("SELECT 42")

    assert source == "demo_fallback"
    assert recorder.hosts == ["primary-db", "demo-postgres"]


def test_admin_shutdown_57P01_triggers_fallback(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": psycopg2.errors.AdminShutdown("admin shutdown"),
            "demo-postgres": None,
        },
    )

    _, source = main.fetch_all("SELECT 42")
    assert source == "demo_fallback"


def test_missing_view_42P01_does_not_trigger_fallback(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": undefined_table_error(),
            "demo-postgres": None,
        },
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert error.value.status_code == 500  # surfaced, not demo
    assert recorder.hosts == ["primary-db"]  # demo never attempted


def test_insufficient_privilege_42501_does_not_trigger_fallback(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": insufficient_privilege_error(),
            "demo-postgres": None,
        },
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert error.value.status_code == 500
    assert recorder.hosts == ["primary-db"]


def test_invalid_password_28P01_does_not_trigger_fallback(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": invalid_password_error(),
            "demo-postgres": None,
        },
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert error.value.status_code == 500  # surfaced, not mislabeled as outage
    assert recorder.hosts == ["primary-db"]


def test_query_syntax_error_does_not_trigger_fallback(monkeypatch):
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": syntax_error(),
            "demo-postgres": None,
        },
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert error.value.status_code == 500
    assert recorder.hosts == ["primary-db"]


def test_original_error_surfaced_not_demo_success(monkeypatch):
    """The surfaced failure must carry the primary error, never a demo success."""
    configure_databases(monkeypatch)
    recorder = monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": undefined_table_error(),
            "demo-postgres": None,
        },
    )

    with pytest.raises(HTTPException) as error:
        main.fetch_all("SELECT 42")

    assert "primary" in str(error.value.detail)
    assert error.value.status_code != 503
    assert recorder.hosts == ["primary-db"]


# ------------------------------------------------------------ 3. /health


def test_health_reports_primary_when_demo_not_configured(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch.delenv("DEMO_DB_HOST")
    monkeypatch_connect(monkeypatch, {"primary-db": None})

    assert main.health_check() == {
        "status": "ok",
        "active_database": "primary",
        "primary_available": True,
        "demo_fallback_configured": False,
        "demo_fallback_available": False,
    }


def test_health_reports_demo_fallback_on_genuine_unavailability(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": connection_refused(),
            "demo-postgres": None,
        },
    )

    assert main.health_check() == {
        "status": "degraded",
        "active_database": "demo_fallback",
        "primary_available": False,
        "demo_fallback_configured": True,
        "demo_fallback_available": True,
    }


def test_health_returns_503_when_neither_available(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": connection_refused(),
            "demo-postgres": connection_refused(),
        },
    )

    with pytest.raises(HTTPException) as error:
        main.health_check()

    assert error.value.status_code == 503


def test_health_does_not_reinterpret_missing_view_as_unavailable(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": undefined_table_error(),
            "demo-postgres": None,
        },
    )

    with pytest.raises(HTTPException) as error:
        main.health_check()

    # surfacing an actual error (500), NOT primary_available=false + demo
    assert error.value.status_code == 500
    assert error.value.detail is not None


# ------------------------------------------ 4. X-Data-Source header


def fake_response():
    return FakeResponse()


def test_data_source_header_on_all_data_endpoints(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(monkeypatch, {"primary-db": None})

    response = fake_response()
    rows = main.get_latest_prices(response)
    assert response.headers["X-Data-Source"] == "primary"
    assert rows[0]["product_id"] == "DEMO-1"

    response = fake_response()
    rows = main.get_product_history("DEMO-1", response)
    assert response.headers["X-Data-Source"] == "primary"

    response = fake_response()
    rows = main.get_index(response)
    assert response.headers["X-Data-Source"] == "primary"

    response = fake_response()
    rows = main.get_pipeline_status(response)
    assert response.headers["X-Data-Source"] == "primary"


def test_data_source_header_is_demo_on_fallback(monkeypatch):
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": connection_refused(),
            "demo-postgres": None,
        },
    )

    response = fake_response()
    main.get_latest_prices(response)
    assert response.headers["X-Data-Source"] == "demo_fallback"

    response = fake_response()
    main.get_product_history("DEMO-1", response)
    assert response.headers["X-Data-Source"] == "demo_fallback"

    response = fake_response()
    main.get_index(response)
    assert response.headers["X-Data-Source"] == "demo_fallback"

    response = fake_response()
    main.get_pipeline_status(response)
    assert response.headers["X-Data-Source"] == "demo_fallback"


def test_header_tracks_current_request_not_shared_state(monkeypatch):
    """Consecutive requests must each carry their own source: no global
    mutable state may leak the previous request's database into the next."""
    configure_databases(monkeypatch)

    # first request: primary healthy
    recorder = monkeypatch_connect(monkeypatch, {"primary-db": None, "demo-postgres": None})
    response = fake_response()
    main.get_latest_prices(response)
    assert response.headers["X-Data-Source"] == "primary"

    # second request: primary now unavailable
    recorder.host_errors["primary-db"] = connection_refused()
    response = fake_response()
    main.get_latest_prices(response)
    assert response.headers["X-Data-Source"] == "demo_fallback"

    # third request: primary healthy again
    recorder.host_errors["primary-db"] = None
    response = fake_response()
    main.get_latest_prices(response)
    assert response.headers["X-Data-Source"] == "primary"


def test_rows_structure_unchanged_by_header_mechanism(monkeypatch):
    """The header mechanism must not change the JSON response structure: rows
    stay plain dicts as before (FastAPI serializes dates as before)."""
    configure_databases(monkeypatch)
    monkeypatch_connect(
        monkeypatch,
        {
            "primary-db": None,
        },
    )

    rows, _source = main.fetch_all(
        "SELECT product_id, price_date, price FROM serving.v_product_history"
    )
    assert rows == [{"product_id": "DEMO-1", "price": 42}]
