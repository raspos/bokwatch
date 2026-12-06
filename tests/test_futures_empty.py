"""A transient empty KRX response must not delete published observations."""
from datetime import datetime, timezone

from bokwatch import fetch_futures as futures


def test_empty_response_preserves_existing_day_and_reports_failure(monkeypatch):
    old = [{"date": "2026-12-04", "month": "2026-12", "settle": 96.885}]
    saved, status = [], []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: list(old))
    monkeypatch.setattr(futures, "fetch_day", lambda *args: [])
    monkeypatch.setattr(futures, "save_futures", saved.extend)
    monkeypatch.setattr(futures, "record_status", lambda *args: status.append(args))
    assert futures.main(["--days", "3"]) == 1
    assert saved == old
    assert status[0][0:2] == ("krx", False)
    assert "기존 선물 가격 유지" in status[0][2]


def test_new_nontrading_day_empty_response_is_not_an_error(monkeypatch):
    saved, status = [], []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: [])
    monkeypatch.setattr(futures, "fetch_day", lambda *args: [])
    monkeypatch.setattr(futures, "save_futures", saved.extend)
    monkeypatch.setattr(futures, "record_status", lambda *args: status.append(args))
    assert futures.main(["--days", "3"]) == 0
    assert saved == []
    assert status[0][0:2] == ("krx", True)
