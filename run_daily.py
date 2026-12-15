"""하루 한 번(오전 10시 KST) 전체 갱신.

  python run_daily.py

순서: 시장금리 → KOFR 선물 → 한은 홈페이지 → 연합뉴스 RSS → 네이버 → 지표 일정·실제치 → 빌드 → AI 태깅·종합 → 빌드(확률 기록)
단계가 실패해도 다음 단계로 넘어간다. 전체 갱신 결과와 직전 값을 유지하는 개별 데이터원 상태를 따로 기록한다.
GitHub Actions(daily.yml)와 PC 예약 작업이 같은 스크립트를 쓴다.
"""
from __future__ import annotations

import subprocess
import sys
import time

STEPS = [
    ("시장금리(ECOS)", ["-m", "bokwatch.fetch_rates"]),
    ("KOFR 선물(KRX)", ["-m", "bokwatch.fetch_futures"]),
    ("CD 단기물(금투협)", ["-m", "bokwatch.fetch_cdcurve"]),
    ("한은 홈페이지", ["-m", "bokwatch.fetch_bok"]),
    ("연합뉴스 RSS", ["-m", "bokwatch.fetch_news"]),
    ("네이버 뉴스", ["-m", "bokwatch.fetch_naver"]),
    ("지표 일정·실제치", ["-m", "bokwatch.fetch_events"]),
    ("결정 예측 모형(실험)", ["-m", "bokwatch.decision_model", "--fetch"]),
    ("빌드", ["build.py"]),
    ("AI 태깅·종합", ["-m", "bokwatch.ai_judge"]),
    ("빌드·확률 기록", ["build.py", "--log"]),
]


def already_done_today() -> bool:
    """오늘 확률 기록 존재 여부만 확인한다. 모든 원천의 성공을 뜻하지 않는다."""
    import csv
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    log = Path(__file__).parent / "data" / "prob_log.csv"
    if not log.exists():
        return False
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    with open(log, encoding="utf-8") as f:
        return any(r["date"] == today and r["status"] == "산출" for r in csv.DictReader(f))


def report_skipped_sources() -> None:
    """Report retained evidence only. Never retry a source, load credentials or write a receipt."""
    import json
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    folder = Path(__file__).parent / "site" / "data"
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    try:
        cd = json.loads((folder / "status.json").read_bytes())["cdcurve"]
        update = json.loads((folder / "update.json").read_bytes())
        if cd.get("state") == "source_locked":
            reason = "금투협 CD 접근 제한 유지 · 이용 권한과 재개 조건 확인 필요"
        elif cd.get("ok") is False or "cdcurve" in update.get("failed_sources", []):
            reason = "금투협 CD 수집 실패 · 직전 상태 유지"
        elif (cd.get("ok") is not True or not cd["last_success"].startswith(today + "T")
              or cd["last_success"] != cd.get("last_attempt")
              or not update["last_attempt"].startswith(today + "T")):
            reason = "금투협 CD 당일 수집 미확인"
        elif update.get("state") != "ok" or update.get("ok") is not True or update.get("failed_steps") or update.get("failed_sources"):
            reason = "직전 전체 갱신 실패 또는 부분 갱신 · 원천 상태 확인 필요"
        else:
            return
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        reason = "금투협 CD 당일 수집 미확인"
    print(f"::warning title=BOK source check::{reason} · 이번 실행은 재수집하지 않음")


def main() -> int:
    import os
    # 예약 실행은 같은 날 두 번 이상 돌지 않는다(AI 비용·기록 보호). 수동 실행은 이 값을 주지 않으면 그대로 돈다.
    if os.environ.get("SKIP_IF_DONE_TODAY") == "1" and already_done_today():
        print("오늘 확률 산출 기록이 있어 전체 재실행 생략 · 신규 수집 없음")
        report_skipped_sources()
        return 0
    failed = []
    for label, args in STEPS:
        t = time.time()
        r = subprocess.run([sys.executable, *args])
        print(f"[{'성공' if r.returncode == 0 else '실패'}] {label} ({time.time() - t:.0f}초)", flush=True)
        if r.returncode != 0:
            failed.append(label)
    print("실패 단계: " + (", ".join(failed) if failed else "없음"))
    # 마지막 빌드가 실패하면 화면이 갱신되지 않으므로 그때만 오류로 끝낸다
    from bokwatch.common import record_update
    ok = "빌드·확률 기록" not in failed
    record_update(ok, failed)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
