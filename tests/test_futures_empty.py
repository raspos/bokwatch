"""A transient empty KRX response must not delete published observations."""
from datetime import date, datetime, timezone

import pytest

from bokwatch import fetch_futures as futures


def test_empty_response_preserves_existing_day_and_reports_failure(monkeypatch):
    old = [{"date": "2026-12-04", "month": "2026-12", "settle": 96.885}]
    saved, status = [], []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: list(old))
    monkeypatch.setattr(futures, "fetch_day", lambda *args: [])
    monkeypatch.setattr(futures, "save_futures", saved.extend)
    monkeypatch.setattr(futures, "record_status", lambda *args, **kw: status.append((*args, kw)))
    assert futures.main(["--days", "3"]) == 1
    assert saved == old
    assert status[0][0:2] == ("krx", False)
    assert "기존 선물 가격 유지" in status[0][2]
    assert status[0][3] == {"state": "retained", "reason": "empty_response", "data_asof": "2026-12-04", "retained_rows": 1}


def test_empty_unseen_date_does_not_delete_any_existing_observations(monkeypatch):
    # Without known observations this alone cannot classify a holiday or an outage.
    saved, status = [], []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: [])
    monkeypatch.setattr(futures, "fetch_day", lambda *args: [])
    monkeypatch.setattr(futures, "save_futures", saved.extend)
    monkeypatch.setattr(futures, "record_status", lambda *args, **kw: status.append((*args, kw)))
    assert futures.main(["--days", "3"]) == 1
    assert saved == []
    assert status[0][0:2] == ("krx", False)
    assert status[0][3]["reason"] == "data_pending"


def test_earlier_empty_weekday_is_not_guessed_to_be_a_holiday(monkeypatch):
    status = []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: [])
    monkeypatch.setattr(futures, "fetch_day", lambda day, key: [{"date": "2026-12-04"}] if day.day == 4 else [])
    monkeypatch.setattr(futures, "save_futures", lambda rows: None)
    monkeypatch.setattr(futures, "record_status", lambda *args, **kw: status.append(kw))
    assert futures.main(["--days", "5"]) == 0
    assert status[0]["data_asof"] == "2026-12-04"


def test_network_failure_retains_observations_and_is_distinct_from_empty(monkeypatch):
    old = [{"date": "2026-12-04", "month": "2026-12", "settle": 96.885}]
    saved, status = [], []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: list(old))
    def unavailable(*args):
        raise futures.KrxError("timeout", "connection")
    monkeypatch.setattr(futures, "fetch_day", unavailable)
    monkeypatch.setattr(futures, "save_futures", saved.extend)
    monkeypatch.setattr(futures, "record_status", lambda *args, **kw: status.append(kw))
    assert futures.main(["--days", "3"]) == 1
    assert saved == old
    assert status[0]["reason"] == "connection"


def test_request_contract_and_current_official_response_fields(monkeypatch):
    calls = []
    raw = {"BAS_DD": "20261203", "PROD_NM": futures.PROD,
           "MKT_NM": "정규", "ISU_CD": "A696C000", "ISU_NM": "3개월무위험금리 F 202612",
           "TDD_CLSPRC": "", "SETL_PRC": "96.88", "ACC_TRDVOL": "0", "ACC_OPNINT_QTY": "391"}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"OutBlock_1": [raw]}

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(futures.requests, "get", get)
    rows = futures.fetch_day(date(2026, 12, 3), "test-only")
    assert calls == [("https://data-dbg.krx.co.kr/svc/apis/drv/fut_bydd_trd",
                      {"params": {"basDd": "20261203"}, "headers": {"AUTH_KEY": "test-only"}, "timeout": 60})]
    assert rows == [{"date": "2026-12-03", "month": "2026-12", "settle": 96.88,
                     "close": "", "volume": 0, "oi": 391, "isu_cd": "A696C000"}]


@pytest.mark.parametrize("payload", [{"error": "upstream error"}, {"OutBlock_1": None}, {"OutBlock_1": {}}])
def test_schema_errors_are_not_classified_as_empty_nontrading_days(monkeypatch, payload):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    def get(*args, **kwargs):
        calls.append(1)
        return Response()

    monkeypatch.setattr(futures.requests, "get", get)
    with pytest.raises(futures.KrxError, match="응답 스키마 오류"):
        futures.fetch_day(date(2026, 12, 4), "test-only")
    assert len(calls) == 1


@pytest.mark.parametrize("code", [401, 403, 429])
def test_authentication_and_request_limits_are_not_retried(monkeypatch, code):
    calls = []
    class Response:
        status_code = code
    def get(*args, **kw):
        calls.append(1)
        return Response()
    monkeypatch.setattr(futures.requests, "get", get)
    with pytest.raises(futures.KrxError) as error:
        futures.fetch_day(date(2026, 12, 4), "test-only")
    assert len(calls) == 1
    assert error.value.reason == ("rate_limit" if code == 429 else "authentication")


def test_request_limit_stops_the_whole_date_range(monkeypatch):
    calls = []
    monkeypatch.setenv("KRX_API_KEY", "test-only")
    monkeypatch.setattr(futures, "now_kst", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(futures, "load_futures", lambda: [])
    def limited(*args):
        calls.append(1)
        raise futures.KrxError("HTTP 429", "rate_limit")
    monkeypatch.setattr(futures, "fetch_day", limited)
    monkeypatch.setattr(futures, "save_futures", lambda rows: None)
    monkeypatch.setattr(futures, "record_status", lambda *args, **kw: None)
    assert futures.main(["--days", "10"]) == 1
    assert len(calls) == 1
