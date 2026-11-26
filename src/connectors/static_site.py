"""Static site connector (Metro Markets): raw-only scraper (tasks 2.6 / 2.7).

Fetches the 15 basket product pages once per run and returns the HTML
untouched. This stage does NO parsing and NO cleaning: parsing is task 3.1
onwards, so parse() returns no rows for now. Every page is saved untouched
in raw.html_pages through src/common/raw_store.py.

Politeness: 2 seconds between requests, clear user agent, stops immediately
on HTTP 403 / 429 (no retry inside the code; retries belong to the Airflow
task). Network problems on one page are recorded in self.failed and the run
continues with the next page.
"""
import time

import requests

from .base import BaseConnector

BASE_URL = "https://www.metro-markets.com"
DELAY_SECONDS = 2
TIMEOUT_SECONDS = 30
BLOCKED_STATUSES = (403, 429)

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
                          "http_status": resp.status_code, "html": resp.text})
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

    def parse(self, raw):
        """Raw-only stage: parsing is task 3.1, so no rows yet."""
        return []

    def validate(self, rows):
        """Raw-only stage: structural validation is task 3.2. Keeps everything."""
        return list(rows), []
