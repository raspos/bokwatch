from datetime import datetime, timezone
from unittest.mock import Mock
from scripts import cd_transport as diagnostic


def test_requires_old_timeout_with_no_collection_or_probe_since():
    now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    source = dict(ok=False, state="error", reason="connection", message="ConnectTimeout",
                  last_failure="2026-12-14T13:30:00+09:00", last_attempt="2026-12-14T13:30:00+09:00")
    previous = dict(id=1, status="completed", created_at="2026-12-14T04:10:00Z")
    current = dict(id=2, status="in_progress")
    check = lambda s=source, r=previous, earlier=(): diagnostic.eligible(s, [r], [current, *earlier], "2", now)
    assert check()
    assert not check(dict(source, state="source_locked"))
    assert not check(dict(source, message="HTTP 429"))
    assert not check(r=dict(previous, status="in_progress"))
    assert not check(earlier=[dict(previous, id=3, created_at="2026-12-14T06:00:00Z")])
    assert not check(dict(source, last_failure="2026-12-14T16:59:00+09:00", last_attempt="2026-12-14T16:59:00+09:00"))


def test_transport_timeout_never_retries_or_sends_http(monkeypatch):
    sock = Mock()
    sock.getaddrinfo.return_value = [(2, 1, 6, "", ("192.0.2.1", 443))]
    conn = Mock()
    conn.connect.side_effect = TimeoutError
    from contextlib import nullcontext
    sock.socket.return_value = nullcontext(conn)
    monkeypatch.setattr(diagnostic, "socket", sock)
    message, ok = diagnostic.check()
    assert not ok and message.startswith("TCP TimeoutError")
    conn.connect.assert_called_once()
    conn.send.assert_not_called()
