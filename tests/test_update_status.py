"""Pipeline success, source retention, recovery, and real failure semantics."""
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import run_daily
from bokwatch import common


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "SITE_DATA", tmp_path)
    monkeypatch.setattr(common, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(common, "now_kst", lambda: datetime.fromisoformat("2026-12-07T16:00+09:00"))
    monkeypatch.delenv("SKIP_IF_DONE_TODAY", raising=False)
    return tmp_path


def test_recovery_clears_diagnostics_without_advancing_failed_success_time(state, monkeypatch):
    common.record_status("krx", True, "8 rows", data_asof="2026-12-04")
    first = common.read_json(common.STATUS)["krx"]["last_success"]
    monkeypatch.setattr(common, "now_kst", lambda: datetime.fromisoformat("2026-12-07T16:01+09:00"))
    common.record_status("krx", False, "empty", reason="empty_response", retained_rows=8, data_asof="2026-12-04")
    failed = common.read_json(common.STATUS)["krx"]
    assert failed["last_success"] == first
    common.record_status("krx", True, "8 rows", state="ok", data_asof="2026-12-04")
    recovered = common.read_json(common.STATUS)["krx"]
    assert recovered["ok"] is True
    assert recovered["last_success"] == "2026-12-07T16:01+09:00"
    assert recovered["last_failure"] == failed["last_attempt"]
    assert recovered["data_asof"] == "2026-12-04"
    assert "reason" not in recovered and "retained_rows" not in recovered


@pytest.mark.parametrize("source_ok,build_ok,expected", [(True, True, "ok"), (False, True, "partial"), (True, False, "failed")])
def test_pipeline_result_separates_source_and_final_build(state, monkeypatch, source_ok, build_ok, expected):
    common.record_status("krx", source_ok, "source result")
    monkeypatch.setattr(run_daily, "STEPS", [("KOFR 선물(KRX)", []), ("빌드·확률 기록", [])])
    results = iter([0 if source_ok else 1, 0 if build_ok else 1])
    monkeypatch.setattr(run_daily.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=next(results)))
    common.record_update(True)
    previous = common.read_json(state / "update.json")["last_success"]
    monkeypatch.setattr(common, "now_kst", lambda: datetime.fromisoformat("2026-12-07T16:01+09:00"))
    assert run_daily.main() == (0 if build_ok else 1)
    update = common.read_json(state / "update.json")
    assert update["state"] == expected
    assert update["last_success"] == ("2026-12-07T16:01+09:00" if build_ok else previous)
    assert update["failed_sources"] == ([] if source_ok else ["krx"])


def test_same_day_skip_does_not_erase_failed_update(state, monkeypatch):
    common.record_update(False, ["빌드·확률 기록"])
    before = (state / "update.json").read_bytes()
    monkeypatch.setenv("SKIP_IF_DONE_TODAY", "1")
    monkeypatch.setattr(run_daily, "already_done_today", lambda: True)
    assert run_daily.main() == 0
    assert (state / "update.json").read_bytes() == before


@pytest.mark.parametrize("source,expect", [
    ({"ok": False, "state": "error", "message": "secret"}, "금투협 CD 수집 실패"),
    ({"ok": False, "state": "source_locked"}, "접근 제한 유지"),
    ({"ok": True, "last_success": "2001-01-01T00:00+09:00"}, "당일 수집 미확인"),
    (None, "당일 수집 미확인"),
])
def test_skipped_schedule_warns_without_retry_or_writing(state, monkeypatch, capsys, source, expect):
    monkeypatch.setattr(run_daily, "__file__", str(state / "run_daily.py"))
    monkeypatch.setenv("SKIP_IF_DONE_TODAY", "1")
    monkeypatch.setattr(run_daily, "already_done_today", lambda: True)
    monkeypatch.setattr(run_daily.subprocess, "run", lambda *a, **k: pytest.fail("must not start any step"))
    data = state / "site/data"
    data.mkdir(parents=True)
    (data / "update.json").write_text('{"ok":true,"state":"partial"}')
    if source:
        (data / "status.json").write_text(json.dumps({"cdcurve": source}))
    before = {f.name: f.read_bytes() for f in data.iterdir()}
    assert run_daily.main() == 0
    output = capsys.readouterr().out
    assert "::warning" in output and expect in output and "secret" not in output
    assert before == {f.name: f.read_bytes() for f in data.iterdir()}


def test_verified_same_day_does_not_emit_source_warning(state, monkeypatch, capsys):
    monkeypatch.setattr(run_daily, "__file__", str(state / "run_daily.py"))
    data = state / "site/data"
    data.mkdir(parents=True)
    now = datetime.now(common.KST).isoformat(timespec="minutes")
    (data / "status.json").write_text(json.dumps({"cdcurve": dict(ok=True, last_success=now, last_attempt=now)}))
    (data / "update.json").write_text(json.dumps(dict(ok=True, state="ok", last_attempt=now)))
    run_daily.report_skipped_sources()
    assert capsys.readouterr().out == ""


def test_product_messages_for_success_retention_recovery_and_failure():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the shared browser presentation test")
    helper = Path(__file__).resolve().parents[1] / "site/update-status.js"
    script = """
const assert = require('node:assert/strict');
const s = require(process.argv[1]);
const built = new Date().toISOString();
const old = {ok:false, last_attempt:'2026-12-07T10:00+09:00', last_success:'2026-12-06T18:46+09:00',
  reason:'empty_response', data_asof:'2026-12-04', retained_rows:8, message:'Internal traceback secret'};
let v = s.summarize({krx:old}, {ok:true, last_success:built}, built);
assert.equal(v.label, '갱신 완료 · 일부 자료 보류');
assert.equal(v.alerts[0].bad, false);
assert.match(v.alerts[0].text, /2026-12-04 기준 기존 8개 계약/);
assert.match(v.alerts[0].text, /2026-12-06 18:46/);
assert.doesNotMatch(v.alerts[0].text, /Internal|traceback|secret|전체 갱신 실패/);
v = s.summarize({krx:{...old, ok:true}}, {ok:true}, built);
assert.equal(v.label, '갱신 완료'); assert.equal(v.alerts.length,0);
v = s.summarize({krx:{...old,last_success:'2026-12-07T11:00+09:00'}}, {ok:true}, built);
assert.equal(v.alerts.length,0);
v = s.summarize({krx:{...old,ok:true,last_success:'2026-12-07T11:00+09:00'}},
  {ok:true,state:'partial',last_attempt:'2026-12-07T10:00+09:00',failed_steps:['KOFR 선물(KRX)']}, built);
assert.equal(v.alerts.length,0); assert.equal(v.label,'갱신 완료');
v = s.summarize({}, {ok:false,last_attempt:built,last_success:'2026-12-06T18:46+09:00'}, built);
assert.equal(v.failed,true); assert.equal(v.alerts[0].bad,true);
assert.match(v.alerts[0].text,/전체 갱신 실패/);
v = s.summarize({}, null, '2020-01-01T00:00+09:00');
assert.match(v.alerts[0].text,/정기 갱신 지연/);
console.log('presentation cases passed');
"""
    result = subprocess.run([node, "-e", script, str(helper)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
