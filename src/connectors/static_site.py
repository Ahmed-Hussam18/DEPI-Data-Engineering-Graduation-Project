"""Static site connector (Metro Markets): scraper + HTML parser (tasks 2.6, 2.7, 3.1, 3.2).

fetch() requests the 15 basket product pages once per run and keeps the HTML
untouched; store_raw() saves every page in raw.html_pages through
src/common/raw_store.py. Parsing and structural validation live here; the
Arabic digit/price cleaning and unit normalisation are later tasks (3.3-3.7).

Parser rules (docs/sources.md, "Page Structure Used by the Parser"):
  product_id    <meta property="product:retailer_item_id">, falls back to the
                id of the fetched page (from the URL).
  name          <meta property="og:title">, falls back to the product <h5>.
  category      deepest breadcrumb link that points at /category...
  price         <meta property="product:price:amount"> is the source of truth.
                It is only cross-checked against div.price p.after, never
                replaced by it.
  old_price     div.price p.before (the struck-through price before a
                discount); empty when there is no discount.
  currency      <meta property="product:price:currency"> (EGP).
  availability  <meta property="product:availability">.

Politeness: 2 seconds between requests, clear user agent, stops immediately
on HTTP 403 / 429 (no retry inside the code; retries belong to the Airflow
task). Network problems on one page are recorded in self.failed and the run
continues with the next page.
"""
import re
import time
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

from .base import BaseConnector, is_number, reject

try:
    from zoneinfo import ZoneInfo

    _CAIRO = ZoneInfo("Africa/Cairo")
except (ImportError, KeyError):  # tzdata missing: pip install tzdata
    _CAIRO = timezone(timedelta(hours=2))

BASE_URL = "https://www.metro-markets.com"
DELAY_SECONDS = 2
TIMEOUT_SECONDS = 30
BLOCKED_STATUSES = (403, 429)

# Structural requirement for one price row (validate, task 3.2).
REQUIRED = ("source", "product_id", "product_name", "price", "currency",
            "observed_at")

# The fixed basket (docs/sources.md, section "Fixed Basket (15 Products)"),
# in the exact order of the table there.
BASKET = (
    {"item": "rice", "product_id": "4613",
     "url": f"{BASE_URL}/product/Al-Doha-Egyptian-White-Rice---1Kg/4613"},
    {"item": "sugar", "product_id": "6896",
     "url": f"{BASE_URL}/product/Rehana-White-Sugar---1kg/6896"},
    {"item": "flour", "product_id": "6565",
     "url": f"{BASE_URL}/product/Al-Doha-Fine-Flour---1Kg/6565"},
    {"item": "pasta", "product_id": "4408",
     "url": f"{BASE_URL}/product/Regina-Spaghetti-Pasta-1.6mm---400g/4408"},
    {"item": "lentils", "product_id": "27685",
     "url": f"{BASE_URL}/product/Metro-Yellow-Lentil---500g/27685"},
    {"item": "white_beans", "product_id": "27687",
     "url": f"{BASE_URL}/product/Metro-White-Beans---500g/27687"},
    {"item": "fava_beans", "product_id": "3513",
     "url": f"{BASE_URL}/product/Harvest-Plain-Fava-Beans-400g/3513"},
    {"item": "eggs", "product_id": "9478",
     "url": f"{BASE_URL}/product/Metro-Eggs-White-30Pc/9478"},
    {"item": "tea", "product_id": "5522",
     "url": f"{BASE_URL}/product/El-Arosa-Dust-Tea---250g/5522"},
    {"item": "salt", "product_id": "6563",
     "url": f"{BASE_URL}/product/Cooks-Iodized-Table-Salt---700g/6563"},
    {"item": "milk", "product_id": "25799",
     "url": f"{BASE_URL}/product/Labanita-Full-Cream-Milk-Tetra---1L/25799"},
    {"item": "tuna", "product_id": "4226",
     "url": f"{BASE_URL}/product/California-Garden-Solid-Tuna---185g/4226"},
    {"item": "white_cheese", "product_id": "1671",
     "url": f"{BASE_URL}/product/Domty-Feta-Cheese-Tetra-Pack---500g/1671"},
    {"item": "chicken", "product_id": "33084",
     "url": f"{BASE_URL}/product/Whole-Chicken--1Kg/33084"},
    {"item": "ghee", "product_id": "41062",
     "url": f"{BASE_URL}/product/Alexandria-Ghee---450g/41062"},
)


class StaticSiteConnector(BaseConnector):
    name = "static_site"
    HEADERS = {"User-Agent": "EcoPlatformBot/1.0 (student project)"}

    def __init__(self, session=None, sleep=None, basket=None):
        self.session = session or requests
        self.sleep = sleep or time.sleep
        self.basket = list(basket) if basket is not None else list(BASKET)
        self.failed = []  # {"product_id", "url", "error"} for pages that could not be fetched

    def fetch(self):
        """GET every basket product page once, in basket order. Returns pages."""
        pages = []
        for i, entry in enumerate(self.basket):
            url = entry["url"]
            if i > 0:
                self.sleep(DELAY_SECONDS)
            try:
                resp = self.session.get(url, headers=self.HEADERS,
                                        timeout=TIMEOUT_SECONDS)
            except requests.RequestException as exc:
                self.failed.append({"product_id": entry["product_id"],
                                    "url": url, "error": str(exc)})
                continue
            self.last_endpoint = url
            self.last_status = resp.status_code
            if resp.status_code in BLOCKED_STATUSES:
                raise RuntimeError(
                    f"static_site: blocked by the site (HTTP {resp.status_code}): {url}")
            pages.append({"product_id": entry["product_id"], "url": url,
                          "http_status": resp.status_code, "html": resp.text,
                          "fetched_at": datetime.now(_CAIRO).isoformat()})
        if not pages:
            raise RuntimeError("static_site: no page could be fetched")
        return pages

    def store_raw(self, raw):
        """Save every fetched page untouched in raw.html_pages."""
        from src.common import raw_store

        for page in raw:
            raw_store.store_html_page(source=self.name, url=page["url"],
                                      http_status=page["http_status"],
                                      html=page["html"])

    @staticmethod
    def _number(text):
        """Parse a site price like ' 32.5  LE' or '37.5' into a float, or None.

        Western digits only for now; Arabic-Indic digits are task 3.3, so an
        unparsable value becomes None and validate() rejects it (never zero).
        """
        if text is None:
            return None
        cleaned = re.sub(r"(?i)\b(le|egp)\b", " ", str(text))
        cleaned = cleaned.replace(",", "").strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", cleaned):
            return float(cleaned)
        return None

    def _parse_page(self, page):
        """Turn one fetched page dict into one price-row dict (task 3.1)."""
        soup = BeautifulSoup(page.get("html") or "", "html.parser")

        def meta(prop):
            tag = soup.find("meta", attrs={"property": prop})
            return tag.get("content") if tag else None

        product_id = meta("product:retailer_item_id") or page.get("product_id")
        name = meta("og:title")
        if not name:
            h5 = (soup.select_one(".product-details h5")
                  or soup.select_one("nav[aria-label='breadcrumb'] li.active h5"))
            name = h5.get_text(strip=True) if h5 else None
        categories = [a.get_text(strip=True) for a in
                      soup.select("nav[aria-label='breadcrumb'] a[href*='/category']")]
        after = soup.select_one("div.price p.after")
        before = soup.select_one("div.price p.before")
        return {
            "source": self.name,
            "product_id": product_id,
            "product_name": name,
            "category": categories[-1] if categories else None,
            "unit": None,  # unit normalisation is task 3.5; the size lives in the name
            "price": self._number(meta("product:price:amount")),
            "old_price": self._number(before.get_text() if before else None),
            "visible_price": self._number(after.get_text() if after else None),
            "currency": meta("product:price:currency"),
            "availability": meta("product:availability"),
            "url": page.get("url"),
            "http_status": page.get("http_status"),
            "observed_at": page.get("fetched_at") or page.get("collected_at"),
        }

    def parse(self, raw):
        """Parse the pages returned by fetch() into price-row dicts (task 3.1)."""
        pages = raw if isinstance(raw, list) else [raw]
        return [self._parse_page(page) for page in pages]

    def _price_mismatch(self, row):
        """Reason string when the meta price and the visible price disagree."""
        visible = row.get("visible_price")
        if visible is not None and is_number(visible) and visible != row["price"]:
            return (f"meta price {row['price']} does not match "
                    f"visible price {visible}")
        return None

    def _url_id_mismatch(self, row):
        """Reason string when product_id disagrees with the id in its own URL."""
        match = re.search(r"/(\d+)/?$", str(row.get("url") or ""))
        if match and row.get("product_id") is not None \
                and match.group(1) != str(row["product_id"]):
            return (f"product_id {row['product_id']} does not match "
                    f"id {match.group(1)} in the url")
        return None

    def validate(self, rows):
        """Structural validation only (task 3.2). Returns (valid, rejected)."""
        valid, rejected = [], []
        for r in rows:
            missing = [k for k in REQUIRED if k not in r]
            if missing:
                rejected.append(reject(r, f"missing field(s): {', '.join(missing)}"))
            elif not is_number(r["price"]):
                rejected.append(reject(r, f"price missing or not a number: {r['price']!r}"))
            elif r["price"] <= 0:
                rejected.append(reject(r, f"price must be > 0, got {r['price']}"))
            elif r.get("old_price") is not None and not is_number(r["old_price"]):
                rejected.append(reject(r, f"old_price missing or not a number: {r['old_price']!r}"))
            elif r.get("old_price") is not None and r["old_price"] <= 0:
                rejected.append(reject(r, f"old_price must be > 0, got {r['old_price']}"))
            elif self._price_mismatch(r):
                rejected.append(reject(r, self._price_mismatch(r)))
            elif self._url_id_mismatch(r):
                rejected.append(reject(r, self._url_id_mismatch(r)))
            else:
                valid.append(r)
        return valid, rejected
