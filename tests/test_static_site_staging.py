"""Offline tests for src/transform/static_site_staging.py (tasks 3.6 - 3.9).

No network, no database: the database is replaced by the same small fakes
used in tests/test_r1_pipeline.py; the network is replaced by monkeypatched
requests.get that fails the test if it is ever touched.
"""
import os
from datetime import UTC, date, datetime, timedelta

from src.transform.static_site_staging import (
    PRICE_COLUMNS,
    PRODUCT_COLUMNS,
    build_static_site_staging,
    cairo_datetime,
    cairo_price_date,
    dedupe_by_key,
    load_static_site_staging,
)

CAIRO = cairo_datetime(datetime(2026, 1, 1)).tzinfo

HERE = os.path.dirname(__file__)


def sample_html():
    with open(os.path.join(HERE, "samples", "metro_product_excerpt.html"),
              encoding="utf-8") as f:
        return f.read()


def minimal_html(item_id="6565", name="Test Product - 1Kg", price="32.5",
                 before="37.5 LE", availability="in stock",
                 with_item_id=True):
    id_meta = (f'<meta content="{item_id}" '
               f'property="product:retailer_item_id"/>\n    '
               if with_item_id else "")
    return f"""<html><head>
    {id_meta}<meta content="{name}" property="og:title"/>
    <meta content="{price}" property="product:price:amount"/>
    <meta content="EGP" property="product:price:currency"/>
    <meta content="{availability}" property="product:availability"/>
    </head><body><div class="price">
    <p class="after"> {price}  LE</p>
    <p class="before">{before}</p>
    </div></body></html>"""


def page(html=None, url="https://www.metro-markets.com/product/X/6565",
         status=200, collected=None):
    return {"url": url, "http_status": status, "html": html or minimal_html(),
            "collected_at": collected or datetime(2026, 11, 29, 6, 0)}


# ------------------------------------------------------- 3.6 Cairo timezone


def test_cairo_date_from_utc_crosses_midnight():
    # 2026-11-29 22:30 UTC == 2026-11-30 00:30 Cairo -> next Cairo day
    assert cairo_price_date(datetime(2026, 11, 29, 22, 30, tzinfo=UTC)) == \
        date(2026, 11, 30)


def test_cairo_date_stays_on_cairo_day():
    assert cairo_price_date("2026-11-29T23:59:59+02:00") == date(2026, 11, 29)
    assert cairo_price_date("2026-11-30T00:00:00+02:00") == date(2026, 11, 30)


def test_naive_timestamp_is_interpreted_as_cairo_not_utc():
    naive = datetime(2026, 11, 29, 23, 30)
    assert cairo_datetime(naive).utcoffset() == timedelta(hours=2)
    assert cairo_price_date(naive) == date(2026, 11, 29)


def test_instant_is_preserved_across_conversion():
    utc_dt = datetime(2026, 11, 29, 22, 30, tzinfo=UTC)
    cairo = cairo_datetime(utc_dt)
    assert cairo.utcoffset() == timedelta(hours=2)
    assert cairo.astimezone(UTC) == utc_dt  # same instant, only re-labelled


# ------------------------------------------------------------ 3.7 dedupe

def base_row(**over):
    row = {"product_id": "6565", "source": "static_site",
           "price_date": date(2026, 11, 29), "observed_at":
               datetime(2026, 11, 29, 6, 0, tzinfo=UTC),
           "price": 10.0, "url": "https://x/product/a/6565"}
    row.update(over)
    return row


def test_dedupe_keeps_latest_observation():
    old, new = base_row(price=10.0, observed_at=datetime(2026, 11, 29, 6, 0, tzinfo=UTC)), \
        base_row(price=12.0, observed_at=datetime(2026, 11, 29, 9, 0, tzinfo=UTC))
    for order in ([old, new], [new, old]):   # input order must not matter
        best = dedupe_by_key(order, ("product_id", "source", "price_date"))
        assert list(best.values()) == [new]


def test_dedupe_tie_broken_by_smallest_url():
    a = base_row(url="https://x/product/a/6565")
    b = base_row(url="https://x/product/b/6565")
    for order in ([a, b], [b, a]):
        best = dedupe_by_key(order, ("product_id", "source", "price_date"))
        assert list(best.values()) == [a]


def test_dedupe_same_product_different_dates_both_kept():
    rows = [base_row(price_date=date(2026, 11, 28)),
            base_row(price_date=date(2026, 11, 29))]
    best = dedupe_by_key(rows, ("product_id", "source", "price_date"))
    assert len(best) == 2


def test_dedupe_same_product_different_sources_both_kept():
    rows = [base_row(source="static_site"), base_row(source="other")]
    best = dedupe_by_key(rows, ("product_id", "source", "price_date"))
    assert len(best) == 2


def test_dedupe_never_merges_different_products():
    rows = [base_row(product_id="6565"), base_row(product_id="4408")]
    best = dedupe_by_key(rows, ("product_id", "source", "price_date"))
    assert len(best) == 2


# -------------------------------------------------- 3.9 build (pure part)

def test_build_valid_sample_page():
    prices, products, rejected, skipped = build_static_site_staging(
        [page(sample_html())])
    assert not rejected and not skipped
    assert len(prices) == 1 and len(products) == 1
    price = prices[0]
    assert set(price) == set(PRICE_COLUMNS)
    assert price["product_id"] == "6565"
    assert price["source"] == "static_site"
    assert price["price"] == 32.5 and price["old_price"] == 37.5
    assert price["unit_price"] == 32.5 and price["currency"] == "EGP"
    assert price["observed_at"] == datetime(2026, 11, 29, 6, 0, tzinfo=CAIRO)
    assert price["observed_at"].utcoffset() == timedelta(hours=2)
    assert price["price_date"] == date(2026, 11, 29)
    product = products[0]
    assert set(product) == set(PRODUCT_COLUMNS)
    assert product == {"product_id": "6565",
                       "name": "Al Doha Fine Flour - 1Kg",
                       "category": "All Purpose", "unit": "kg"}


def test_build_filters_non_200_pages():
    prices, _products, rejected, skipped = build_static_site_staging(
        [page(minimal_html(), status=500),
         page(minimal_html(item_id="4408"),
              url="https://www.metro-markets.com/product/Y/4408")])
    assert not rejected
    assert len(skipped) == 1 and "http_status 500" in skipped[0]["reason"]
    assert [p["product_id"] for p in prices] == ["4408"]


def test_build_out_of_stock_keeps_product_skips_price():
    prices, products, rejected, skipped = build_static_site_staging(
        [page(minimal_html(availability="out of stock"))])
    assert not rejected
    assert prices == [] and len(products) == 1
    assert skipped[0]["reason"] == "out of stock: price not staged"


def test_build_rejects_malformed_page_without_crashing():
    prices, _products, rejected, _skipped = build_static_site_staging(
        [page("<html>no metadata</html>"), page(minimal_html())])
    assert len(rejected) == 1
    # blank required values (product_id / product_name / currency) are rejected
    assert "missing value(s)" in rejected[0]["reason"]
    assert rejected[0]["record"]["url"] == \
        "https://www.metro-markets.com/product/X/6565"
    assert len(prices) == 1  # the good page survived


def test_staging_never_touches_the_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("staging must not issue HTTP requests")

    monkeypatch.setattr("requests.get", forbidden)
    monkeypatch.setattr("requests.Session.get", forbidden)
    build_static_site_staging([page(sample_html()), page(minimal_html())])


def test_build_dedupes_multiple_observations_same_day():
    morning = page(minimal_html(price="30"),
                   collected=datetime(2026, 11, 29, 6, 0))
    evening = page(minimal_html(price="33"),
                   url="https://www.metro-markets.com/product/X/6565",
                   collected=datetime(2026, 11, 29, 20, 0))
    prices, products, _rejected, _skipped = build_static_site_staging(
        [morning, evening])
    assert len(prices) == 1 and prices[0]["price"] == 33.0  # latest wins
    assert len(products) == 1


# --------------------------------------------- 3.8 / 3.9 loader (fake DB)

class FakeCursor:
    def __init__(self, log, fetch_rows=None):
        self.log, self.fetch_rows = log, fetch_rows or []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append((" ".join(sql.split()), params))

    def fetchall(self):
        return self.fetch_rows

    # psycopg2.extras.execute_values uses this
    def mogrify(self, template, args=None):
        return b"(" + b",".join(b"x" for _ in (args or [])) + b")"

    connection = None


class FakeConn:
    def __init__(self, fetch_rows=None):
        self.log, self.closed, self.fetch_rows = [], False, fetch_rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return FakeCursor(self.log, self.fetch_rows)

    def close(self):
        self.closed = True


def make_loader_env(monkeypatch, fetch_rows):
    from src.common import raw_store

    conn = FakeConn(fetch_rows)
    monkeypatch.setattr(raw_store, "_connect", lambda: conn)
    monkeypatch.setattr("psycopg2.extras.execute_values",
                        lambda cur, sql, rows: conn.log.append(
                            ("INSERT_MANY " + " ".join(sql.split()), list(rows))))
    return conn


def test_loader_reads_only_this_source_and_status_200(monkeypatch):
    conn = make_loader_env(monkeypatch, [])
    assert load_static_site_staging() == 0
    sql, params = conn.log[0]
    assert "FROM raw.html_pages" in sql
    assert "source = 'static_site'" in sql and "http_status = 200" in sql
    assert params == ()


def test_loader_writes_both_staging_tables(monkeypatch):
    rows = [("https://www.metro-markets.com/product/X/6565", 200,
             minimal_html(), datetime(2026, 11, 29, 6, 0))]
    conn = make_loader_env(monkeypatch, rows)
    written = load_static_site_staging()
    assert written == 1
    sqls = [s for s, _ in conn.log]
    deletes = [s for s in sqls if s.startswith("DELETE")]
    assert deletes == [
        "DELETE FROM staging.prices_clean WHERE source = 'static_site'",
        "DELETE FROM staging.products WHERE product_id = ANY(%s)",
    ]
    inserts = [(s, rows_) for s, rows_ in conn.log if s.startswith("INSERT_MANY")]
    product_sql, product_rows = inserts[0]
    price_sql, price_rows = inserts[1]
    assert "INSERT INTO staging.products (product_id, name, category, unit)" in product_sql
    assert product_rows == [("6565", "Test Product - 1Kg", None, "kg")]
    assert "INSERT INTO staging.prices_clean" in price_sql
    assert "(product_id, source, price, unit_price, currency, price_date, observed_at, old_price)" in price_sql
    assert len(price_rows) == 1
    values = price_rows[0]
    assert values[0] == "6565" and values[1] == "static_site"
    assert values[2] == 32.5 and values[3] == 32.5 and values[4] == "EGP"
    assert values[5] == date(2026, 11, 29)
    assert values[6].utcoffset() == timedelta(hours=2)
    assert values[7] == 37.5
    assert conn.closed  # connection always closed


def test_loader_is_idempotent_when_repeated(monkeypatch):
    rows = [("https://www.metro-markets.com/product/X/6565", 200,
             minimal_html(), datetime(2026, 11, 29, 6, 0))]
    first = make_loader_env(monkeypatch, rows)
    assert load_static_site_staging() == 1
    second = make_loader_env(monkeypatch, rows)
    assert load_static_site_staging() == 1
    # same raw -> same rows; the DELETE always precedes the INSERT, so no
    # duplicates can ever accumulate in staging
    assert [s for s, _ in second.log if "DELETE" in s] == \
        [s for s, _ in first.log if "DELETE" in s]
    assert [r for s, r in second.log if s.startswith("INSERT_MANY")] == \
        [r for s, r in first.log if s.startswith("INSERT_MANY")]


def test_loader_empty_raw_clears_prices_and_writes_nothing(monkeypatch):
    conn = make_loader_env(monkeypatch, [])
    assert load_static_site_staging() == 0
    sqls = [s for s, _ in conn.log]
    assert "DELETE FROM staging.prices_clean WHERE source = 'static_site'" in sqls
    assert not any(s.startswith("INSERT_MANY") for s in sqls)
    assert not any("staging.products" in s and "DELETE" in s for s in sqls)


def test_loader_derives_product_id_from_url(monkeypatch):
    """Raw-like input: URL carries /6565, the HTML has no retailer_item_id
    meta and the page dict has no product_id (tasks 3.9 + 24.3 Phase 1)."""
    html = minimal_html(with_item_id=False)
    rows = [("https://www.metro-markets.com/product/Al-Doha-Flour/6565", 200,
             html, datetime(2026, 11, 29, 6, 0))]
    conn = make_loader_env(monkeypatch, rows)
    written = load_static_site_staging()
    assert written == 1
    inserts = [(s, r) for s, r in conn.log if s.startswith("INSERT_MANY")]
    _product_sql, product_rows = inserts[0]
    _price_sql, price_rows = inserts[1]
    assert product_rows == [("6565", "Test Product - 1Kg", None, "kg")]
    assert price_rows[0][0] == "6565"  # staging rows keyed by the URL id
    assert "staging.products" in _product_sql


def test_loader_logs_rejections_only_with_run_id(monkeypatch):
    rows = [("https://www.metro-markets.com/product/X/6565", 200,
             "<html>no metadata</html>", datetime(2026, 11, 29, 6, 0))]
    logged = []
    monkeypatch.setattr("src.common.ops_log.log_rejected_rows",
                        lambda source, stage, rejected, run_id=None:
                        logged.append((source, stage, len(rejected), run_id)))
    make_loader_env(monkeypatch, rows)
    load_static_site_staging(run_id=42)
    assert logged == [("static_site", "transform", 1, 42)]

    logged.clear()
    conn2 = make_loader_env(monkeypatch, rows)
    load_static_site_staging()  # no run_id: pipeline already logged these
    assert logged == [] and conn2.closed
