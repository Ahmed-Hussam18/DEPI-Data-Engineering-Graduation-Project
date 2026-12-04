"""Unit tests for scripts/backfill_fx_gold.py (historical FX/Gold backfill).

The checkpoint must decide completeness from the payload's own `date` field
(regardless of which endpoint stored it) and must require seven valid records
with zero rejects. Everything runs offline: no database, no network.
"""
import importlib.util
import os

SCRIPT_PATH = os.path.join(
    os.path.dirname(__file__), "..", "scripts", "backfill_fx_gold.py")


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "backfill_fx_gold", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_module()

PRIMARY_URL = ("https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api"
               "@{date}/v1/currencies/usd.json")
FALLBACK_URL = "https://{date}.currency-api.pages.dev/v1/currencies/usd.json"
LATEST_URL = ("https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api"
              "@latest/v1/currencies/usd.json")


def payload(day, egp=50.0):
    """A valid-shape source payload: 7 records once parsed (4 cur + 3 karats)."""
    usd = {"eur": 0.5, "gbp": 0.4, "sar": 0.1, "xau": 0.0004}
    if egp is not None:
        usd["egp"] = egp
    return {"date": day, "usd": usd}


def test_scan_treats_primary_cdn_payload_as_complete():
    rows = [(PRIMARY_URL.format(date="2024-03-02"), payload("2024-03-02"))]
    complete, incomplete, malformed = backfill.scan_stored_dates(rows)
    assert complete == {"2024-03-02"} and not incomplete and not malformed


def test_scan_treats_fallback_payload_as_complete():
    rows = [(FALLBACK_URL.format(date="2025-01-01"), payload("2025-01-01"))]
    complete, incomplete, malformed = backfill.scan_stored_dates(rows)
    assert complete == {"2025-01-01"} and not incomplete and not malformed


def test_scan_treats_latest_collected_payload_as_complete():
    rows = [(LATEST_URL, payload("2026-12-02"))]
    complete, incomplete, malformed = backfill.scan_stored_dates(rows)
    assert complete == {"2026-12-02"} and not incomplete and not malformed


def test_scan_flags_malformed_payload_without_egp():
    """No EGP in the payload violates the connector's shape contract
    (ValueError): it is malformed, never silently treated as a date."""
    rows = [("anything", {"date": "2026-01-01",
                          "usd": {"eur": 0.5, "gbp": 0.4, "sar": 0.1,
                                  "xau": 0.0004}})]
    complete, incomplete, malformed = backfill.scan_stored_dates(rows)
    assert complete == set() and not incomplete
    assert malformed == ["2026-01-01"]


def test_scan_flags_incomplete_payload_as_not_complete():
    """Parseable but partial source data (a currency missing from the API
    that day) is incomplete: it must be retried, never skipped."""
    raw = payload("2026-01-01")
    del raw["usd"]["eur"], raw["usd"]["gbp"], raw["usd"]["sar"]
    rows = [("anything", raw)]                       # 4 valid, 3 rejected
    complete, incomplete, malformed = backfill.scan_stored_dates(rows)
    assert complete == set() and not malformed
    assert incomplete == {"2026-01-01": (4, 3)}


def test_scan_is_endpoint_agnostic_and_deduplicates_dates():
    day = "2026-01-01"
    rows = [(PRIMARY_URL.format(date=day), payload(day)),
            (FALLBACK_URL.format(date=day), payload(day)),
            (LATEST_URL, payload(day))]
    complete, incomplete, malformed = backfill.scan_stored_dates(rows)
    assert complete == {day} and not incomplete and not malformed
    # resume semantics: scanning the same stored rows again gives the same
    # complete set, so the main loop skips the date instead of re-fetching.
    complete_again, _, _ = backfill.scan_stored_dates(rows)
    assert complete_again == complete


def test_scan_prefers_a_complete_payload_over_an_incomplete_one():
    day = "2026-01-01"
    rows = [(PRIMARY_URL.format(date=day), payload(day, egp=None)),   # partial
            (FALLBACK_URL.format(date=day), payload(day))]            # complete
    complete, incomplete, _ = backfill.scan_stored_dates(rows)
    assert complete == {day} and not incomplete


def test_is_unavailable_matches_only_source_404s():
    assert backfill.is_unavailable(
        "FX/Gold: all endpoints failed: 404 Client Error: Not Found for url: "
        "https://2024-03-01.currency-api.pages.dev/v1/currencies/usd.json")
    assert not backfill.is_unavailable(
        "FX/Gold: all endpoints failed: HTTPSConnectionPool host timed out")
    assert not backfill.is_unavailable(
        "FX/Gold: all endpoints failed: connection reset by peer")
    assert not backfill.is_unavailable("")


def test_expected_record_count_is_seven():
    assert backfill.EXPECTED_RECORDS == 7
    rows = backfill.FxGoldConnector().parse(payload("2026-01-01"))
    valid, rejected = backfill.FxGoldConnector().validate(rows)
    assert len(valid) == 7 and not rejected
