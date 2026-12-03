"""Responsible-scraping retry and incomplete-batch regression tests.

Connector-level tests run without Airflow. DAG-factory tests run only where
Airflow is installed (for example, inside the Airflow image).

Blocked/challenged requests fail without retries. Ordinary transient failures
remain retryable. Metro additionally requires a complete 15-product snapshot
before transform/load may run. All connector tests use fakes; no live request
is made.
"""
from datetime import timedelta
from typing import ClassVar

import pytest

from src.connectors.base import (
    BaseConnector,
    ChallengeDetectedError,
    IncompleteExtractionError,
    ManualFileUnavailableError,
)

# ---------------------------------------------------------------- fakes


class FakeResponse:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


class FakeSession:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return FakeResponse(**page)


def page_html(pid):
    return (f"<html><head>"
            f'<meta content="{pid}" property="product:retailer_item_id"/>'
            f'<meta content="Item {pid}" property="og:title"/>'
            f'<meta content="10.5" property="product:price:amount"/>'
            f'<meta content="EGP" property="product:price:currency"/>'
            f'<meta content="in stock" property="product:availability"/>'
            f"</head></html>")


CF_PAGE = ("<html><head><title>Just a moment...</title></head><body>"
           "<script src='/cdn-cgi/challenge-platform/h/b/orchestrate'></script>"
           "</body></html>")

# ------------------------------------------------- connector level (R2)


def make_connector(session):
    from src.connectors.static_site import StaticSiteConnector

    sleeps = []
    connector = StaticSiteConnector(session=session, sleep=sleeps.append)
    return connector, sleeps


def full_basket(first_page_override):
    from src.connectors.static_site import BASKET

    pages = {e["url"]: {"status_code": 200, "text": page_html(e["product_id"])}
             for e in BASKET}
    pages.update(first_page_override)
    return pages


def test_captcha_raises_challenge_detected_error():
    """The challenge must surface as ChallengeDetectedError so the DAG layer
    can recognise it specifically (and convert it to a hard fail)."""
    from src.connectors.static_site import BASKET

    session = FakeSession(full_basket(
        {BASKET[0]["url"]: {"status_code": 200, "text": CF_PAGE}}))
    connector, _sleeps = make_connector(session)
    with pytest.raises(ChallengeDetectedError) as excinfo:
        connector.fetch()
    assert isinstance(excinfo.value, RuntimeError)   # backwards compatible
    assert "CAPTCHA" in str(excinfo.value)


def test_403_and_429_become_source_blocked_error():
    """Blocked statuses raise SourceBlockedError (a RuntimeError subclass) so
    the DAG layer converts them to a hard fail - a blocked request must never
    be retried as a way to overcome the block."""
    from src.connectors.base import SourceBlockedError
    from src.connectors.static_site import BASKET

    for status in (403, 429):
        session = FakeSession(full_basket(
            {BASKET[0]["url"]: {"status_code": status, "text": "blocked"}}))
        connector, _sleeps = make_connector(session)
        with pytest.raises(SourceBlockedError) as excinfo:
            connector.fetch()
        assert isinstance(excinfo.value, RuntimeError)   # backwards compatible
        assert str(status) in str(excinfo.value)


def test_normal_product_page_raises_nothing():
    from src.connectors.static_site import BASKET

    connector, _sleeps = make_connector(FakeSession(full_basket({})))
    assert len(connector.fetch()) == len(BASKET)


# ------------------------------------------------- DAG factory level (R4)


def build_dag(connector_cls, dag_id="test_captcha_dag", expected_records=None, retries=3):
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from src.common.pipeline import make_source_dag

    def staging_fn(run_id=None):        # never called on the failure paths
        return 0

    return make_source_dag(
        dag_id=dag_id, source="static_site", connector_cls=connector_cls,
        staging_fn=staging_fn, staging_table="staging.prices_clean",
        fact_table="dwh.fact_price", load_sql="load_prices.sql",
        expected_records=expected_records, retries=retries,
    )


class _FakeTI:
    def xcom_pull(self, task_ids=None):
        return None


class _FakeStoreConnector(BaseConnector):
    """Connector whose run() raises the configured exception; store_raw is a
    no-op so nothing touches a database and nothing touches the network."""
    name = "static_site"

    def __init__(self, exc):
        self.exc = exc

    def fetch(self):
        raise self.exc

    def store_raw(self, raw):
        pass

    def parse(self, raw):
        return []

    def validate(self, rows):
        return [], []


def test_challenge_becomes_airflow_fail_exception():
    """CAPTCHA => AirflowFailException => the task fails for good and Airflow
    does NOT schedule retries (that is AirflowFailException's contract)."""
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from airflow.exceptions import AirflowFailException

    dag = build_dag(lambda: _FakeStoreConnector(
        ChallengeDetectedError("static_site: CAPTCHA challenge at ...")))
    task = dag.task_dict["extract_and_validate"]
    with pytest.raises(AirflowFailException) as excinfo:
        task.python_callable(_FakeTI())
    assert "CAPTCHA" in str(excinfo.value)


def test_blocked_becomes_airflow_fail_exception():
    """HTTP 403/429 => AirflowFailException => immediate stop, no retries."""
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from airflow.exceptions import AirflowFailException

    from src.connectors.base import SourceBlockedError

    dag = build_dag(lambda: _FakeStoreConnector(
        SourceBlockedError("static_site: blocked by the site (HTTP 403)")))
    task = dag.task_dict["extract_and_validate"]
    with pytest.raises(AirflowFailException) as excinfo:
        task.python_callable(_FakeTI())
    assert "403" in str(excinfo.value)


def test_plain_error_is_not_converted_keeps_retry_policy():
    """Any other error propagates as-is (NOT AirflowFailException), so it
    keeps the normal retry policy (retries=3, retry_delay=5 min)."""
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from airflow.exceptions import AirflowFailException

    dag = build_dag(lambda: _FakeStoreConnector(RuntimeError("transient boom")))
    task = dag.task_dict["extract_and_validate"]
    with pytest.raises(RuntimeError) as excinfo:
        task.python_callable(_FakeTI())
    assert not isinstance(excinfo.value, AirflowFailException)
    assert "transient boom" in str(excinfo.value)


class _FakePartialConnector:
    failed: ClassVar[list[dict[str, str]]] = [
        {
            "product_id": "6896",
            "url": "https://example.test/6896",
            "error": "timeout",
        }
    ]

    def run(self, store=True):
        return ([{"product_id": "6565"}], [])


def test_incomplete_source_snapshot_is_retryable_and_blocks_downstream(monkeypatch):
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from src.common import ops_log

    monkeypatch.setattr(ops_log, "log_rejected_rows", lambda *args, **kwargs: None)
    dag = build_dag(lambda: _FakePartialConnector(), expected_records=15, retries=1)
    task = dag.task_dict["extract_and_validate"]

    with pytest.raises(IncompleteExtractionError) as excinfo:
        task.python_callable(_FakeTI())

    assert "expected 15 valid records, got 1" in str(excinfo.value)
    assert "failed_product_ids=['6896']" in str(excinfo.value)
    assert task.retries == 1


def test_missing_manual_source_file_fails_without_retry():
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from airflow.exceptions import AirflowFailException

    dag = build_dag(lambda: _FakeStoreConnector(
        ManualFileUnavailableError("OFFICIAL_FILE_PATH is missing")))
    task = dag.task_dict["extract_and_validate"]

    with pytest.raises(AirflowFailException) as excinfo:
        task.python_callable(_FakeTI())

    assert "OFFICIAL_FILE_PATH is missing" in str(excinfo.value)


def test_metro_production_dag_uses_one_retry_and_extract_timeout():
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")
    from dags.metro_daily import dag as metro_dag
    from src.connectors.static_site import BASKET

    assert metro_dag.default_args["retries"] == 1
    assert len(BASKET) == 15
    assert metro_dag.task_dict["extract_and_validate"].execution_timeout == timedelta(minutes=15)


def test_retry_policy_unchanged_except_official_file():
    """Assert the retry policy on the actual production source DAGs."""
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")

    from dags.fx_gold_daily import dag as fx_gold_dag
    from dags.metro_daily import dag as metro_dag
    from dags.official_file_monthly import dag as official_file_dag
    from dags.world_bank_weekly import dag as world_bank_dag

    cases = [
        (fx_gold_dag, 3),
        (world_bank_dag, 3),
        (metro_dag, 1),
        (official_file_dag, 2),
    ]
    for dag, expected_retries in cases:
        assert dag.default_args["retries"] == expected_retries, dag.dag_id
        assert dag.default_args["retry_delay"] == timedelta(minutes=5), dag.dag_id
        assert dag.default_args["on_failure_callback"] is not None, dag.dag_id

def test_dag_concurrency_and_extract_timeout():
    """Every production source DAG is serialized; Metro extraction is bounded."""
    pytest.importorskip("airflow", reason="DAG factory tests need Airflow")

    from dags.fx_gold_daily import dag as fx_gold_dag
    from dags.metro_daily import dag as metro_dag
    from dags.official_file_monthly import dag as official_file_dag
    from dags.world_bank_weekly import dag as world_bank_dag

    source_dags = (fx_gold_dag, world_bank_dag, official_file_dag, metro_dag)
    for dag in source_dags:
        assert dag.max_active_runs == 1, dag.dag_id

    extract = metro_dag.task_dict["extract_and_validate"]
    assert extract.execution_timeout == timedelta(minutes=15)
    for task_id, task in metro_dag.task_dict.items():
        if task_id != "extract_and_validate":
            assert task.execution_timeout is None, task_id

def test_production_source_dags_import_cleanly_and_are_independent():
    """All production source DAGs must parse cleanly and stay isolated.

    A task failure belongs to its own DAG; it must not become a dependency of
    another source's pipeline. This also catches DAG import errors in the
    actual Airflow image rather than relying on compileall alone.
    """
    pytest.importorskip("airflow", reason="DAG import tests need Airflow")

    from pathlib import Path

    from airflow.models import DagBag

    project_root = Path(__file__).resolve().parents[1]
    dag_bag = DagBag(
        dag_folder=str(project_root / "dags"),
        include_examples=False,
    )

    assert dag_bag.import_errors == {}, (
        "Airflow DAG import errors: "
        + "; ".join(f"{path}: {error}" for path, error in dag_bag.import_errors.items())
    )

    source_dag_ids = {
        "fx_gold_daily",
        "world_bank_weekly",
        "official_file_monthly",
        "metro_daily",
    }
    missing = source_dag_ids.difference(dag_bag.dags)
    assert not missing, f"Missing production source DAGs: {sorted(missing)}"

    for dag_id in sorted(source_dag_ids):
        dag = dag_bag.dags[dag_id]
        assert dag is not None
        assert dag.max_active_runs == 1, dag_id
        assert all(task.dag.dag_id == dag_id for task in dag.tasks), dag_id

