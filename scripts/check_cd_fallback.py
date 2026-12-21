"""Manually verify one local CD recovery from the daily runner. Never write observations."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import requests

from bokwatch import fetch_cdcurve as cd


def eligible(prior, current, daily, checks, recovery, run_id, now):
    if not (prior.get("ok") is False and prior.get("state") == "error"
            and prior.get("reason") == "connection" and "ConnectTimeout" in prior.get("message", "")
            and prior.get("last_failure") == prior.get("last_attempt") == current.get("last_failure")
            and current.get("ok") is True and current.get("state") == "updated"
            and "run_id" in current and current["run_id"] is None
            and current.get("last_success") == current.get("last_attempt")
            and current["data_asof"] > prior["data_asof"]):
        return False
    failure = datetime.fromisoformat(prior["last_failure"])
    success = datetime.fromisoformat(current["last_success"])
    if not (failure < success and timedelta(hours=1) <= now - success <= timedelta(hours=24)):
        return False
    if not any(str(r["id"]) == run_id for r in checks):
        return False
    if not any(str(r["id"]) == str(prior["run_id"]) for r in daily):
        return False
    for r in checks + daily:
        if str(r["id"]) == run_id:
            continue
        if r["status"] != "completed":
            return False
        if datetime.fromisoformat(r["created_at"]) >= failure:
            # A completed scheduled no-op on the exact recovery commit is safe.
            if (r in checks or r["event"] != "schedule" or r["head_sha"] != recovery
                    or r["conclusion"] != "success" or datetime.fromisoformat(r["created_at"]) <= success):
                return False
    return True


def compare(current, session):
    rows = cd.load_curve()
    key = current["data_asof"]
    expected = rows[key]
    if key != max(rows) or current["comparison"]["tenors"] != {k: expected[k] for k in cd.TENORS}:
        raise ValueError("CD observation and local release differ")
    response = session.get("https://bok.databrew.co.kr/data/status.json", timeout=15, allow_redirects=False)
    if response.status_code != 200 or response.json()["cdcurve"] != current:
        raise ValueError("Live recovery status not confirmed")
    row = cd.fetch_day(date.fromisoformat(key), session, retry=False)
    if not row or row != expected:
        raise ValueError("KOFIA observation missing or changed")
    return f"KOFIA_DIRECT_MATCH {key} tenors=6 m3={row['m3']} read-only"


def main():
    temp = Path(os.environ["RUNNER_TEMP"])
    current = json.loads(Path("site/data/status.json").read_bytes())["cdcurve"]
    prior = json.loads((temp / "previous.json").read_bytes())["cdcurve"]
    daily = json.loads((temp / "daily.json").read_bytes())["workflow_runs"]
    checks = json.loads((temp / "checks.json").read_bytes())["workflow_runs"]
    recovery = (temp / "recovery.txt").read_text().strip()
    if not eligible(prior, current, daily, checks, recovery, os.environ["GITHUB_RUN_ID"],
                    datetime.now(timezone.utc)):
        raise SystemExit("Not eligible or already checked. No request.")
    with requests.Session() as session:
        verdict = compare(current, session)
    print(verdict)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(verdict, file=summary)


if __name__ == "__main__":
    main()
