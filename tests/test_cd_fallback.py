from datetime import datetime, timezone
from unittest.mock import Mock
import pytest
import requests

from scripts.check_cd_fallback import cd, compare, eligible


def test_one_comparison_after_local_recovery_only():
    now = datetime(2026, 12, 21, 6, tzinfo=timezone.utc)
    failed = "2026-12-21T02:00:00Z"
    old = dict(ok=False, state="error", reason="connection", message="ConnectTimeout",
               last_failure=failed, last_attempt=failed, data_asof="2026-12-15", run_id="1")
    local = dict(ok=True, state="updated", run_id=None, last_success="2026-12-21T03:00:00Z",
                 last_failure=failed, last_attempt="2026-12-21T03:00:00Z", data_asof="2026-12-18")
    daily = dict(id=1, status="completed", created_at="2026-12-21T01:55:00Z")
    noop = dict(id=2, status="completed", event="schedule", head_sha="recovery",
                conclusion="success", created_at="2026-12-21T04:00:00Z")
    def check(before=old, after=local, recent=noop, prior=(), t=now):
        return eligible(before, after, [daily, recent], [{"id": 3}, *prior], "recovery", "3", t)
    assert check()
    assert not check(before=dict(old, state="source_locked"))
    assert not check(before=dict(old, message="HTTP 429"))
    assert not check(after=dict(local, run_id="123"))
    assert not check(recent=dict(noop, status="in_progress"))
    assert not check(recent=dict(noop, head_sha="newer"))
    assert not check(prior=[noop.copy()])
    assert not check(prior=[dict(noop,id=4)])
    assert not check(t=now.replace(hour=3, minute=59))


@pytest.mark.parametrize("mode", ["match", "timeout", "changed", "blocked", "not_live"])
def test_compare_never_retries_or_writes(mode, monkeypatch):
    key = "2026-12-18"
    tenors = {t: 3.4 for t in cd.TENORS}
    source = dict(date=key, source=cd.SOURCE, **tenors)
    monkeypatch.setattr(cd, "load_curve", lambda: {key:source})
    current = dict(data_asof=key, comparison=dict(tenors=tenors))
    session = Mock()
    session.get.return_value = Mock(status_code=200)
    session.get.return_value.json.return_value = {"cdcurve": current if mode != "not_live" else {}}
    if mode == "timeout":
        session.post.side_effect = requests.ConnectTimeout()
    else:
        vals = ["AAA","당일","5사 평균",*["3.4"]*5,"3.7" if mode == "changed" else "3.4"]
        xml = "".join(f"<val{i}>{v}</val{i}>" for i,v in enumerate(vals,1))
        session.post.return_value = Mock(status_code=429 if mode == "blocked" else 200,
            text=f"<message><BISComDspDatDTO>{xml}</BISComDspDatDTO></message>")
    if mode == "match":
        assert "KOFIA_DIRECT_MATCH" in compare(current, session)
    else:
        with pytest.raises((ValueError, RuntimeError)):
            compare(current, session)
    assert session.post.call_count == (0 if mode == "not_live" else 1)
