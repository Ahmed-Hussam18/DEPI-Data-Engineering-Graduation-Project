# Airflow DAG file: this comment keeps the words "airflow" and "dag" so Airflow parses the file.
from datetime import timedelta

from src.common.pipeline import make_source_dag
from src.connectors.static_site import BASKET, StaticSiteConnector
from src.transform.static_site_staging import load_static_site_staging

dag = make_source_dag(
    dag_id="metro_daily",
    source="static_site",
    connector_cls=StaticSiteConnector,
    staging_fn=load_static_site_staging,
    staging_table="staging.prices_clean",
    fact_table="dwh.fact_price",
    load_sql="load_prices.sql",
    # Task 7.9: a real run takes about one minute (15 pages, 2s between
    # requests); 15 minutes is a generous hard stop for a stuck crawl.
    extract_timeout=timedelta(minutes=15),
    expected_records=len(BASKET),
    retries=1,
)