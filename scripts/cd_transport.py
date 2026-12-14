"""Manual connectivity evidence only. Never post data, retry or publish rates."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import ssl
import time

HOST = "www.kofiabond.or.kr"


def eligible(status, daily, checks, run_id, now):
    # Only a recorded transport timeout qualifies. No requests for blocked,
    # unauthenticated, current, unclassified or already diagnosed sources.
    if (status.get("ok") is not False or status.get("state") != "error"
            or status.get("reason") != "connection"
            or "ConnectTimeout" not in status.get("message", "")
            or status.get("last_failure") != status.get("last_attempt")):
        return False
    failed = datetime.fromisoformat(status["last_failure"])
    if failed.tzinfo is None or now - failed < timedelta(hours=1):
        return False
    if not daily or not any(str(r["id"]) == run_id for r in checks):
        return False
    for r in daily + checks:
        if str(r["id"]) == run_id:
            continue
        if r["status"] != "completed" or datetime.fromisoformat(r["created_at"]) >= failed:
            return False
    return True


def check():
    start = time.monotonic()
    phase = "DNS"
    try:
        address = socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)[0]
        context = ssl.create_default_context()
        phase = "TCP"
        with socket.socket(*address[:3]) as conn:
            conn.settimeout(8)
            conn.connect(address[4])
            phase = "TLS"
            with context.wrap_socket(conn, server_hostname=HOST):
                return "TLS verified, no HTTP request", True
    except (OSError, IndexError) as exc:
        return f"{phase} {type(exc).__name__} after {time.monotonic() - start:.1f}s", False


if __name__ == "__main__":
    temp = Path(os.environ["RUNNER_TEMP"])
    status = json.loads(Path("site/data/status.json").read_text())["cdcurve"]
    load = lambda name: json.loads((temp / name).read_text())["workflow_runs"]
    if eligible(status, load("daily.json"), load("checks.json"),
                os.environ["GITHUB_RUN_ID"], datetime.now(timezone.utc)):
        message, success = check()
    else:
        message, success = "Skipped by source or duplicate checks. No connection.", False
    print(message)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(message, file=summary)
    raise SystemExit(0 if success else 1)
