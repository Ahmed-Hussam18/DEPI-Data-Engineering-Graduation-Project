"""Static site connector (Metro Markets): scraper + parser (tasks 2.6, 2.7, 3.1-3.5).

fetch() requests the 15 basket product pages once per run and keeps the HTML
untouched. run() parses and validates the entire basket before raw persistence:
only a complete 15/15 HTTP-200 validated snapshot is committed to raw.html_pages,
and the batch is inserted in one database transaction. Partial, blocked,
non-200 or structurally invalid collections are not persisted, so a later
raw-to-staging rebuild cannot mix partial attempts into a successful daily
snapshot. parse() extracts one price row per page and validate() checks the
structure; shared cleaning helpers live in src/common/cleaning.py (Arabic digits
3.3, Arabic text 3.4, units 3.5) and run BEFORE validation.
Timezone/deduplication and the staging builder are later tasks (3.6+).

Parser rules (docs/sources.md, "Page Structure Used by the Parser"):
  product_id    <meta property="product:retailer_item_id">, falls back to the
                id of the fetched page (from the URL).
  name          <meta property="og:title">, falls back to the product <h5>.
  category      deepest breadcrumb link that points at /category...
  price         <meta property="product:price:amount"> is the source of truth.
                It is only cross-checked against div.price p.after, never
                replaced by it.
  old_price     div.price p.before (the struck-through price before a
                discount). A missing or empty element means no discount
                (old_price = None, accepted); a malformed non-empty value is
                kept in old_price_raw and rejected by validate() with the
                raw text in the reason.
  visible_price div.price p.after is ONLY a cross-check of the meta price
                (never the stored value). A malformed non-empty text is kept
                in visible_price_raw and rejected; missing/empty keeps the
                existing behavior. Neither *_raw field reaches staging.
  product_id    the meta id wins; then the fetched page id; then the
                trailing numeric id of the URL (urlsplit, trailing slash and
                query aware). Never derived from names or slugs.
  currency      <meta property="product:price:currency"> (EGP).
  availability  <meta property="product:availability">.
  unit / qty    parsed from the product name only when the pattern is
                supported (cleaning.parse_quantity); unit_price is per BASE
                unit (kg / l) and stays None when the size is unknown.

Politeness: 2 seconds between requests, clear user agent, stops immediately
on HTTP 403 / 429 and on a detected CAPTCHA / anti-bot challenge page (no
retry inside the code; retries belong to the Airflow task). Network problems
on one page are recorded in self.failed and the run continues with the next
page. A challenge is never solved or bypassed - the whole collection run
stops.
"""
import time
from datetime import datetime, timedelta, timezone
from typing import ClassVar
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from src.common import cleaning

from .base import (
    BaseConnector,
    ChallengeDetectedError,
    SourceBlockedError,
    is_number,
    reject,
)

try:
    from zoneinfo import ZoneInfo

    _CAIRO = ZoneInfo("Africa/Cairo")
except (ImportError, KeyError):  # tzdata missing: pip install tzdata
    _CAIRO = timezone(timedelta(hours=2))

BASE_URL = "https://www.metro-markets.com"
DELAY_SECONDS = 2
TIMEOUT_SECONDS = 30
BLOCKED_STATUSES = (403, 429)

# Anti-bot challenge markers (task 7.9): a CAPTCHA/challenge page may answer
# with HTTP 200, so the response body and headers are screened for DISTINCTIVE
# vendor signatures only. Every marker below is specific to a challenge
# mechanism - verified against all 45 real collected product pages: none of
# them appears in any real page (the plain word "cloudflare" DOES appear in
# every real page because the site sits behind Cloudflare, so it is never a
# standalone marker; it only sharpens the "attention required" phrase).
# 2026-12-04 basket replacement: product 1671 (Domty Feta, long-term out of
# stock) was replaced by product 2895 (Feta Cheese - 1Kg) by team agreement.
# The one-time verification fetch of the 2895 page answered HTTP 200 with the
# normal product metas (og:title, breadcrumbs, price/currency/availability)
# and no challenge markers; it was fetched outside the scheduled runs.
CHALLENGE_MARKERS = (
    "cdn-cgi/challenge-platform",   # Cloudflare challenge script path
    "cf-turnstile",                 # Cloudflare Turnstile widget
    "cf_chl_",                      # Cloudflare challenge script variables
    "recaptcha/api.js",             # reCAPTCHA widget script
    "g-recaptcha",                  # reCAPTCHA widget element
    "hcaptcha.com",                 # hCaptcha widget script
    "h-captcha",                    # hCaptcha widget element
)
CHALLENGE_PHRASES = (
    "just a moment",                # Cloudflare interstitial title
    "checking your browser",        # classic browser-check interstitial
    "attention required",           # Cloudflare block page title
)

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
    {"item": "white_cheese", "product_id": "2895",
     "url": f"{BASE_URL}/product/Feta-Cheese---1Kg/2895"},
    {"item": "chicken", "product_id": "33084",
     "url": f"{BASE_URL}/product/Whole-Chicken--1Kg/33084"},
    {"item": "ghee", "product_id": "41062",
     "url": f"{BASE_URL}/product/Alexandria-Ghee---450g/41062"},
)


class StaticSiteConnector(BaseConnector):
    name = "static_site"
    HEADERS: ClassVar = {"User-Agent": "EcoPlatformBot/1.0 (student project)"}

    def __init__(self, session=None, sleep=None, basket=None):
        self.session = session or requests
        self.sleep = sleep or time.sleep
        self.basket = list(basket) if basket is not None else list(BASKET)
        self.failed = []  # {"product_id", "url", "error"} for pages that could not be fetched

    @staticmethod
    def _looks_like_challenge(resp):
        """Conservative anti-bot challenge detection for an HTTP 200 response.

        Matches DISTINCTIVE vendor signatures only (see CHALLENGE_MARKERS /
        CHALLENGE_PHRASES above), case-insensitively. Returns True when the
        page looks like a CAPTCHA / challenge page. The plain word
        "cloudflare" alone never triggers this: the real product pages all
        mention Cloudflare, so "attention required" additionally requires the
        vendor name next to it to stay conservative.
        """
        lowered = (resp.text or "").lower()
        headers = getattr(resp, "headers", None) or {}
        try:
            mitigated = (headers.get("cf-mitigated") or "").lower()
        except AttributeError:
            mitigated = ""
        if "challenge" in mitigated:
            return True
        if any(marker in lowered for marker in CHALLENGE_MARKERS):
            return True
        for phrase in CHALLENGE_PHRASES:
            # "attention required" alone is too generic for an outright match;
            # require the Cloudflare vendor name beside it.
            if (phrase in lowered
                    and (phrase != "attention required" or "cloudflare" in lowered)):
                return True
        return False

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
                raise SourceBlockedError(
                    f"static_site: blocked by the site (HTTP {resp.status_code}): {url}")
            if self._looks_like_challenge(resp):
                raise ChallengeDetectedError(
                    f"static_site: the site presented a CAPTCHA / anti-bot "
                    f"challenge at {url} (HTTP {resp.status_code}). Stopping "
                    f"the collection run; the challenge is not solved or "
                    f"bypassed - resolve it manually or wait.")
            pages.append({"product_id": entry["product_id"], "url": url,
                          "http_status": resp.status_code, "html": resp.text,
                          "fetched_at": datetime.now(_CAIRO).isoformat()})
        if not pages:
            raise RuntimeError("static_site: no page could be fetched")
        return pages

    def run(self, store=True):
        """Fetch, parse and validate the basket; persist only a complete snapshot.

        A partial or invalid batch must not enter raw.html_pages: the staging
        builder rebuilds from that table, so storing an incomplete attempt
        could otherwise mix newer partial prices with an older successful
        collection on the next rebuild.
        """
        raw = self.fetch()
        successful_pages = [page for page in raw if page["http_status"] == 200]
        non_success_pages = [page for page in raw if page["http_status"] != 200]

        rows = self.parse(successful_pages)
        valid, rejected = self.validate(rows)
        rejected.extend(
            reject(
                {"product_id": page.get("product_id"), "url": page.get("url")},
                f"HTTP status {page['http_status']} is not 200",
            )
            for page in non_success_pages
        )

        complete_snapshot = (
            len(raw) == len(self.basket)
            and not self.failed
            and not non_success_pages
            and not rejected
            and len(valid) == len(self.basket)
        )
        if store and complete_snapshot:
            self.store_raw(raw)
        return valid, rejected

    def store_raw(self, raw):
        """Commit the complete HTML batch atomically, preserving fetch timestamps."""
        from src.common import raw_store

        raw_store.store_html_pages(self.name, raw)

    @staticmethod
    def _url_product_id(url):
        """The trailing numeric id of a product URL, or None.

        URL-aware (urlsplit): a trailing slash and a query string are both
        handled; the id is only ever the numeric last path segment - never
        derived from the product name or the slug.
        """
        if not url:
            return None
        path = urlsplit(str(url)).path.rstrip("/")
        last = path.rsplit("/", 1)[-1]
        return last if last.isdigit() else None

    @staticmethod
    def _number(text):
        """Site price -> float via cleaning.to_number (task 3.3).

        cleaning.to_number handles Western AND Arabic-Indic digits with exact
        Decimal math and returns None for unparsable text (never zero); the
        connector keeps float values so the record contract matches the
        other connectors (fx_gold).
        """
        value = cleaning.to_number(text)
        return float(value) if value is not None else None

    def _parse_page(self, page):
        """Turn one fetched page dict into one price-row dict (task 3.1)."""
        soup = BeautifulSoup(page.get("html") or "", "html.parser")

        def meta(prop):
            tag = soup.find("meta", attrs={"property": prop})
            return tag.get("content") if tag else None

        product_id = (meta("product:retailer_item_id")
                      or page.get("product_id")
                      or self._url_product_id(page.get("url")))
        name = meta("og:title")
        if not name:
            h5 = (soup.select_one(".product-details h5")
                  or soup.select_one("nav[aria-label='breadcrumb'] li.active h5"))
            name = h5.get_text(strip=True) if h5 else None
        categories = [a.get_text(strip=True) for a in
                      soup.select("nav[aria-label='breadcrumb'] a[href*='/category']")]
        after = soup.select_one("div.price p.after")
        after_text = after.get_text(strip=True) if after else None
        before = soup.select_one("div.price p.before")
        # Keep the raw old-price text: an absent or empty element means "no
        # discount" (old_price = None), but a malformed non-empty value must
        # survive for validate() to reject it instead of silently dropping it.
        before_text = before.get_text(strip=True) if before else None
        # Size lives only inside the name (docs/sources.md); unknown -> None.
        size = cleaning.parse_quantity(name)
        price = self._number(meta("product:price:amount"))
        unit_price = (cleaning.unit_price(price, size[2])
                      if size and size[2] is not None else None)
        return {
            "source": self.name,
            "product_id": product_id,
            "product_name": cleaning.normalize_arabic_text(name),
            "category": (cleaning.normalize_arabic_text(categories[-1])
                         if categories else None),
            "unit": size[0] if size else None,
            "quantity": float(size[1]) if size else None,
            "unit_price": float(unit_price) if unit_price is not None else None,
            "price": price,
            "old_price": self._number(before_text),
            "old_price_raw": before_text or None,
            "visible_price": self._number(after_text),
            "visible_price_raw": after_text or None,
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
        url_id = self._url_product_id(row.get("url"))
        if url_id and row.get("product_id") is not None \
                and url_id != str(row["product_id"]):
            return (f"product_id {row['product_id']} does not match "
                    f"id {url_id} in the url")
        return None

    @staticmethod
    def _blank(value):
        """True when a required textual value is absent or empty/whitespace."""
        return value is None or (isinstance(value, str) and not value.strip())

    def validate(self, rows):
        """Structural validation only (task 3.2). Returns (valid, rejected).

        A required field is rejected when its key is absent, its value is
        None, or (for text) it is an empty/whitespace-only string. `price`
        keeps its own dedicated numeric checks and reasons; optional fields
        (category, old_price, unit, quantity, unit_price, availability,
        visible_price, http_status, url) are not required, and the internal
        provenance fields old_price_raw / visible_price_raw are never
        required either.
        """
        valid, rejected = [], []
        for r in rows:
            missing = [k for k in REQUIRED if k not in r]
            if missing:
                rejected.append(reject(r, f"missing field(s): {', '.join(missing)}"))
                continue
            blank = [k for k in REQUIRED
                     if k != "price" and self._blank(r[k])]
            if blank:
                rejected.append(reject(r, f"missing value(s): {', '.join(blank)}"))
                continue
            if not is_number(r["price"]):
                rejected.append(reject(r, f"price missing or not a number: {r['price']!r}"))
                continue
            if r["price"] <= 0:
                rejected.append(reject(r, f"price must be > 0, got {r['price']}"))
                continue
            if r.get("old_price_raw") is not None and r.get("old_price") is None:
                rejected.append(reject(
                    r, f"old_price missing or not a number: {r['old_price_raw']!r}"))
                continue
            if r.get("old_price") is not None and not is_number(r["old_price"]):
                rejected.append(reject(r, f"old_price missing or not a number: {r['old_price']!r}"))
                continue
            if r.get("old_price") is not None and r["old_price"] <= 0:
                rejected.append(reject(r, f"old_price must be > 0, got {r['old_price']}"))
                continue
            if r.get("visible_price_raw") is not None \
                    and r.get("visible_price") is None:
                rejected.append(reject(
                    r, f"visible price is not a number: {r['visible_price_raw']!r}"))
                continue
            if self._price_mismatch(r):
                rejected.append(reject(r, self._price_mismatch(r)))
                continue
            if self._url_id_mismatch(r):
                rejected.append(reject(r, self._url_id_mismatch(r)))
                continue
            valid.append(r)
        return valid, rejected
