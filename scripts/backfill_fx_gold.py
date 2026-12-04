"""Historical load of FX/gold rates (task 3.13).

Usage (needs internet + the database from docker compose):
    python scripts/backfill_fx_gold.py 2024-03-02 2026-12-02

For each day it calls the API for that date and stores the response in raw.
A date is considered complete when a stored payload for that API date parses
and validates to the expected seven valid records (4 currencies + 3 gold
karats) with zero rejected rows - whichever endpoint stored it (primary CDN,
fallback URL or the daily `latest` fetch) does not matter: the payload's own
`date` field decides which day a response belongs to. Complete dates are
skipped, so the script can be interrupted and re-run safely.

Per-date outcomes are reported explicitly: skipped (already complete), saved
(newly stored and complete), partial (stored but with rejected rows or fewer
than seven valid records), unavailable (HTTP 404 on BOTH endpoints - the date
does not exist in the source) and failed (anything else: network errors,
malformed responses, date mismatches). Only genuine 404s are classified as
unavailable; every other error is listed as failed with its message.

The World Bank connector needs no backfill: every response already holds all
years. NOTE: the API history starts on 2024-03-02 (verified): use that as the
start date; dates after the API's latest published day answer 404 and are
reported as unavailable until the source publishes them.
"""

import os
import sys
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.common.raw_store import _connect
from src.connectors.fx_gold import FxGoldConnector

DELAY_SECONDS = 0.5        # unchanged politeness delay between dates
EXPECTED_RECORDS = 7       # USD/EUR/GBP/SAR + XAU 24K/21K/18K per valid payload


def stored_payload_rows():
    """(endpoint, payload) pairs for every stored fx_gold response."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT endpoint, payload FROM raw.api_responses "
                "WHERE source = 'fx_gold' AND payload IS NOT NULL"
            )
            return cur.fetchall()
    finally:
        conn.close()


def scan_stored_dates(rows, connector=None):
    """Classify stored fx_gold payloads by the API date inside each payload.

    rows: (endpoint, payload) pairs. The stored endpoint is deliberately
    ignored - completeness is decided by the payload content alone, so a date
    is complete when ANY stored payload for it parses and validates to
    EXPECTED_RECORDS valid rows with zero rejects.

    Returns (complete, incomplete, malformed):
      complete   set of API dates that are fully covered by stored raw data
      incomplete {api_date: (valid_count, rejected_count)} - parseable
                 payloads that do not validate completely
      malformed  list of API dates (or None when even the date is unreadable)
                 whose payloads cannot be parsed at all
    """
    connector = connector or FxGoldConnector()
    complete, incomplete, malformed = set(), {}, []
    for _endpoint, payload in rows:
        api_date = payload.get("date") if isinstance(payload, dict) else None
        if not api_date:
            malformed.append(None)
            continue
        try:
            valid, rejected = connector.validate(connector.parse(payload))
        except ValueError:
            malformed.append(api_date)
            continue
        if len(valid) == EXPECTED_RECORDS and not rejected:
            complete.add(api_date)
            incomplete.pop(api_date, None)
        else:
            if api_date not in complete:
                incomplete[api_date] = (len(valid), len(rejected))
    return complete, incomplete, malformed


def is_unavailable(error):
    """True only when BOTH endpoints returned a genuine HTTP 404.

    The connector records each endpoint's own failure on the raised error
    (``error.attempts``). A date is unavailable only when every attempted
    endpoint failed with HTTP status 404 - the date does not exist in the
    source. Mixed outcomes (404 + timeout, 404 + 503, 503 + 404), network
    errors, malformed payloads and any legacy error without per-endpoint
    detail are NOT unavailable: they are reported as failed.
    """
    attempts = getattr(error, "attempts", None)
    if not attempts or len(attempts) != len(FxGoldConnector.URLS):
        return False
    return all(
        getattr(getattr(exc, "response", None), "status_code", None) == 404
        for _url, exc in attempts
    )


def main(start, end):
    complete, incomplete, malformed = scan_stored_dates(stored_payload_rows())
    skipped, saved, partial, unavailable, failed = [], [], [], [], []
    day = start
    while day <= end:
        iso = day.isoformat()
        if iso in complete:
            skipped.append(iso)
        else:
            connector = FxGoldConnector(date=iso)
            try:
                raw = connector.fetch()
            except RuntimeError as exc:
                if is_unavailable(exc):
                    unavailable.append(iso)
                else:
                    failed.append((iso, str(exc)[:200]))
                time.sleep(DELAY_SECONDS)
                day += timedelta(days=1)
                continue
            if raw.get("date") != iso:
                # The source answered with a different day: do not store it
                # under this date's name - report and move on.
                failed.append(
                    (iso, f"payload date mismatch: API returned {raw.get('date')!r}"))
            else:
                connector.store_raw(raw)   # same storage path as connector.run()
                valid, rejected = connector.validate(connector.parse(raw))
                if len(valid) == EXPECTED_RECORDS and not rejected:
                    saved.append(iso)
                else:
                    partial.append((iso, len(valid), len(rejected)))
            time.sleep(DELAY_SECONDS)
        day += timedelta(days=1)

    print("\n=== backfill report ===")
    print(f"range: {start.isoformat()} .. {end.isoformat()}")
    print(f"skipped (already complete in raw): {len(skipped)}")
    if skipped:
        print("  " + ", ".join(skipped))
    print(f"saved (newly stored, complete): {len(saved)}")
    if partial:
        print(f"partial / rejected payloads: {len(partial)}")
        for iso, valid_count, rejected_count in partial:
            print(f"  {iso}: valid={valid_count} rejected={rejected_count}")
    print(f"unavailable (404 on both endpoints): {len(unavailable)}")
    if unavailable:
        print("  " + ", ".join(unavailable))
    print(f"failed (other errors): {len(failed)}")
    for iso, error in failed:
        print(f"  {iso}: {error}")
    if incomplete:
        print(f"stored incomplete payloads (not retried as complete): "
              f"{len(incomplete)}")
        for iso, counts in sorted(incomplete.items()):
            print(f"  {iso}: valid={counts[0]} rejected={counts[1]}")
    if malformed:
        print(f"malformed stored payloads: {len(malformed)} -> {malformed}")
    print(f"\nDone: saved={len(saved)} skipped={len(skipped)} "
          f"unavailable={len(unavailable)} partial={len(partial)} "
          f"failed={len(failed)}")
    if failed:
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(
            "usage: python scripts/backfill_fx_gold.py START_DATE END_DATE (YYYY-MM-DD)"
        )
    sys.exit(main(date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])))
