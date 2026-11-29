"""Staging builders for the Metro scraper (tasks 3.6 - 3.9).

raw.html_pages  --(parse + validate)-->  staging.products / staging.prices_clean

Same conventions as api_staging.py: the build_* functions are pure (no
database, no network) and unit tested; load_static_site_staging() talks to
Postgres through the same connection helper as raw_store, in ONE transaction,
and is idempotent - the source's rows are deleted and rebuilt from ALL stored
pages, so raw is never touched and re-running changes nothing.

Timestamps (task 3.6): the observation timestamp is the raw collection time
(raw.html_pages.collected_at). It is normalised to an aware Africa/Cairo
datetime (the instant itself is preserved) and price_date is the Cairo-local
DATE, so a page collected at 23:00 Cairo belongs to that Cairo day even if
the database stores it in another zone. Naive timestamps are interpreted as
Cairo on purpose (the site's shelf prices are Cairo-local and the postgres
container runs with TZ=Africa/Cairo) - never silently as UTC.

Deduplication (task 3.7): the business key is (product_id, source,
price_date) for prices and product_id for products; the latest observed_at
wins and equal timestamps are broken deterministically by the smallest url,
so the result never depends on the input order. That matches the uniqueness
the R4 quality gate checks (src/quality/checks.py: product_id, source,
price_date).

Rejections (task 3.8): pages that fail parse/validate during the rebuild are
returned to the loader, which logs them to ops.records_rejected with
stage='transform' ONLY when a run_id is passed. The extract stage already
logs its own rejections with stage='validate' (src/common/pipeline.py), so
nothing is logged twice and no competing mechanism is created.

Out of stock (13): the page's product row is kept, but no price row is
written - there is no purchasable price that day and prices_clean must not
hold NULL prices.
"""
from datetime import datetime, timedelta, timezone

from src.common import ops_log
from src.connectors.static_site import StaticSiteConnector

try:
    from zoneinfo import ZoneInfo

    _CAIRO = ZoneInfo("Africa/Cairo")
except (ImportError, KeyError):  # tzdata missing: pip install tzdata
    _CAIRO = timezone(timedelta(hours=2))

PRICE_COLUMNS = ("product_id", "source", "price", "unit_price", "currency",
                 "price_date", "observed_at", "old_price")
PRODUCT_COLUMNS = ("product_id", "name", "category", "unit")


def cairo_datetime(observed_at):
    """An observation instant as an aware Africa/Cairo datetime (task 3.6)."""
    if isinstance(observed_at, datetime):
        dt = observed_at
    else:
        dt = datetime.fromisoformat(str(observed_at))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_CAIRO)
    return dt.astimezone(_CAIRO)


def cairo_price_date(observed_at):
    """The Africa/Cairo local DATE of an observation (task 3.6)."""
    return cairo_datetime(observed_at).date()


def _newer(candidate, current):
    """True when candidate should replace current (3.7 tie rules)."""
    cand_time = candidate.get("observed_at")
    cur_time = current.get("observed_at")
    if cand_time is not None:
        if cur_time is None:
            return True
        if cand_time != cur_time:
            return cand_time > cur_time
    # equal or missing timestamps: the smallest url wins, deterministic
    return (candidate.get("url") or "") < (current.get("url") or "")


def dedupe_by_key(rows, key_fields):
    """Keep one row per business key; latest observed_at wins (task 3.7).

    Returns a dict {key_tuple: row}; deterministic regardless of input order.
    """
    best = {}
    for row in rows:
        key = tuple(row[f] for f in key_fields)
        current = best.get(key)
        if current is None or _newer(row, current):
            best[key] = row
    return best


def build_static_site_staging(pages):
    """Turn stored raw.html_pages rows into staging rows (task 3.9).

    pages: dicts with url, http_status, html, collected_at (the raw table's
    columns; already filtered to source='static_site' by the SQL). Non-200
    pages are skipped here as well, as a second line of defence.

    Returns (prices, products, rejected, skipped):
      prices    staging.prices_clean rows (PRICE_COLUMNS, no duplicates)
      products  staging.products rows (PRODUCT_COLUMNS, one per product)
      rejected  {"reason", "record"} pairs for ops.records_rejected (3.8)
      skipped   {"reason", "record"} pairs for pages with no usable price
                (non-200 status, out of stock) - kept visible, not stored
    """
    connector = StaticSiteConnector()  # parse/validate only; never fetches
    prices, products, rejected, skipped = [], [], [], []
    for page in pages:
        if page.get("http_status") != 200:
            skipped.append({"reason": f"http_status {page.get('http_status')} != 200",
                            "record": {"url": page.get("url")}})
            continue
        page_dict = {"url": page.get("url"), "http_status": page.get("http_status"),
                     "html": page.get("html"), "collected_at": page.get("collected_at")}
        try:
            parsed = connector.parse(page_dict)[0]
        except ValueError as exc:  # unreadable HTML: logged, rebuild continues
            rejected.append({"reason": f"unreadable page: {exc}",
                             "record": {"url": page_dict["url"]}})
            continue
        valid, rejected_rows = connector.validate([parsed])
        rejected.extend(rejected_rows)
        if not valid:
            continue
        row = valid[0]
        row["observed_at"] = cairo_datetime(row["observed_at"])
        row["price_date"] = row["observed_at"].date()
        if (row.get("availability") or "").strip().lower() == "out of stock":
            skipped.append({"reason": "out of stock: price not staged",
                            "record": row})
        else:
            prices.append(row)
        products.append(row)

    price_rows = [{c: row.get(c) for c in PRICE_COLUMNS}
                  for row in dedupe_by_key(
                      prices, ("product_id", "source", "price_date")).values()]
    product_rows = [{"product_id": row.get("product_id"),
                     "name": row.get("product_name"),
                     "category": row.get("category"),
                     "unit": row.get("unit")}
                    for row in dedupe_by_key(products, ("product_id",)).values()]
    price_rows.sort(key=lambda r: (r["product_id"], r["price_date"]))
    product_rows.sort(key=lambda r: r["product_id"])
    return price_rows, product_rows, rejected, skipped


# ----------------------------------------------------------- database part
def _read_pages(cur):
    """Only this source's successfully fetched pages (tasks 3.9 / stage 15 note)."""
    cur.execute(
        "SELECT url, http_status, html, collected_at FROM raw.html_pages "
        "WHERE source = 'static_site' AND http_status = 200 "
        "ORDER BY collected_at", ())
    return [{"url": url, "http_status": status, "html": html,
             "collected_at": collected}
            for url, status, html, collected in cur.fetchall()]


def load_static_site_staging(run_id=None):
    """Rebuild staging.products / staging.prices_clean from raw (task 3.9).

    Returns the number of price rows written. When run_id is given (from the
    DAG), build-time rejections are logged to ops.records_rejected with
    stage='transform' via src/common/ops_log.py (task 3.8).
    """
    from psycopg2.extras import execute_values

    from src.common.raw_store import _connect

    conn = _connect()
    try:
        with (
            conn,
            conn.cursor() as cur,
        ):  # one transaction: delete + insert together or not at all
            prices, products, rejected, _skipped = build_static_site_staging(
                _read_pages(cur))
            cur.execute(
                "DELETE FROM staging.prices_clean WHERE source = 'static_site'")
            product_ids = [p["product_id"] for p in products]
            if product_ids:
                # only our own product ids: never wipe another source's rows
                cur.execute(
                    "DELETE FROM staging.products WHERE product_id = ANY(%s)",
                    (product_ids,))
            if products:
                execute_values(
                    cur,
                    "INSERT INTO staging.products "
                    "(product_id, name, category, unit) VALUES %s",
                    [(p["product_id"], p["name"], p["category"], p["unit"])
                     for p in products])
            if prices:
                execute_values(
                    cur,
                    "INSERT INTO staging.prices_clean "
                    "(product_id, source, price, unit_price, currency, "
                    "price_date, observed_at, old_price) VALUES %s",
                    [tuple(p[c] for c in PRICE_COLUMNS) for p in prices])
        if run_id is not None and rejected:
            ops_log.log_rejected_rows("static_site", "transform", rejected,
                                      run_id)
        return len(prices)
    finally:
        conn.close()
