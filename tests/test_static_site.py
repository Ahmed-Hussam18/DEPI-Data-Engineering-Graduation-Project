import os
from datetime import datetime

import pytest
import requests

from src.connectors.static_site import (
    BASE_URL,
    BASKET,
    DELAY_SECONDS,
    TIMEOUT_SECONDS,
    StaticSiteConnector,
)

HEADERS = StaticSiteConnector.HEADERS
SAMPLE = os.path.join(os.path.dirname(__file__), "samples",
                      "metro_product_excerpt.html")
FIXED_TIME = "2026-11-29T06:00:00+02:00"
ROW_KEYS = {"source", "product_id", "product_name", "category", "unit",
            "quantity", "unit_price", "price", "old_price", "old_price_raw",
            "visible_price", "visible_price_raw", "currency", "availability",
            "url", "http_status", "observed_at"}


class FakeResponse:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.HTTPError(f"{self.status_code}")
            error.response = self
            raise error


class FakeSession:
    """url -> FakeResponse kwargs dict, exception instance or FakeResponse."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []  # (url, headers, timeout) per request

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers, timeout))
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        if isinstance(page, FakeResponse):
            return page
        return FakeResponse(**page)


def ok_session():
    def page_html(entry):
        pid = entry["product_id"]
        return (f"<html><head>"
                f'<meta content="{pid}" property="product:retailer_item_id"/>'
                f'<meta content="Item {pid}" property="og:title"/>'
                f'<meta content="10.5" property="product:price:amount"/>'
                f'<meta content="EGP" property="product:price:currency"/>'
                f'<meta content="in stock" property="product:availability"/>'
                f"</head></html>")

    pages = {e["url"]: {"status_code": 200, "text": page_html(e)}
             for e in BASKET}
    return FakeSession(pages)


def make_connector(session):
    sleeps = []
    connector = StaticSiteConnector(session=session, sleep=sleeps.append)
    return connector, sleeps


def sample_page(**overrides):
    """One fetched-page dict built from the saved product excerpt (6565)."""
    with open(SAMPLE, encoding="utf-8") as f:
        page = {"product_id": "6565",
                "url": f"{BASE_URL}/product/Al-Doha-Fine-Flour---1Kg/6565",
                "http_status": 200, "html": f.read(),
                "fetched_at": FIXED_TIME}
    page.update(overrides)
    return page


def html_with(meta_price="32.5", visible=" 32.5  LE", before="37.5 LE",
              item_id="6565", name="Test Product - 1Kg"):
    """Small synthetic product page for edge cases."""
    return f"""<html><head>
    <meta content="{item_id}" property="product:retailer_item_id"/>
    <meta content="{name}" property="og:title"/>
    <meta content="{meta_price}" property="product:price:amount"/>
    <meta content="EGP" property="product:price:currency"/>
    <meta content="in stock" property="product:availability"/>
    </head><body><div class="price">
    <p class="after">{visible}</p>
    <p class="before">{before}</p>
    </div></body></html>"""


def parse_html(**kwargs):
    connector = StaticSiteConnector(session=FakeSession({}))
    return connector.parse(sample_page(html=html_with(**kwargs)))[0]


# ------------------------------------------------------------- fetch (2.6/2.7)

def test_basket_integrity():
    assert len(BASKET) == 15
    ids = [e["product_id"] for e in BASKET]
    assert len(set(ids)) == 15
    forbidden = ("search", "login", "cart", "checkout", "page=")
    for e in BASKET:
        url = e["url"]
        assert url.startswith(BASE_URL + "/product/")
        assert url.endswith("/" + e["product_id"])
        assert "?" not in url
        low = url.lower()
        assert not any(word in low for word in forbidden)


def test_fetch_visits_basket_in_order():
    session = ok_session()
    connector, _sleeps = make_connector(session)
    pages = connector.fetch()
    assert [c[0] for c in session.calls] == [e["url"] for e in BASKET]
    for _url, headers, timeout in session.calls:
        assert headers == HEADERS
        assert timeout == TIMEOUT_SECONDS
    assert len(pages) == 15
    for page in pages:
        assert set(page) == {"product_id", "url", "http_status", "html",
                             "fetched_at"}
        assert page["fetched_at"]


def test_fetch_sleeps_between_requests():
    connector, sleeps = make_connector(ok_session())
    connector.fetch()
    assert len(sleeps) == 14  # 15 requests -> pauses only between them
    assert sleeps == [DELAY_SECONDS] * 14


@pytest.mark.parametrize("status", [403, 429])
def test_blocked_status_stops_the_run(status):
    third = BASKET[2]["url"]
    pages = {e["url"]: {"status_code": 200, "text": "ok"} for e in BASKET}
    pages[third] = {"status_code": status, "text": "blocked"}
    session = FakeSession(pages)
    connector, _sleeps = make_connector(session)
    with pytest.raises(RuntimeError) as excinfo:
        connector.fetch()
    assert str(status) in str(excinfo.value) and third in str(excinfo.value)
    assert [c[0] for c in session.calls][-1] == third  # 4th url never requested


# --------------------------------------------------- CAPTCHA / challenge (7.9)

def captcha_html(variant="cf"):
    """A challenge page answered with HTTP 200, per variant (distinct
    vendor signatures; no generic keyword that could false-positive)."""
    if variant == "cf":
        return ("<html><head><title>Just a moment...</title></head><body>"
                "<script src='/cdn-cgi/challenge-platform/h/b/orchestrate'></script>"
                "</body></html>")
    if variant == "turnstile":
        return "<div class='cf-turnstile' data-sitekey='0x4AAA'></div>"
    if variant == "recaptcha":
        return ("<script src='https://www.google.com/recaptcha/api.js'></script>"
                "<div class='g-recaptcha'></div>")
    if variant == "hcaptcha":
        return "<script src='https://js.hcaptcha.com/1/api.js'></script>"
    if variant == "attention":
        return ("<html><head><title>Attention Required! | Cloudflare</title>"
                "</head><body>Sorry, you have been blocked.</body></html>")
    raise ValueError(variant)


@pytest.mark.parametrize("variant", ["cf", "turnstile", "recaptcha",
                                     "hcaptcha", "attention"])
def test_captcha_page_with_http_200_stops_the_run(variant):
    pages = {e["url"]: {"status_code": 200, "text": "ok"} for e in BASKET}
    pages[BASKET[0]["url"]] = {"status_code": 200, "text": captcha_html(variant)}
    session = FakeSession(pages)
    connector, _sleeps = make_connector(session)
    with pytest.raises(RuntimeError) as excinfo:
        connector.fetch()
    assert "CAPTCHA" in str(excinfo.value) or "challenge" in str(excinfo.value)


def test_challenge_cf_mitigated_header_stops_the_run():
    first = BASKET[0]["url"]
    pages = {e["url"]: {"status_code": 200, "text": "ok"} for e in BASKET}
    pages[first] = {"status_code": 200, "text": "ok",
                    "headers": {"cf-mitigated": "challenge"}}
    session = FakeSession(pages)
    connector, _sleeps = make_connector(session)
    with pytest.raises(RuntimeError, match="CAPTCHA"):
        connector.fetch()


def test_no_page_requested_after_challenge_detected():
    first = BASKET[0]["url"]
    pages = {e["url"]: {"status_code": 200, "text": "ok"} for e in BASKET}
    pages[first] = {"status_code": 200, "text": captcha_html("cf")}
    session = FakeSession(pages)
    connector, _sleeps = make_connector(session)
    with pytest.raises(RuntimeError):
        connector.fetch()
    assert [c[0] for c in session.calls] == [first]  # second page never requested


def test_no_challenge_in_normal_product_page():
    connector, _sleeps = make_connector(ok_session())
    assert len(connector.fetch()) == 15  # every page fetched, nothing flagged


def test_real_page_mentions_of_cloudflare_do_not_trigger():
    """The real product pages all contain the plain word 'cloudflare'
    (the site sits behind Cloudflare) - that alone must never stop a run."""
    real_like = ("<html><head><title>Al Doha Fine Flour - 1Kg</title></head>"
                 "<body><script src='/cdn-cgi/scripts/5c5dd728/cloudflare-static/"
                 "email-decode.min.js'></script></body></html>")
    pages = {e["url"]: {"status_code": 200, "text": real_like} for e in BASKET}
    connector, _sleeps = make_connector(FakeSession(pages))
    assert len(connector.fetch()) == 15


def test_challenge_detection_never_uses_the_network():
    """The detector runs on the already-fetched response only; the connector
    is built with an empty FakeSession so any HTTP GET would fail the test."""
    connector = StaticSiteConnector(session=FakeSession({}))
    # local string checks on synthetic responses - no request made at all
    assert not connector._looks_like_challenge(FakeResponse(200, "plain page"))
    assert connector._looks_like_challenge(FakeResponse(200, captcha_html("cf")))
    assert connector._looks_like_challenge(
        FakeResponse(200, "ok", headers={"cf-mitigated": "challenge"}))


def test_network_error_is_recorded_not_fatal():
    broken = BASKET[4]["url"]
    pages = {e["url"]: {"status_code": 200, "text": "ok"} for e in BASKET}
    pages[broken] = requests.ConnectionError("boom")
    connector, _sleeps = make_connector(FakeSession(pages))
    result = connector.fetch()
    assert len(result) == 14
    assert [f["product_id"] for f in connector.failed] == [BASKET[4]["product_id"]]
    assert connector.failed[0]["url"] == broken
    assert connector.failed[0]["error"]


def test_all_requests_failing_raises():
    pages = {e["url"]: requests.ConnectionError("down") for e in BASKET}
    connector, _sleeps = make_connector(FakeSession(pages))
    with pytest.raises(RuntimeError):
        connector.fetch()


def test_404_page_is_kept_as_collected():
    missing = BASKET[9]["url"]
    pages = {e["url"]: {"status_code": 200, "text": "ok"} for e in BASKET}
    pages[missing] = {"status_code": 404, "text": "not found"}
    connector, _sleeps = make_connector(FakeSession(pages))
    result = connector.fetch()
    by_id = {p["product_id"]: p for p in result}
    assert by_id[BASKET[9]["product_id"]]["http_status"] == 404


# --------------------------------------------------- parser (3.1)

def test_parse_valid_product_page():
    connector = StaticSiteConnector(session=FakeSession({}))
    rows = connector.parse([sample_page()])
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == ROW_KEYS
    assert row["product_id"] == "6565"
    assert row["product_name"] == "Al Doha Fine Flour - 1Kg"
    assert row["category"] == "All Purpose"
    assert row["price"] == 32.5
    assert row["old_price"] == 37.5
    assert row["unit"] == "kg" and row["quantity"] == 1.0
    assert row["unit_price"] == 32.5  # 32.5 EGP per kg
    assert row["currency"] == "EGP"
    assert row["availability"] == "in stock"
    assert row["source"] == "static_site"
    assert row["url"].endswith("/6565")
    assert row["http_status"] == 200
    assert row["observed_at"] == FIXED_TIME


def test_parse_old_price_absent_is_none():
    row = parse_html(before="")
    assert row["old_price"] is None
    row = parse_html(before="   ")
    assert row["old_price"] is None


def test_parse_multiple_pages():
    connector = StaticSiteConnector(session=FakeSession({}))
    rows = connector.parse([
        sample_page(),
        sample_page(product_id="4408",
                    url=f"{BASE_URL}/product/X/4408",
                    html=html_with(item_id="4408")),
    ])
    assert [r["product_id"] for r in rows] == ["6565", "4408"]


def test_parse_arabic_digit_price_survives_validation():
    """Task 3.3: Arabic-Indic digits are normalised BEFORE validate (3.2)."""
    row = parse_html(meta_price="٤١.٩٩", visible=" 41.99  LE",
                     before="٤٥ LE")
    assert row["price"] == 41.99 and row["old_price"] == 45.0
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_parse_gram_size_gets_per_kg_unit_price():
    """'400g' style name: unit g, quantity 400, unit_price per kg (base unit)."""
    row = parse_html(meta_price="25.99", name="Spaghetti 400g")
    assert row["unit"] == "g" and row["quantity"] == 400.0
    assert row["unit_price"] == pytest.approx(64.975)  # 25.99 / 0.4 kg


def test_parse_unknown_size_leaves_unit_null():
    """'25 Bags' / '1.6mm' are not supported sizes: no guess, no unit_price."""
    for name in ("Twinings Earl Grey Tea - 25 Bags", "Pasta 1.6mm",
                 "Just A Product"):
        row = parse_html(name=name)
        assert row["unit"] is None and row["quantity"] is None
        assert row["unit_price"] is None


# ------------------------------------------------- validation (3.2)

def test_validate_accepts_the_sample_row():
    connector = StaticSiteConnector(session=FakeSession({}))
    row = connector.parse([sample_page()])[0]
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_validate_rejects_missing_required_fields():
    connector = StaticSiteConnector(session=FakeSession({}))
    empty = {"source": "static_site"}
    valid, rejected = connector.validate([empty])
    assert valid == []
    reason = rejected[0]["reason"]
    for field in ("product_id", "product_name", "price", "currency",
                  "observed_at"):
        assert field in reason
    assert set(rejected[0]) == {"reason", "record"}
    assert rejected[0]["record"] == empty


@pytest.mark.parametrize("meta_price", ["abc", "", "32,5x"])
def test_validate_rejects_malformed_price(meta_price):
    row = parse_html(meta_price=meta_price)
    assert row["price"] is None  # never silently zero
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "price missing or not a number" in rejected[0]["reason"]


@pytest.mark.parametrize("price", [0, -1, 0.0])
def test_validate_rejects_non_positive_price(price):
    connector = StaticSiteConnector(session=FakeSession({}))
    row = {"source": "static_site", "product_id": "6565",
           "product_name": "x", "price": price, "currency": "EGP",
           "observed_at": FIXED_TIME}
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "price must be > 0" in rejected[0]["reason"]


def test_validate_rejects_bad_old_price():
    connector = StaticSiteConnector(session=FakeSession({}))
    base = parse_html()
    bad = [dict(base, old_price="x"), dict(base, old_price=0),
           dict(base, old_price=-1)]
    valid, rejected = connector.validate(bad)
    assert valid == []
    assert all("old_price" in r["reason"] for r in rejected)


def test_validate_rejects_meta_visible_price_mismatch():
    row = parse_html(meta_price="32.5", visible=" 40  LE")
    assert row["price"] == 32.5 and row["visible_price"] == 40.0
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    reason = rejected[0]["reason"]
    assert "32.5" in reason and "40.0" in reason


def test_validate_rejects_product_id_url_mismatch():
    row = parse_html(item_id="9999")  # meta id disagrees with the url id 6565
    assert row["product_id"] == "9999"
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "does not match" in rejected[0]["reason"]


def test_validate_keeps_out_of_stock_row():
    row = parse_html()  # availability is informational, not structural
    row = dict(row, availability="out of stock")
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


REQUIRED_FIELDS = ("source", "product_id", "product_name", "currency",
                   "observed_at")


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
@pytest.mark.parametrize("bad", [None, "", "   "])
def test_validate_rejects_blank_required_values(field, bad):
    """Stage 22.6.1 fix: absent, None and blank required values are rejected.

    parse() always produces every key (None when a meta tag is missing), so a
    presence-only check would let such rows through.
    """
    row = dict(parse_html(), **{field: bad})
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert field in rejected[0]["reason"]
    assert set(rejected[0]) == {"reason", "record"}


def test_validate_price_reasons_unchanged():
    """The dedicated price rejection reasons must not change with the fix."""
    connector = StaticSiteConnector(session=FakeSession({}))
    _valid, rejected = connector.validate([dict(parse_html(), price=None)])
    assert "price missing or not a number: None" in rejected[0]["reason"]
    _valid, rejected = connector.validate([dict(parse_html(), price=0)])
    assert "price must be > 0, got 0" in rejected[0]["reason"]


# ------------------------------------- malformed old-price handling (24.2)

@pytest.mark.parametrize("bad", ["abc", "45.9x"])
def test_malformed_old_price_text_is_rejected(bad):
    """Real path: HTML -> parse() -> validate(). The raw text is kept in
    old_price_raw so the reason shows the offending source value instead of
    silently treating it as 'no discount'."""
    row = parse_html(before=bad)
    assert row["old_price"] is None and row["old_price_raw"] == bad
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "old_price missing or not a number" in rejected[0]["reason"]
    assert bad in rejected[0]["reason"]
    assert set(rejected[0]) == {"reason", "record"}


@pytest.mark.parametrize("empty", ["", "   "])
def test_empty_old_price_means_no_discount(empty):
    row = parse_html(before=empty)
    assert row["old_price"] is None and row["old_price_raw"] is None
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_missing_old_price_element_means_no_discount():
    html = """<html><head>
    <meta content="6565" property="product:retailer_item_id"/>
    <meta content="Test Product - 1Kg" property="og:title"/>
    <meta content="32.5" property="product:price:amount"/>
    <meta content="EGP" property="product:price:currency"/>
    <meta content="in stock" property="product:availability"/>
    </head><body><div class="price">
    <p class="after"> 32.5  LE</p>
    </div></body></html>"""
    connector = StaticSiteConnector(session=FakeSession({}))
    row = connector.parse(sample_page(html=html))[0]
    assert row["old_price"] is None and row["old_price_raw"] is None
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_valid_old_price_is_accepted_and_keeps_raw():
    row = parse_html(before="37.5 LE")
    assert row["old_price"] == 37.5 and row["old_price_raw"] == "37.5 LE"
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


@pytest.mark.parametrize("bad", ["0", "0 LE", "-2 LE"])
def test_non_positive_old_price_is_rejected(bad):
    row = parse_html(before=bad)
    assert row["old_price"] is not None and row["old_price"] <= 0
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "old_price must be > 0" in rejected[0]["reason"]


def test_old_price_raw_never_reaches_staging():
    """The staging builder maps explicit columns only: old_price_raw is
    connector-internal provenance and must not leak into prices_clean."""
    from src.transform.static_site_staging import PRICE_COLUMNS
    assert "old_price_raw" not in PRICE_COLUMNS
    assert "visible_price_raw" not in PRICE_COLUMNS


# --------------------------------- product-id fallback chain (Stage 24.3)

def test_meta_id_wins_over_everything():
    row = parse_html(item_id="6565")
    assert row["product_id"] == "6565"


def test_page_id_used_when_meta_absent():
    html = html_with().replace(
        '<meta content="6565" property="product:retailer_item_id"/>\n    ', "")
    connector = StaticSiteConnector(session=FakeSession({}))
    row = connector.parse(sample_page(html=html, product_id="6565"))[0]
    assert row["product_id"] == "6565"


@pytest.mark.parametrize("url, expected", [
    ("https://www.metro-markets.com/product/Any-Slug/6565", "6565"),
    ("https://www.metro-markets.com/product/Any-Slug/6565/", "6565"),
    ("https://www.metro-markets.com/product/Any-Slug/6565?src=web", "6565"),
])
def test_url_id_used_when_meta_and_page_id_absent(url, expected):
    html = html_with().replace(
        '<meta content="6565" property="product:retailer_item_id"/>\n    ', "")
    connector = StaticSiteConnector(session=FakeSession({}))
    row = connector.parse(sample_page(html=html, url=url))[0]
    assert row["product_id"] == expected


def test_no_id_anywhere_is_rejected():
    html = html_with().replace(
        '<meta content="6565" property="product:retailer_item_id"/>\n    ', "")
    connector = StaticSiteConnector(session=FakeSession({}))
    row = connector.parse(sample_page(
        html=html, url="https://www.metro-markets.com/product/no-id-page",
        product_id=None))[0]
    assert row["product_id"] is None
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "product_id" in rejected[0]["reason"]


def test_url_with_query_string_mismatch_is_caught():
    row = dict(parse_html(), url="https://www.metro-markets.com/product/X/6565?x=1",
               product_id="9999")
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "does not match" in rejected[0]["reason"]


# --------------------------------- visible-price raw fix (Stage 24.3)

@pytest.mark.parametrize("bad", ["abc", "45.9x"])
def test_malformed_visible_price_is_rejected(bad):
    row = parse_html(visible=bad)
    assert row["visible_price"] is None and row["visible_price_raw"] == bad
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "visible price is not a number" in rejected[0]["reason"]
    assert bad in rejected[0]["reason"]


@pytest.mark.parametrize("empty", ["", "   "])
def test_empty_visible_price_keeps_backward_behavior(empty):
    row = parse_html(visible=empty)
    assert row["visible_price"] is None and row["visible_price_raw"] is None
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_missing_after_element_keeps_backward_behavior():
    html = html_with().replace('<p class="after"> 32.5  LE</p>\n    ', "")
    connector = StaticSiteConnector(session=FakeSession({}))
    row = connector.parse(sample_page(html=html))[0]
    assert row["visible_price"] is None and row["visible_price_raw"] is None
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_matching_visible_price_is_accepted():
    row = parse_html(meta_price="32.5", visible=" 32.5  LE")
    assert row["price"] == 32.5 and row["visible_price"] == 32.5
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == [row] and rejected == []


def test_mismatching_visible_price_still_rejected():
    row = parse_html(meta_price="32.5", visible=" 40  LE")
    connector = StaticSiteConnector(session=FakeSession({}))
    valid, rejected = connector.validate([row])
    assert valid == []
    assert "32.5" in rejected[0]["reason"] and "40.0" in rejected[0]["reason"]


# ------------------------------------------------------- run() integration

def test_store_raw_saves_complete_batch_with_fetch_timestamps(monkeypatch):
    saved = []

    def fake_store(source, pages):
        saved.append((source, list(pages)))

    from src.common import raw_store
    monkeypatch.setattr(raw_store, "store_html_pages", fake_store)

    connector, _sleeps = make_connector(ok_session())
    pages = connector.fetch()
    connector.store_raw(pages)

    assert len(saved) == 1  # one atomic batch, not 15 independent transactions
    source, batch = saved[0]
    assert source == "static_site"
    assert len(batch) == 15
    for row, page in zip(batch, pages):
        assert row["http_status"] == 200
        assert row["url"] in {e["url"] for e in BASKET}
        assert row["fetched_at"] == page["fetched_at"]


def test_run_stores_parses_and_validates(monkeypatch):
    saved = []
    from src.common import raw_store
    monkeypatch.setattr(
        raw_store, "store_html_pages",
        lambda source, pages: saved.append((source, list(pages))),
    )

    connector, _sleeps = make_connector(ok_session())
    valid, rejected = connector.run(store=True)
    assert len(saved) == 1  # the 15 pages are persisted as one atomic batch
    source, batch = saved[0]
    assert source == "static_site"
    assert len(batch) == 15
    assert all(page["fetched_at"] for page in batch)
    assert len(valid) == 15 and rejected == []  # rows parsed from the pages
    for row in valid:
        assert row["source"] == "static_site"
        assert set(row) == ROW_KEYS
        assert datetime.fromisoformat(row["observed_at"])  # Cairo ISO stamp
    again, rejected_again = connector.run(store=False)  # fresh fetch: no persistence
    assert len(again) == 15 and rejected_again == []
    assert len(saved) == 1


def test_run_does_not_persist_partial_fetch(monkeypatch):
    session = ok_session()
    failed_url = BASKET[4]["url"]
    session.pages[failed_url] = requests.ConnectionError("timeout")
    stored = []

    from src.common import raw_store
    monkeypatch.setattr(raw_store, "store_html_pages",
                        lambda source, pages: stored.append(list(pages)))

    connector, _sleeps = make_connector(session)
    valid, rejected = connector.run(store=True)

    assert len(valid) == 14
    assert rejected == []
    assert connector.failed[0]["url"] == failed_url
    assert stored == []


@pytest.mark.parametrize("failure_kind", ["http_status", "invalid_html"])
def test_run_does_not_persist_invalid_snapshot(monkeypatch, failure_kind):
    session = ok_session()
    failed_url = BASKET[0]["url"]
    original = session.pages[failed_url]["text"]
    if failure_kind == "http_status":
        session.pages[failed_url] = {"status_code": 503, "text": original}
    else:
        session.pages[failed_url] = {"status_code": 200, "text": "<html>not a product</html>"}
    stored = []

    from src.common import raw_store
    monkeypatch.setattr(raw_store, "store_html_pages",
                        lambda source, pages: stored.append(list(pages)))

    connector, _sleeps = make_connector(session)
    valid, rejected = connector.run(store=True)

    assert len(valid) == 14
    assert len(rejected) == 1
    assert stored == []


def test_store_html_pages_uses_one_transaction_and_rolls_back_on_failure(monkeypatch):
    from src.common import raw_store

    class FakeCursor:
        def __init__(self, connection):
            self.connection = connection
            self.rows = None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def executemany(self, _sql, rows):
            self.rows = list(rows)
            if self.connection.fail:
                raise RuntimeError("insert failed")

    class FakeConnection:
        def __init__(self, fail=False):
            self.fail = fail
            self.committed = False
            self.rolled_back = False
            self.closed = False
            self.fake_cursor = FakeCursor(self)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self.rolled_back = exc_type is not None
            self.committed = exc_type is None
            return False

        def cursor(self):
            return self.fake_cursor

        def close(self):
            self.closed = True

    pages = [
        {"url": f"https://example.test/{i}", "http_status": 200,
         "html": f"<html>{i}</html>", "fetched_at": FIXED_TIME}
        for i in range(15)
    ]
    connection = FakeConnection()
    monkeypatch.setattr(raw_store, "_connect", lambda: connection)

    assert raw_store.store_html_pages("static_site", pages) == 15
    assert len(connection.fake_cursor.rows) == 15
    assert connection.committed and not connection.rolled_back and connection.closed

    broken_connection = FakeConnection(fail=True)
    monkeypatch.setattr(raw_store, "_connect", lambda: broken_connection)
    with pytest.raises(RuntimeError, match="insert failed"):
        raw_store.store_html_pages("static_site", pages)
    assert broken_connection.rolled_back
    assert not broken_connection.committed and broken_connection.closed


def test_sample_page_shape_matches_fetch_output():
    """The saved sample must keep the exact keys fetch() produces."""
    assert set(sample_page()) == {"product_id", "url", "http_status", "html",
                                  "fetched_at"}
