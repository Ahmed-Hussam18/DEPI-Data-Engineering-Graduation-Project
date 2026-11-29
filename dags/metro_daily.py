# Airflow DAG file: this comment keeps the words "airflow" and "dag" so Airflow parses the file.
from src.common.pipeline import make_source_dag
from src.connectors.static_site import StaticSiteConnector
from src.transform.static_site_staging import load_static_site_staging

dag = make_source_dag(
    dag_id="metro_daily",
    source="static_site",
    connector_cls=StaticSiteConnector,
    staging_fn=load_static_site_staging,
    staging_table="staging.prices_clean",
    fact_table="dwh.fact_price",
    load_sql="load_prices.sql",
)