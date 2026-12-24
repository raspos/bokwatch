from datetime import date, datetime
from unittest.mock import Mock

import pytest
import requests

from bokwatch import fetch_cdcurve as cd


def response(status=200, text="<message></message>", **headers):
    return Mock(status_code=status, headers=headers, text=text)


def quote():
    cols = ["AAA", "당일", "5사 평균", "1", "2", "3", "4", "5", "6"]
    values = "".join(f"<val{i}>{v}</val{i}>" for i, v in enumerate(cols, 1))
    return response(text=f"<message><BISComDspDatDTO>{values}</BISComDspDatDTO></message>")


@pytest.fixture
def local(monkeypatch, tmp_path):
    session, status = Mock(), Mock()
    monkeypatch.setattr(cd.requests, "Session", lambda: session)
    monkeypatch.setattr(cd.time, "sleep", lambda _: None)
    monkeypatch.setattr(cd, "CSV_PATH", tmp_path / "cd_curve.csv")
    monkeypatch.setattr(cd, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(cd, "record_status", status)
    monkeypatch.setattr(cd, "now_kst", lambda: datetime(2026, 12, 14, 12))
    monkeypatch.setattr(cd.sys, "argv", ["fetch_cdcurve"])
    cd.save({"2026-12-11": dict(date="2026-12-11", source=cd.SOURCE,
                                **{t: 3 for t in cd.TENORS})})
    return session, status


@pytest.mark.parametrize("error,limit", [
    (requests.ConnectTimeout(), 2), (requests.ReadTimeout(), 2),
    (requests.exceptions.SSLError(), 1), (response(403), 1),
    (response(429), 1), (response(503, **{"Retry-After": "60"}), 1),
    (response(502), 2), (response(text="<html>unavailable</html>"), 1),
])
def test_outage_stops_the_whole_window_and_preserves_previous_data(local, error, limit):
    s, status = local
    before = cd.CSV_PATH.read_bytes()
    s.post.side_effect = [error] * 40
    assert cd.main() == 1
    assert s.post.call_count == limit
    assert cd.CSV_PATH.read_bytes() == before
    assert status.call_args.args[:2] == ("cdcurve", False)
    assert status.call_args.kwargs["data_asof"] == "2026-12-11"
    s.close.assert_called_once()


def test_temporary_outage_can_recover_on_one_read_retry(local):
    s, _ = local
    s.post.side_effect = [requests.ConnectTimeout(), quote()]
    assert cd.fetch_day(date(2026, 12, 11), s)["y1"] == 6
    assert s.post.call_count == 2


def test_a_later_error_does_not_report_the_window_as_success(local):
    s, status = local
    s.post.side_effect = [quote(), response(429)]
    assert cd.main() == 1
    assert s.post.call_count == 2
    assert status.call_args.args[1] is False
    assert len(cd.load_curve()) == 2


def test_no_publication_today_allowed_but_missing_known_day_fails(local, monkeypatch):
    s, status = local
    s.post.return_value = response()
    monkeypatch.setattr(cd.sys, "argv", ["fetch_cdcurve", "--days", "0"])
    assert cd.main() == 0
    status.assert_not_called()
    monkeypatch.setattr(cd.sys, "argv", ["fetch_cdcurve", "--days", "3"])
    assert cd.main() == 1
    assert status.call_args.args[1] is False

@pytest.mark.parametrize("bad", [
    lambda x: x.replace("<val9>6</val9>", ""),
    lambda x: x.replace("<val5>2</val5>", "<val5>NaN</val5>"),
    lambda x: x.replace("AAA", "AA"),
    lambda x: x.replace("</message>", "<val1>"),
    lambda x: x.replace("</message>", x[len("<message>"):]),
])
def test_malformed_current_curve_is_not_a_holiday(bad, local):
    s, status = local
    s.post.return_value = response(text=bad(quote().text))
    before = cd.CSV_PATH.read_bytes()
    assert cd.main() == 1
    assert s.post.call_count == 1
    assert cd.CSV_PATH.read_bytes() == before


def test_rate_limit_stays_blocked_across_runs(local, monkeypatch):
    s, status = local
    s.post.return_value = response(429)
    assert cd.main() == 1
    assert status.call_args.kwargs["state"] == "source_locked"
    monkeypatch.setattr(cd, "read_json", lambda *args: {"cdcurve": {"state": "source_locked"}})
    assert cd.main() == 1
    assert s.post.call_count == 1


def test_ecos_is_date_matched_and_not_a_substitute(local):
    row = cd.load_curve()["2026-12-11"]
    assert cd.compare_ecos(row)["ecos91"] is None
    cd.CSV_PATH.with_name("rates.csv").write_text(
        "date,id,value,source\n2026-12-10,cd91,3.25,ECOS 817Y002/010502000\n"
        "2026-12-11,cd91,3.01,ECOS 817Y002/010502000\n", encoding="utf8")
    report = cd.compare_ecos(row)
    assert report["tenors"]["m3"] == 3.0 and report["gap_bp"] == -1.0
    assert set(report["tenors"]) == set(cd.TENORS)

def test_pre_release_never_polls_today_and_keeps_asof(local, monkeypatch):
    session, status = local
    monkeypatch.setattr(cd.sys, "argv", ["fetch_cdcurve", "--days", "0"])
    assert cd.main() == 0
    session.post.assert_not_called()
    status.assert_not_called()
    assert max(cd.load_curve()) == "2026-12-11"
    monkeypatch.setattr(cd, "now_kst", lambda: datetime(2026, 12, 14, 18, 1))
    session.post.return_value = quote()
    assert cd.main() == 0 and session.post.call_count == 1
    assert status.call_args.kwargs["data_asof"] == "2026-12-14"


def test_connection_recovery_fetches_only_missing_days_before_resuming_revisions(local, monkeypatch):
    s, status = local
    monkeypatch.setattr(cd, "now_kst", lambda: datetime(2026, 12, 15, 12))
    row = cd.load_curve()["2026-12-11"]
    days = [f"2026-12-{d:02d}" for d in (1, 2, 3, 4, 7, 8, 9, 10, 11)]
    cd.save({d: dict(row, date=d) for d in days})
    old = {"cdcurve": {"ok": False, "state": "error", "reason": "connection"}}
    monkeypatch.setattr(cd, "read_json", lambda *args: old)
    s.post.return_value = quote()
    assert cd.main() == 0
    assert s.post.call_count == 1
    assert b"<val21>20261214</val21>" in s.post.call_args.kwargs["data"]
    assert status.call_args.kwargs["data_asof"] == "2026-12-14"
    assert cd.load_curve()["2026-12-11"] == row
    old.clear()
    s.post.reset_mock()
    assert cd.main() == 0 and s.post.call_count == 10


@pytest.mark.parametrize("known,expected", [(quote(), 0), (response(), 1), (response(429), 1)])
def test_connection_recovery_empty_day_checks_one_known_release(local, monkeypatch, known, expected):
    s, status = local
    monkeypatch.setattr(cd, "now_kst", lambda: datetime(2026, 12, 15, 12))
    monkeypatch.setattr(cd.sys, "argv", ["fetch_cdcurve", "--days", "4"])
    old = {"cdcurve": {"ok": False, "state": "error", "reason": "connection"}}
    monkeypatch.setattr(cd, "read_json", lambda *args: old)
    s.post.side_effect = [response(), known]
    assert cd.main() == expected
    assert s.post.call_count == 2
    assert b"<val21>20261211</val21>" in s.post.call_args.kwargs["data"]
    assert status.call_args.kwargs["data_asof"] == "2026-12-11"
    if known.status_code == 429:
        assert status.call_args.kwargs["state"] == "source_locked"


def test_kofia_wrapped_message_is_the_only_source_of_the_observation():
    day = "2026-12-15"
    message = quote().text
    assert cd.checked_day(f"<root>{message}</root>", day) == cd.checked_day(message, day)
    rates = message.removeprefix("<message>").removesuffix("</message>")
    for xml in (f"<root><message/>{message}</root>", f"<root><message/>{rates}</root>",
                f"<message>{message}</message>"):
        with pytest.raises(RuntimeError):
            cd.checked_day(xml, day)


@pytest.mark.parametrize("scheduled,previous_run,calls,timeout", [
    ("1", "51253689815", 1, 18),
    ("0", "51253689815", 2, 8),
    ("1", None, 2, 8),
])
def test_prior_cloud_connect_timeout_keeps_budget(local, monkeypatch, scheduled, previous_run, calls, timeout):
    session, status = local
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("SKIP_IF_DONE_TODAY", scheduled)
    prior = dict(ok=False, state="error", reason="connection", message="ConnectTimeout",
                 last_failure="2026-12-11T09:00+09:00", last_attempt="2026-12-11T09:00+09:00",
                 run_id=previous_run)
    monkeypatch.setattr(cd, "read_json", lambda *args: {"cdcurve": prior})
    session.post.side_effect = requests.ConnectTimeout()
    before = cd.CSV_PATH.read_bytes()
    assert cd.main() == 1
    assert session.post.call_count == calls
    assert all(c.kwargs["timeout"] == (timeout, 30) for c in session.post.call_args_list)
    assert status.call_args.kwargs["reason"] == "connection"
    assert cd.CSV_PATH.read_bytes() == before


def test_cloud_timeout_recovery_respects_holds_and_uses_normal_timeout_after_connect(local, monkeypatch):
    session, status = local
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("SKIP_IF_DONE_TODAY", "1")
    prior = dict(ok=False, state="error", reason="connection", message="ConnectTimeout",
                 last_failure="2026-12-11T09:00+09:00", last_attempt="2026-12-11T09:00+09:00",
                 run_id="51253689815")
    monkeypatch.setattr(cd, "read_json", lambda *args: {"cdcurve": prior})
    session.post.side_effect = [quote(), response(429)]
    assert cd.main() == 1
    assert [c.kwargs["timeout"] for c in session.post.call_args_list] == [(18, 30), (8, 30)]
    assert status.call_args.kwargs["state"] == "source_locked"


@pytest.mark.parametrize("scheduled,run_id,attempts,seconds", [
    ("1", None, 1, 18), ("0", None, 2, 8), ("1", "123", 2, 8),
])
def test_scheduled_runner_after_local_repair(local, monkeypatch, scheduled, run_id, attempts, seconds):
    session, status = local
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("SKIP_IF_DONE_TODAY", scheduled)
    prior = dict(ok=True, state="updated", run_id=run_id,
                 last_failure="2026-12-10T14:11+09:00", last_success="2026-12-11T08:46+09:00",
                 last_attempt="2026-12-11T08:46+09:00")
    monkeypatch.setattr(cd, "read_json", lambda *args: {"cdcurve": prior})
    session.post.side_effect = requests.ConnectTimeout()
    before = cd.CSV_PATH.read_bytes()
    assert cd.main() == 1
    assert session.post.call_count == attempts
    assert all(c.kwargs["timeout"] == (seconds, 30) for c in session.post.call_args_list)
    assert status.call_args.kwargs["reason"] == "connection"
    assert cd.CSV_PATH.read_bytes() == before
