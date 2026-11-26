import os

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

SAMPLES = os.path.join(os.path.dirname(__file__), "samples", "local")


class FakeResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text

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
    pages = {e["url"]: {"status_code": 200, "text": f"<html>{e['url']}</html>"}
             for e in BASKET}
    return FakeSession(pages)


def make_connector(session):
    sleeps = []
    connector = StaticSiteConnector(session=session, sleep=sleeps.append)
    return connector, sleeps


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
        assert set(page) == {"product_id", "url", "http_status", "html"}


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


def test_store_raw_saves_every_page(monkeypatch):
    saved = []

    def fake_store(source, url, http_status, html):
        saved.append({"source": source, "url": url,
                      "http_status": http_status, "html": html})

    from src.common import raw_store
    monkeypatch.setattr(raw_store, "store_html_page", fake_store)

    connector, _sleeps = make_connector(ok_session())
    pages = connector.fetch()
    connector.store_raw(pages)
    assert len(saved) == 15
    for row in saved:
        assert row["source"] == "static_site"
        assert row["http_status"] == 200
        assert row["url"] in {e["url"] for e in BASKET}


def test_run_returns_no_rows_and_store_works(monkeypatch):
    saved = []
    from src.common import raw_store
    monkeypatch.setattr(raw_store, "store_html_page",
                        lambda **kw: saved.append(kw))

    connector, _sleeps = make_connector(ok_session())
    assert connector.run(store=False) == ([], [])
    valid, rejected = connector.run(store=True)
    assert (valid, rejected) == ([], [])
    assert len(saved) == 15
