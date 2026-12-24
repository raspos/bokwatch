"""금융투자협회 채권정보센터 'CD시가평가수익률'(AAA, 평가사 5사 평균) → data/cd_curve.csv

  python -m bokwatch.fetch_cdcurve            # 최근 14일
  python -m bokwatch.fetch_cdcurve --full     # 5사 평균 공시 시작(2023-01-09)부터 전체 (영업일당 1회 호출)

만기 7일·15일·1개월·3개월·6개월·1년. 평가사가 당일 18시 이후 제공하므로 오전 갱신에서는 전 영업일 값까지 들어온다.
값은 협회 공시대로 소수 둘째 자리(버림)다. 날짜를 넣어 조회하면 그날('당일')과 직전 영업일('전일') 행이 오는데,
날짜를 분명히 하려고 '당일' 행만 저장한다. 휴일은 행이 없다.
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import xml.etree.ElementTree as ET
import re
import sys
import time
from datetime import date, timedelta

import requests

from .common import DATA, now_kst, record_status, read_json, STATUS

CSV_PATH = DATA / "cd_curve.csv"
TENORS = ["d7", "d15", "m1", "m3", "m6", "y1"]
FIELDS = ["date", *TENORS, "source"]
URL = "https://www.kofiabond.or.kr/proframeWeb/XMLSERVICES/"
FIRST = date(2023, 1, 9)
SOURCE = "금융투자협회 CD시가평가수익률 AAA 5사 평균"
BODY = """<?xml version="1.0" encoding="utf-8"?>
<message><proframeHeader><pfmAppName>BIS-KOFIABOND</pfmAppName><pfmSvcName>BISCDSrtPrcSrchSO</pfmSvcName>
<pfmFnName>listDay</pfmFnName></proframeHeader><systemHeader></systemHeader>
<BISComDspDatDTO><val21>{day}</val21><val22>A20000</val22><val1>A10002</val1><val2>A10003</val2>
<val3>A10004</val3><val4>A10005</val4><val5>A10006</val5></BISComDspDatDTO></message>"""


def parse_day(xml: str, day: str) -> dict | None:
    """Parse a response or a group of rows without the transport envelope."""
    if xml.lstrip().startswith("<BISComDspDatDTO>"):
        xml = "<message>" + xml + "</message>"
    return checked_day(xml, day)


def validate_row(row):
    if row["source"] != SOURCE or date.fromisoformat(row["date"]) < FIRST:
        raise ValueError("CD 원천·기준일 불일치")
    if not all(math.isfinite(float(row[t])) for t in TENORS):
        raise ValueError("CD 만기별 금리 누락")


def compare_ecos(row):
    """Record only matching dates. The 91-day indicator cannot supply a missing tenor."""
    result = {"tenors": {name: row[name] for name in TENORS}, "unit": "%",
              "source": SOURCE, "ecos91": None, "gap_bp": None}
    rates = CSV_PATH.with_name("rates.csv")
    if rates.exists():
        with rates.open(encoding="utf-8-sig", newline="") as f:
            values = [r["value"] for r in csv.DictReader(f)
                      if r.get("date") == row["date"] and r.get("id") == "cd91"
                      and r.get("source") == "ECOS 817Y002/010502000"]
        if len(values) == 1 and re.fullmatch(r"-?\d+(?:\.\d+)?", values[0] or ""):
            val = float(values[0])
            if math.isfinite(val):
                result.update(ecos91=val, gap_bp=round((row["m3"] - val) * 100, 4))
    return result


def checked_day(xml, day):
    if "<!DOCTYPE" in xml or len(xml) > 2_000_000:
        raise ValueError("CD 응답 형식 불일치")
    try:
        root = ET.fromstring(xml.strip())
    except ET.ParseError:
        raise RuntimeError("협회 응답 형식 불일치") from None
    # 실제 응답은 <root><message>…</message></root> 형태이고, 시험용 조각은 <message>만 있다
    if root.tag == "root":
        messages = root.findall("message")
        if len(messages) != 1 or (
                list(root.iter("BISComDspDatDTO")) != list(messages[0].iter("BISComDspDatDTO"))):
            raise RuntimeError("협회 응답 형식 불일치")
        root = messages[0]
    if root.tag != "message" or root.find(".//message") is not None:
        raise RuntimeError("협회 응답 형식 불일치")
    rows = []
    for block in root.iter("BISComDspDatDTO"):
        values = [(block.findtext(f"val{i}") or "").strip() for i in range(1, 10)]
        if values[:3] != ["AAA", "당일", "5사 평균"]:
            continue
        if any(len(block.findall(f"val{i}")) != 1 for i in range(1, 10)):
            raise ValueError("CD 필수 항목 누락 또는 중복")
        if not all(re.fullmatch(r"-?\d+(?:\.\d+)?", v) for v in values[3:]):
            raise ValueError("CD 6개 만기 수익률 불완전")
        row = dict(date=day, source=SOURCE, **dict(zip(TENORS, map(float, values[3:]))))
        validate_row(row)
        rows.append(row)
    if len(rows) > 1:
        raise ValueError("CD 5사 평균 중복")
    if not rows and any((x.findtext("val2") or "").strip() == "당일" for x in root.iter("BISComDspDatDTO")):
        raise ValueError("CD 당일 AAA 5사 평균 누락")
    return rows[0] if rows else None


class SourceHold(RuntimeError):
    pass


def fetch_day(day: date, session: requests.Session, *, retry: bool = True,
              cloud_recovery: bool = False) -> dict | None:
    # Dates share one endpoint. Never multiply an outage across the entire calendar.
    # After two cloud connect timeouts, give the next scheduled first request
    # the original connect budget (8 + 2 + 8 s) without a second request.
    # The normal path, manual diagnostics and read timeout are unchanged.
    attempts = 2 if retry and not cloud_recovery else 1
    connect_timeout = 18 if cloud_recovery and retry else 8
    for attempt in range(attempts):
        try:
            r = session.post(URL, data=BODY.format(day=day.strftime("%Y%m%d")).encode("utf-8"),
                             timeout=(connect_timeout, 30), allow_redirects=False,
                             headers={"Content-Type": "text/xml; charset=UTF-8", "User-Agent": "Mozilla/5.0",
                                      "Referer": "https://www.kofiabond.or.kr/"})
        except requests.exceptions.SSLError:
            raise RuntimeError("TLS 인증 실패") from None
        except (requests.Timeout, requests.ConnectionError) as e:
            if attempt + 1 == attempts:
                raise RuntimeError(type(e).__name__) from None
            time.sleep(2)
            continue
        if r.status_code != 200:
            if attempt + 1 < attempts and r.status_code in (502, 503, 504) and "Retry-After" not in r.headers:
                time.sleep(2)
                continue
            if r.status_code in (401, 403, 429):
                raise SourceHold(f"HTTP {r.status_code}")
            raise RuntimeError(f"HTTP {r.status_code}")
        r.encoding = "utf-8"
        return checked_day(r.text, day.isoformat())


def load_curve() -> dict[str, dict]:
    if not CSV_PATH.exists():
        return {}
    with open(CSV_PATH, encoding="utf-8") as f:
        rows = {}
        for row in csv.DictReader(f):
            validate_row(row)
            if row["date"] in rows:
                raise ValueError("CD 기준일 중복")
            rows[row["date"]] = {**row, **{t: float(row[t]) for t in TENORS}}
        return rows


def save(rows: dict[str, dict]) -> None:
    tmp = CSV_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for k in sorted(rows):
            validate_row(rows[k])
            w.writerow({x: rows[k][x] for x in FIELDS})
    tmp.replace(CSV_PATH)


def planned_days(start: date, through: date, rows, *, full: bool, recovering: bool):
    """Keep the normal revision window. After a timeout check missing dates first."""
    days = [start + timedelta(days=i) for i in range((through - start).days + 1)]
    days = [d for d in days if d.weekday() < 5]
    if full:
        return [d for d in days if d.isoformat() not in rows]
    if not recovering:
        return days
    # Missing weekdays may be holidays. If every response is empty, check one
    # published observation before accepting the source as healthy again.
    pending = [d for d in days if d.isoformat() not in rows]
    known = [d for d in days if d.isoformat() in rows]
    return pending + known[-1:]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--days", type=int, default=14)
    a = ap.parse_args()
    rows = load_curve()
    previous = (read_json(STATUS, {}) or {}).get("cdcurve", {})
    if previous.get("state") == "source_locked" and os.getenv("KOFIA_RESUME") != "1":
        print("CD source remains on hold pending operator confirmation", file=sys.stderr)
        return 1
    baseline = rows.copy()
    now = now_kst()
    today = now.date()
    # The association publishes its curve at 18:00 KST. No speculative same-day requests.
    through = today if now.hour >= 18 else today - timedelta(days=1)
    start = FIRST if a.full else today - timedelta(days=a.days)
    s = requests.Session()
    got, day = 0, start
    attempted = False
    try:
        recovering = (not a.full and previous.get("ok") is False
                      and previous.get("state") == "error" and previous.get("reason") == "connection")
        # A local repair confirms the observations only. The next scheduled
        # runner still has to establish its own connection. Preserve the normal
        # revision window and use the single connection budget on its first day.
        failed_runner = (recovering and bool(previous.get('run_id'))
                         and previous.get('last_failure') == previous.get('last_attempt')
                         and 'ConnectTimeout' in previous.get('message', ''))
        local_repair = (previous.get('ok') is True and previous.get('state') == 'updated'
                        and 'run_id' in previous and previous['run_id'] is None
                        and bool(previous.get('last_failure')) and bool(previous.get('last_success'))
                        and previous['last_success'] == previous.get('last_attempt'))
        retry_connection = (not a.full and os.getenv('GITHUB_ACTIONS') == 'true'
                            and os.getenv('SKIP_IF_DONE_TODAY') == '1'
                            and (failed_runner or local_repair))
        for day in planned_days(start, through, rows, full=a.full, recovering=recovering):
            if recovering and got and day.isoformat() in baseline:
                break
            r = fetch_day(day, s, cloud_recovery=retry_connection and not attempted)
            attempted = True
            if r:
                rows[r["date"]] = r
                got += 1
            elif day.isoformat() in rows:
                raise RuntimeError(f"{day} 기존 관측일의 수익률 확인 불가")
            time.sleep(0.15)
            if got and got % 100 == 0:
                save(rows)
                print(f"{day} 까지 {got}일", flush=True)
        if recovering and attempted and not got:
            raise RuntimeError("CD 연결 복구 후 유효한 수익률 미확인")
        if not rows:
            raise RuntimeError("확인할 수 있는 수익률 자료 없음")
        if got:
            save(rows)
        last = max(rows)
        if not attempted:
            print(f"NO_NEW_RELEASE: CD 조회 예정일 없음 · 기존 기준일 {last}")
            return 0
        changes = sum(1 for key in rows if rows[key] != baseline.get(key))
        record_status("cdcurve", True, f"{got}일 확인 · {changes}일 변경 · 최신 {last}",
                      data_asof=last, state="updated" if changes else "no_new_release",
                      comparison=compare_ecos(rows[last]), run_id=os.environ.get("GITHUB_RUN_ID"))
        print(f"CD 단기물 {got}일 확인, {changes}일 변경, 최신 {last}")
        return 0
    except Exception as e:
        if got:
            save(rows)
        record_status("cdcurve", False, f"{day} · {type(e).__name__}: {e} · {got}일 갱신 후 중지",
                      retained_rows=len(rows), reason="connection" if "Timeout" in str(e) or "ConnectionError" in str(e) else None,
                      data_asof=max(rows, default=None), state="source_locked" if isinstance(e, SourceHold) else "error",
                      comparison=compare_ecos(rows[max(rows)]) if rows else None, run_id=os.environ.get("GITHUB_RUN_ID"))
        print(f"실패: {e}", file=sys.stderr)
        return 1
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main())
