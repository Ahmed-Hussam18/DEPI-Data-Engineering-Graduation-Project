
# Data Sources

This file documents every data source of the Egypt Economic Intelligence Platform: what it is, how it is collected, which rules apply, and what its known limits are.

# 1. FX and Gold: fawazahmed0 Currency API (R1)

| Item | Value |
|---|---|
| Type | REST API, JSON, no API key |
| URL | `https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{date}/v1/currencies/usd.json` (`{date}` = `latest` or `YYYY-MM-DD`) |
| Fallback | `https://{date}.currency-api.pages.dev/v1/currencies/usd.json` |
| Data | 200+ currencies and metals, daily, USD as base |
| EGP support | VERIFIED 2026-11-26: `usd.json` for `latest` has `egp` (54.21) and `xau`, 340 codes in total. The connector still refuses a response without `egp` |
| Gold | `xau` = troy ounces per 1 USD. We derive EGP per gram: `egp / xau / 31.1035`, then multiply by karat/24 for 24K, 21K and 18K |
| Rate limits | VERIFIED 2026-11-26: the repository README says "No Rate limits". We call it once a day |
| Terms | VERIFIED 2026-11-26: the GitHub repository `fawazahmed0/exchange-api` carries the CC0 1.0 licence (public domain) |
| History | VERIFIED 2026-11-26 on the jsDelivr URL: the first date available is **2024-03-02** (2024-03-01 and earlier answer 404). Backfill range for task 3.13: 2024-03-02 to today |
| Limitation | Gold is the international spot price converted to EGP. It is NOT the jeweller's price in Egypt |
| Sample | `tests/samples/fx_gold_usd_latest.json` |
| Fallback plan | If EGP/XAU is missing or the API disappears, switch to another API with the same output shape. Only `fx_gold.py` changes |

# 2. World Bank API (R1)

| Item | Value |
|---|---|
| Type | REST API, JSON, no API key |
| URL | `https://api.worldbank.org/v2/country/EGY/indicator/FP.CPI.TOTL.ZG?format=json&per_page=500` |
| Data | Egypt, Inflation, consumer prices (annual %), one value per year |
| Gaps | Some years have `value: null`. Kept as NULL; staging decides (task 4.10) |
| Frequency | Annual, so we collect it monthly or less |
| Rate limits | No key; we make one call per run |
| Terms | World Bank open data terms, commonly CC BY 4.0: VERIFY and cite the World Bank in the demo |
| Sample | `tests/samples/world_bank_egy_inflation.json` |

# 3. Official File: CBE Consumer Price Index (R1)

**Status: CHOSEN (task 1.16)**

| Item | Value |
|---|---|
| Publisher | Central Bank of Egypt (CBE), Economic Research, Time Series. The index itself is calculated by CAPMAS and republished by the CBE |
| Page | `https://www.cbe.org.eg/en/economic-research/time-series/downloadlist?category=706A9057F8454F7284BE8143070D88C4` (Inflation, CPI, Monthly) |
| Direct link | `https://www.cbe.org.eg/-/media/project/cbe/listing/time-series/inflation/cpi/cpi--monthly_.xls` ("All Years") |
| Per-year files | `.../cpi/cpi-monthly-2025-2026.xlsx` (same layout, one fiscal year) |
| Format | Excel. One sheet per fiscal year (July to June), 21 sheets from 2005/06 to 2025/26 |
| Content | CPI and weights for the main groups, urban Egypt, base 2018/2019 = 100. We use the "All Items" row (Arabic: الرقم العام) |
| Headers | Row with month labels in English ("July 2025", "Aug. 2025", "Sept. 2025"); row labels in Arabic and English; column C = relative weights |
| Update frequency | Monthly (CBE page showed "Last Updated 09 Nov 2026" for the October 2026 figure). The xls we downloaded was last saved May 2026 and ended at April 2026, so the file can lag the page |
| Size | About 350 KB (xls, all years) |
| Terms | No licence text on the page. Public statistical data from a public institution. VERIFY the CBE "terms of use" before the demo and cite CBE / CAPMAS as the source |
| Our indicator codes | `CPI_URBAN_INDEX` (index as published) and `CPI_URBAN_YOY` (year-over-year %, computed in staging) |
| Parser | `parse_cbe_cpi_workbook()` in `src/connectors/official_file.py`. 230 monthly values from 2005-07 to 2026-04 |
| Sample | `tests/samples/cbe_cpi_monthly_2025_2026.xlsx` (real file, fiscal year 2025/26) |

Known limits (be honest in the demo):

- The file lags the CBE web page by a few months.
- Months not published yet are empty cells. We skip them, we do not store NULL.
- Gaps inside the source file: 2007-09 to 2008-06 and 2009-09 to 2010-06 (those two sheets only hold the first months in the "All Items" row layout we read).
- The 2006/07 sheet labels August 2006 as "Aug.2007" (typo in the source). The parser takes the year from the fiscal year, not from each label.
- **Operational decision (Task 7.9): manual-only by default.** The Airflow container reads the operator-provided workbook at `OFFICIAL_FILE_PATH` and registers the copy in `raw.files`; no CBE HTTP request is made in the default configuration. If the file is missing, `ManualFileUnavailableError` fails this source run immediately without retries. Automated download can only be explicitly enabled with `OFFICIAL_FILE_AUTO_DOWNLOAD=true` after automated access is approved. When enabled, it uses the honest bot User-Agent and never uses proxies, User-Agent rotation or CAPTCHA bypass. Written permission has not been obtained.
- Headline inflation (the annual %) is not in this file. It is the YOY we compute from the index.

Other candidates we did not choose: CAPMAS monthly bulletin (PDF, harder to parse), CBE core inflation (published as PDF press releases).

# 4. Static Shopping Site: Metro Markets (R2)

| Item | Value |
|---|---|
| Site | https://www.metro-markets.com |
| Technique | `requests` + `BeautifulSoup` (server-rendered HTML, no JavaScript needed) |
| Data | Public shelf prices of a fixed basket of 15 staple products |
| Schedule | Daily, 06:00 Africa/Cairo |
| Currency | EGP, VAT inclusive (stated in the site's terms) |

## Why This Site

- Pages are server-rendered: names, prices and links are present in the raw HTML.
- Every product page exposes price, currency, availability and a stable numeric item ID in `<meta property="product:*">` tags.
- On 2026-10-22, the price matched in three places for all 15 basket products: the category-page card, the product-page price element, and the product meta tag.

## Responsible Scraping

- robots.txt (checked 2026-10-22 and **re-checked 2026-12-03**, HTTP 200): `User-agent: *` with an empty `Disallow:`, so nothing is disallowed. An open robots.txt grants no permission - politeness rules below are ours.
- Terms and Conditions (https://www.metro-markets.com/terms-and-conditions, checked 2026-10-22 and re-checked 2026-12-03, HTTP 200): no clause about robots, crawling, scraping or automated access was found. R1's full review (2026-12-03, Issue #64) reached the same conclusion for both https://www.metro-markets.com and https://egypt.metro-markets.com, and notes a contact address (contact@metro-markets.com) exists for permission requests. The terms themselves do not grant permission. The project owner confirms that the written approval's issue date, exact approved scope, and internal correspondence reference are complete and verified by the team. The private correspondence is retained internally and is not reproduced in this public repository. Scraping remains bound to the approved scope and the operational safeguards below.
- Because robots.txt is fully open, the politeness rules come from us:
  - Identify the bot: `User-Agent: EcoPlatformBot/1.0 (student project)` (code: `src/connectors/static_site.py`). The CBE browser User-Agent disguise was removed on 2026-12-03.
  - At least 2 seconds between requests (`DELAY_SECONDS = 2`).
  - Production reads only the 15 basket product pages per attempt. Schedule: daily 06:00 Africa/Cairo (`0 6 * * *`), `catchup=False`, **`max_active_runs=1`** so runs never overlap; extraction has an **`execution_timeout` of 15 minutes and one bounded retry for transient failures.
  - No search, login, cart, checkout or pagination requests in production. Public prices only, no personal data.
  - **Immediate stop, no retries:** HTTP 403, HTTP 429 or a CAPTCHA/anti-bot challenge raises `SourceBlockedError` / `ChallengeDetectedError` and Airflow converts it to `AirflowFailException`. Ordinary transient errors allow one retry. The extraction is all-or-nothing: all 15 basket products must validate, otherwise `IncompleteExtractionError` prevents transform/load and preserves the last successful DWH snapshot. Each source runs in its own DAG, so one source's failure does not stop the others.
  - Never evade a block: no proxy rotation, no User-Agent rotation, no CAPTCHA solving.
- Only code and small excerpts are published (see `tests/samples/`). Full pages are not republished. R3's review (2026-12-03, Issue #64) confirmed no full Metro pages or database dumps are tracked on `main`; the remaining Metro product HTML sample is a trimmed excerpt (3,392 bytes). The unused `tests/samples/metro_category_excerpt.html` was removed in PR #66 after repository-wide reference checks confirmed it was not used by tests or production code.
- Runtime-tested behavior vs code-level behavior: the challenge/stop paths above are unit-tested with mock HTML (45 real collected pages checked for false positives); the Airflow conversion was executed in an isolated Airflow 2.11 container with networking disabled. A real blocked-CAPTCHA event in production has not happened yet.
- **Observed production evidence (reviewed against `main` @ `b2a5451`, before the hardening on this branch):** 7 scheduled/manual `metro_daily` runs, all `success` with 15 records each; `raw.html_pages` held 120 rows across the 15 URLs (8 fetches per URL). The reason for 8 fetches vs the 7 runs joined in the review query is not fully explained and is recorded as an open question. The review also observed two manual triggers 37 seconds apart (2026-12-01); **`max_active_runs=1` (this branch) prevents that overlap going forward.** Evidence: R4's review in Issue #64. A separate SELECT-only re-check on a different machine's production database also found a 15-page orphan batch with a single shared `collected_at` and no matching pipeline run. The date and exact timestamps are not independently verified in the current evidence set; this is recorded as a historical pre-hardening observation, not as proof about the current implementation (full analysis: `docs/evidence/task_7_9_r2_consolidation.md`).

### Permission status and operational decisions (task 7.9)

Recorded explicitly, since the terms and robots.txt are silent rather than permissive:

1. **Metro Markets:** written permission has been received, and the approval date, exact scope, and internal correspondence reference are confirmed complete and verified by the team. Private correspondence is retained internally and is not published here. Continue to follow the approved scope and the fixed 15-product collection safeguards above; no broader scope is implied.
2. **CBE:** team-lead decision is manual-only by default through `OFFICIAL_FILE_PATH`. Automated access remains disabled unless `OFFICIAL_FILE_AUTO_DOWNLOAD=true` is deliberately configured after an approved access decision. Written permission has not been obtained.

## Page Structure Used by the Parser

| Field | Where it is found |
|---|---|
| Product ID | `<meta property="product:retailer_item_id">`, and the number at the end of the URL `/product/<slug>/<id>` |
| Current price | `<meta property="product:price:amount">`, cross-checked against `div.price p.after` |
| Old price (discount) | `div.price p.before` (empty when there is no discount) |
| Currency | `<meta property="product:price:currency">` (EGP) |
| Availability | `<meta property="product:availability">` |
| Name | `og:title`, first `<h5>`, last breadcrumb item |
| Category path | `nav[aria-label="breadcrumb"]` |
| Brand | `product:brand` (unreliable: private-label items show "Private Label", the whole chicken shows "Fresh") |
| Size / unit | Only inside the product name; product pages have no separate unit field |

Rule (implemented in `validate()`): the price is read from the meta tag; when it differs from the visible price element (`div.price p.after`), the record is a structural validation failure and is rejected with a reason.

## Fixed Basket (15 Products)

| # | Item (our label) | Product ID | Product name on site | Size | Price on 2026-10-22 (EGP) | Notes |
|---|---|---|---|---|---|---|
| 1 | Rice | 4613 | Al Doha Egyptian White Rice | 1 kg | 41.99 | |
| 2 | Sugar | 6896 | Rehana White Sugar | 1 kg | 39.99 | Only white sugar in its category; the other products are powdered or icing sugar |
| 3 | Flour | 6565 | Al Doha Fine Flour | 1 kg | 32.50 | Discount that day (old price 37.50) |
| 4 | Pasta | 4408 | Regina Spaghetti Pasta 1.6mm | 400 g | 25.99 | Discount that day (old price 30.99); the name differs on category cards |
| 5 | Lentils | 27685 | Metro Yellow Lentil | 500 g | 39.99 | |
| 6 | White beans | 27687 | Metro White Beans | 500 g | 64.99 | |
| 7 | Fava beans (canned) | 3513 | Harvest Plain Fava Beans | 400 g | 18.99 | Discount that day (old price 22.45) |
| 8 | Eggs | 9478 | Metro Eggs White | 30 pcs | 148.95 | Egg size is not stated on the page |
| 9 | Tea | 5522 | El-Arosa Dust Tea | 250 g | 53.95 | |
| 10 | Salt | 6563 | Cooks Iodized Table Salt | 700 g | 15.99 | |
| 11 | Milk | 25799 | Labanita Full Cream Milk Tetra | 1 L | 54.00 | |
| 12 | Tuna | 4226 | California Garden Solid Tuna | 185 g | 82.99 | The page description says it is packed in sunflower oil |
| 13 | White cheese | 2895 | Feta Cheese | 1 kg | 119.99 (verified 2026-12-04) | Replaced 1671 (Domty Feta Cheese Tetra Pack, 500 g) by team agreement on 2026-12-04 — 1671 was long-term out of stock |
| 14 | Chicken | 33084 | Whole Chicken | 1 kg | 164.99 | Listed as a fixed 1 kg pack |
| 15 | Ghee | 41062 | Alexandria Ghee | 450 g | 291.99 | Tracked instead of cooking oil (see limits) |

This table fixes only which products are tracked. Index weights are decided separately (index view). A product is replaced only by team agreement, because the index compares the same product over time.

### Basket replacement decision (2026-12-04)

Product 1671 (Domty Feta Cheese Tetra Pack, 500 g) was out of stock on every
collected day (2026-11-26 and 2026-12-04), so the basket never had a complete
15/15 day and `serving.v_basket_index` returned no rows. By team agreement on
**2026-12-04** the basket slot was replaced by product **2895** (Feta Cheese
- 1Kg, same "Egyptian Soft Cheese" category, 1 kg pack). The replacement page
was verified once on 2026-12-04 with the project's own collection policy
(one request, `EcoPlatformBot/1.0 (student project)`, no retries or
evasions): HTTP 200, product ID 2895 in the meta tag and URL, og:title and
breadcrumbs present, meta price 119.99 EGP agreeing with the visible price
element, `product:availability = "in stock"`, and the 1Kg size parsed into a
per-kg `unit_price`. The project owner confirmed that the written Metro
permission covers adding this URL to the collection scope (the exact scope
and correspondence stay internal and are not published here). The collection
scope stays 15 product pages per attempt; nothing else about the schedule,
delays or safeguards changes. The index has no historical values to rebase -
it was empty - so the series starts on the first day all 15 products are
priced, with that day's `index_value` = 100.00. 1671's historical records
(raw pages, staging product row, `dim_product` SCD2 entry) are kept and are
not rewritten.

## Collection Code (fetch, parse, validate)

The collector is `src/connectors/static_site.py` (`StaticSiteConnector`, source name `static_site`). `fetch()` requests the 15 basket product pages once per run, waits 2 seconds between requests, sends the `EcoPlatformBot/1.0 (student project)` user agent, stops immediately on HTTP 403 or 429, and never retries inside the code (retries belong to the Airflow task). `run()` parses and validates the full basket before persistence: only a complete 15/15 HTTP-200 validated snapshot is written to `raw.html_pages`. `raw_store.store_html_pages()` inserts the full batch in one database transaction, so a DB insert failure rolls back every page. Partial network failures, non-200 responses, or invalid product rows are logged and are not persisted; this prevents a future raw-to-staging rebuild from mixing pages from an incomplete attempt with the last successful snapshot.

`parse()` extracts one structured row per page. The `product_id` fallback order is: 1) the `product:retailer_item_id` meta tag; 2) the `product_id` of the fetched page (known during collection); 3) the trailing numeric ID of the URL path. URL parsing is query-string and trailing-slash aware (`urllib.parse.urlsplit`), and IDs are never derived from product names or slugs - with no valid ID anywhere the row is rejected.

Prices: `product:price:amount` is the stored price source of truth. `div.price p.after` is used ONLY to cross-validate it: a non-empty malformed visible price is rejected with a reason that quotes the raw text, a valid mismatch between the two is rejected, and a missing or empty visible element keeps the existing optional cross-check behavior (the row is accepted).

The internal fields `old_price_raw` and `visible_price_raw` keep the raw source text so `validate()` can quote it in rejection reasons; they never reach the staging tables - `staging.prices_clean` is filled from explicit columns only.

Everything else comes straight from the page: name from `og:title`, category from the deepest breadcrumb `/category` link, `old_price` from `div.price p.before` (a missing or empty element means no discount and stays NULL; a malformed non-empty value is rejected with an `old_price`-specific reason that quotes the raw source text), currency, availability, url, http_status and the fetch instant.

`validate()` rejects records whose required values are absent, None or blank, whose price is not a positive number, whose `old_price` is invalid, or whose meta price / visible price and product_id / URL id disagree. Every rejection carries a reason that maps onto `ops.records_rejected`.

`src/common/cleaning.py` (tasks 3.3-3.5) turns the extracted values into clean data: Arabic-Indic and Eastern Arabic-Indic digits, thousands separators and the `LE`/`EGP` suffix become exact `Decimal` numbers; Arabic text is normalized (NFKC, tatweel and harakat removed, whitespace collapsed, and the checklist unifications أ إ آ ٱ → ا and ى → ي); pack sizes are parsed into supported units (kg, g, l, ml, pc) and `unit_price` is calculated per BASE unit (kg / l). Unknown sizes stay NULL - nothing is guessed. `to_number()` returns an exact `Decimal`; the connector converts it to `float` at the record boundary so every connector keeps the same float-valued record contract (like `fx_gold`) - Decimal values are not carried through the whole pipeline.

Offline tests: `python -m pytest tests/test_static_site.py tests/test_cleaning.py tests/test_static_site_staging.py`.

## Staging Builder (rebuild from raw)

`src/transform/static_site_staging.py` rebuilds `staging.products` and `staging.prices_clean` from the stored raw pages - it never makes new HTTP requests. It re-runs the same parser and validator, takes the observation time from the raw `collected_at`, derives the Cairo-local `price_date` (task 3.6), deduplicates on `(product_id, source, price_date)` with the latest `observed_at` winning (task 3.7), keeps `old_price`, and writes both tables in one transaction (idempotent: the source's rows are deleted and rebuilt from all raw pages). Out-of-stock products stay in `staging.products` but get no price row, so `staging.prices_clean` never holds NULL prices. Build-time rejections are logged to `ops.records_rejected` with `stage = 'transform'` when a run_id is passed (task 3.8).

The Metro Airflow DAG is `dags/metro_daily.py` (DAG ID `metro_daily`) and uses R4's `make_source_dag` template, `StaticSiteConnector`, and `load_static_site_staging`. It runs the standard 7-task pipeline (start_run, extract_and_validate, transform, quality_gate, load, post_load_checks, finish_run) on the daily schedule `0 6 * * *` (Africa/Cairo), with `retries = 1`, `max_active_runs = 1`, a 15-minute extraction timeout, and an all-or-nothing 15-product snapshot check. If extraction is incomplete, transform/load are skipped and the last successful DWH snapshot is preserved. It stages into `staging.prices_clean` and loads prices through `sql/load/load_prices.sql` into `dwh.fact_price`. Since R4's run_id propagation (PR #38), the pipeline passes `run_id` to the staging builder when supported, so build-time rejections are linked to the real pipeline run. The Compose stack creates DAGs paused; unpause `metro_daily` in the Airflow UI to enable its schedule.

## Known Limits

1. Branch not selected: the site header shows "Choose Branch" and we do not select one, so prices are the default list. The site's terms say the range and prices may differ by delivery location.
2. Discounts: basket products with a struck-through old price (on 2026-10-22: 6565, 4408, 3513; on 2026-11-26: 6565) store BOTH prices - the current one in `price` and the struck-through one in `staging.prices_clean.old_price` (column added by R3). `dwh.fact_price` keeps only the price actually paid.
3. No cooking oil: no bottled edible oil was found in the English catalogue (searches for oil, sunflower and corn, and no oil category in the category tree). The Arabic catalogue was not searched. Ghee is tracked instead. IDSC publishes daily prices of basic commodities including sunflower oil, which could serve as a reference outside the basket (to be decided by the team).
4. Names are not stable across page types (category card vs product page), so identity relies on `product_id` only.
5. Category names on the site are unreliable (for example, the "Balady Ghee" category contains cheese-labelled items and "Fresh Milk" contains cream), so our own category labels are used.
6. Descriptions are empty for 7 of the 15 products, and brand metadata is unreliable.
7. Weighed goods: the terms say weighed goods are charged by unit price and the delivered quantity may differ. We record only the listed shelf price.
8. Short verification window: prices were checked within a single day, so stability over time is unknown until daily collection runs.

## Sources Evaluated and Rejected

| Site | Result | Reason |
|---|---|---|
| Carrefour Egypt | Rejected | Its terms forbid using robots or spiders to navigate the site and restrict copying or storing content beyond personal non-commercial use (read from an archived 2021 copy, because the live terms page is script-rendered). Automated requests from our test machine also received no response (bot protection). |
| Spinneys Egypt | Rejected | Client-rendered app: category pages return no products in the HTML, and the terms page is unreadable without JavaScript. |
| Awlad Ragab | Rejected | Brochure site: offers are published as images, with no online shop prices. |
| Seoudi | Rejected | Corporate website only, no online shop. |
| Gourmet Egypt | Backup | Server-rendered Magento shop; terms (revised 2022-11-15) have no scraping clause. Its robots.txt is ambiguous: the `*` group is open, but a long disallow list (checkout, customer, catalog and others) follows another bot's group, so we would treat it as applying to us. Prices are premium, so it is less representative of basic goods. |

