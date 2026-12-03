import csv
import os
import tempfile

import pytest

from src.connectors.base import SourceBlockedError
from src.connectors.official_file import OfficialFileConnector, normalize_header


class _FakeResponse:
    def __init__(self, status_code=200, content=b"PK\x03\x04"):
        self.status_code = status_code
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            err = requests.HTTPError(f"{self.status_code}")
            err.response = self
            raise err


class _FakeSession:
    def __init__(self, response):
        self.response = response
        self.headers_used = None

    def get(self, url, headers=None, timeout=None):
        self.headers_used = headers
        return self.response


def test_normalize_header_arabic():
    assert normalize_header("  إجمالي   الشهر ") == "اجمالي الشهر"
    assert normalize_header("أحمد") == "احمد"


def test_parse_csv_with_fixed_columns():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "cpi.csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["الشهر", "معدل التضخم", "ملاحظات"])
            w.writerow(["2026-08", 14.5, "x"])
            w.writerow(["2026-09", "", "y"])  # missing value -> None
        c = OfficialFileConnector(url="http://example.test/cpi.csv", save_dir=tmp)
        c.COLUMN_MAP = {"الشهر": "period", "معدل التضخم": "value"}
        rows = c.parse({"file_path": path})
        valid, rejected = c.validate(rows)
        assert len(valid) == 2 and not rejected
        assert valid[0]["value"] == 14.5 and valid[1]["value"] is None
        assert valid[0]["source"] == "official_file"


def test_parse_fails_loudly_when_columns_change():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "cpi.csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(["other", "columns"])
        c = OfficialFileConnector(url="http://x", save_dir=tmp)
        c.COLUMN_MAP = {"الشهر": "period", "معدل التضخم": "value"}
        try:
            c.parse({"file_path": path})
        except ValueError:
            return
        raise AssertionError("expected ValueError")


# --------------------------------------------- compliance / blocked handling

def test_download_uses_project_user_agent_not_browser_disguise():
    session = _FakeSession(_FakeResponse(200, content=b"PK\x03\x04excel"))
    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls", session=session)
    c._download()
    assert session.headers_used["User-Agent"] == "EcoPlatformBot/1.0 (student project)"
    assert not hasattr(c, "BROWSER_HEADERS")  # browser disguise removed


def test_blocked_403_raises_source_blocked_error_without_fallback():
    session = _FakeSession(_FakeResponse(403))
    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls", session=session)
    with pytest.raises(SourceBlockedError):
        c.fetch()


def test_blocked_429_raises_source_blocked_error_without_fallback():
    session = _FakeSession(_FakeResponse(429))
    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls", session=session)
    with pytest.raises(SourceBlockedError):
        c.fetch()


def test_blocked_with_manual_file_falls_back_to_local_copy(tmp_path):
    local = tmp_path / "cpi--monthly_.xls"
    local.write_bytes(b"PK\x03\x04manual")
    session = _FakeSession(_FakeResponse(403))
    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls", session=session,
                              save_dir=str(tmp_path / "raw"))
    c.LOCAL_PATH = str(local)
    info = c.fetch()
    assert os.path.basename(info["file_path"]) == "cpi--monthly_.xls"
    assert info["file_path"].startswith(str(tmp_path / "raw"))


def test_transient_error_keeps_runtime_error(tmp_path):
    """A transient network error keeps the plain RuntimeError => the
    configured retry policy still applies (blocked errors do NOT)."""

    class _BoomSession:
        def get(self, url, headers=None, timeout=None):
            import requests

            raise requests.ConnectionError("connection reset")

    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls",
                              session=_BoomSession())
    with pytest.raises(RuntimeError) as excinfo:
        c.fetch()
    assert not isinstance(excinfo.value, SourceBlockedError)
    assert "connection reset" in str(excinfo.value)


# ------------------------------------------------- successful download path
# Regression (Stage 25): _download() must RETURN the bytes on the success
# path - a review found it was missing `return resp.content`, which made the
# successful download return None and crash the file write in fetch().

XLS_BYTES = b"PK\x03\x04" + b"cpi-workbook-bytes" * 8


def test_download_returns_exact_response_bytes_on_http_200():
    session = _FakeSession(_FakeResponse(200, content=XLS_BYTES))
    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls", session=session)
    returned = c._download()
    assert returned == XLS_BYTES, "_download() must return the exact bytes"


def test_fetch_writes_downloaded_bytes_to_save_dir(tmp_path):
    import hashlib

    session = _FakeSession(_FakeResponse(200, content=XLS_BYTES))
    c = OfficialFileConnector(url="https://www.cbe.org.eg/x.xls",
                              session=session, save_dir=str(tmp_path / "raw"))
    info = c.fetch()
    saved = tmp_path / "raw" / "x.xls"
    assert saved.exists(), "fetch() must write the file into save_dir"
    with open(saved, "rb") as f:
        on_disk = f.read()
    assert on_disk == XLS_BYTES
    assert info["file_name"] == "x.xls"
    assert info["file_path"] == str(saved)
    assert info["size_bytes"] == len(XLS_BYTES)
    assert info["sha256"] == hashlib.sha256(XLS_BYTES).hexdigest()
