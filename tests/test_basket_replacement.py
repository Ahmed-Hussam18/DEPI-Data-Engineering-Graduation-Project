"""Basket replacement tests: product 1671 -> product 2895 (2026-12-04).

Product 1671 (Domty Feta Cheese 500g) was long-term out of stock, so
serving.v_basket_index had no complete 15/15 basket day and returned no rows.
By team agreement (recorded in docs/sources.md, decision date 2026-12-04) the
basket slot "white_cheese" is now product 2895 (Feta Cheese - 1Kg).

Everything here runs offline: no database, no network, no Docker.
"""
import os
import re
from datetime import datetime
from decimal import Decimal

from src.common import cleaning
from src.connectors.static_site import BASE_URL, BASKET, StaticSiteConnector
from src.transform.static_site_staging import build_static_site_staging

SEED_SQL = os.path.join(
    os.path.dirname(__file__), "..", "sql", "46_basket_weights_seed.sql")
FIXED_TIME = "2026-12-04T03:50:00+02:00"


def feta_page():
    """One fetched-page dict for 2895, modeled on the real page verified on
    2026-12-04 (og:title, breadcrumb category, meta price 119.99 EGP matching
    the visible price, struck-through old price, in stock)."""
    html = """<html><head>
    <meta content="2895" property="product:retailer_item_id"/>
    <meta content="Feta Cheese - 1Kg" property="og:title"/>
    <meta content="119.99" property="product:price:amount"/>
    <meta content="EGP" property="product:price:currency"/>
    <meta content="in stock" property="product:availability"/>
    </head><body>
    <nav aria-label="breadcrumb">
      <a href="/category/deli">Deli</a>
      <a href="/category/cheese">Cheese</a>
      <a href="/category/egyptian-soft-cheese">Egyptian Soft Cheese</a>
    </nav>
    <div class="price">
      <p class="after">119.99  LE</p>
      <p class="before">134.99 LE</p>
    </div></body></html>"""
    return {"product_id": "2895",
            "url": f"{BASE_URL}/product/Feta-Cheese---1Kg/2895",
            "http_status": 200, "html": html, "fetched_at": FIXED_TIME}


# --------------------------------------------------- active basket config

def test_basket_has_exactly_15_unique_products():
    assert len(BASKET) == 15
    ids = [entry["product_id"] for entry in BASKET]
    assert len(set(ids)) == 15
    urls = [entry["url"] for entry in BASKET]
    assert len(set(urls)) == 15


def test_replacement_2895_present_and_1671_absent():
    ids = [entry["product_id"] for entry in BASKET]
    assert "2895" in ids
    assert "1671" not in ids


def test_replacement_entry_uses_base_url_and_canonical_path():
    entry = next(e for e in BASKET if e["product_id"] == "2895")
    assert entry["item"] == "white_cheese"          # same basket slot/role
    assert entry["url"].startswith(BASE_URL)
    assert entry["url"].endswith("/product/Feta-Cheese---1Kg/2895")


def test_seed_sql_has_15_unique_ids_with_2895_not_1671():
    with open(SEED_SQL, encoding="utf-8") as f:
        text = f.read()
    values = re.search(r"INSERT INTO dwh\.basket_weights.*?VALUES\s*(.*?)\s*ON CONFLICT",
                       text, re.DOTALL).group(1)
    ids = re.findall(r"\('(\d+)',\s*1\)", values)
    assert len(ids) == 15 and len(set(ids)) == 15
    assert "2895" in ids
    assert "1671" not in ids


# --------------------------------------------------- parser / cleaning

def test_parse_quantity_reads_the_1kg_package():
    assert cleaning.parse_quantity("Feta Cheese - 1Kg") == \
        ("kg", Decimal(1), Decimal(1))


def test_unit_price_is_per_kg():
    assert float(cleaning.unit_price(119.99, Decimal(1))) == 119.99


def test_replacement_page_parses_and_validates():
    connector = StaticSiteConnector(session=None)
    row = connector.parse([feta_page()])[0]
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []
    assert row["product_id"] == "2895"
    assert row["product_name"] == "Feta Cheese - 1Kg"
    assert row["category"] == "Egyptian Soft Cheese"
    assert row["price"] == 119.99 and row["visible_price"] == 119.99
    assert row["old_price"] == 134.99          # discount kept, like the others
    assert row["currency"] == "EGP"
    assert row["availability"] == "in stock"
    assert row["unit"] == "kg" and row["quantity"] == 1.0
    assert float(row["unit_price"]) == 119.99  # 119.99 EGP per kg
    assert row["url"].endswith("/2895")
    assert row["observed_at"] == FIXED_TIME


def test_replacement_page_without_a_price_is_rejected():
    """A missing price on the replacement page must fail the basket's
    all-or-nothing validation, exactly like any other basket product."""
    connector = StaticSiteConnector(session=None)
    page = feta_page()
    page["html"] = page["html"].replace(
        '<meta content="119.99" property="product:price:amount"/>', "")
    page["html"] = page["html"].replace(
        '<p class="after">119.99  LE</p>', '<p class="after"></p>')
    row = connector.parse([page])[0]
    valid, rejected = connector.validate([row])
    assert valid == [] and len(rejected) == 1
    assert "price" in rejected[0]["reason"]


def test_out_of_stock_replacement_with_visible_price_is_skipped_in_staging():
    page = feta_page()
    page["html"] = page["html"].replace('content="in stock"', 'content="out of stock"')
    page["collected_at"] = FIXED_TIME

    prices, products, rejected, skipped = build_static_site_staging([page])

    assert prices == []
    assert [product["product_id"] for product in products] == ["2895"]
    assert rejected == []
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "out of stock: price not staged"


def test_replacement_timestamp_is_cairo_local_date():
    """price_date comes from the raw collected_at instant (task 3.6)."""
    from src.transform.static_site_staging import cairo_price_date
    assert cairo_price_date(FIXED_TIME) == datetime(2026, 12, 4).date()
