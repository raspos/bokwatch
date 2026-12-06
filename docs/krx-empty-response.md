# KRX empty-response investigation, 2026-12-07 KST

The retained KOFR futures observations are current through the last observed
trading session, Friday 2026-12-04. Monday 2026-12-07 at 01:00 is not a completed
trading session. A page rebuild on Monday must not change the observation date.

## Evidence

The same approved API and key file were used, without changing authentication,
request headers, product selection, or retrying the whole pipeline. The request
is `GET https://data-dbg.krx.co.kr/svc/apis/drv/fut_bydd_trd` with
`basDd=YYYYMMDD` and the `AUTH_KEY` header. This matches the
[official request example and output fields](https://openapi.krx.co.kr/contents/OPP/USES/service/OPPUSES005_S2.cmd?BO_ID=ilaVYOabbaicHbKTsqga).
`BAS_DD`, `PROD_NM`, `ISU_NM`, `SETL_PRC`, `ACC_TRDVOL`, and
`ACC_OPNINT_QTY` still match the parser. The sample service URL in the docs is
separate from the approved production `/svc/apis/` URL; no sample key was used.

| Requested session | Raw response | KOFR result | Interpretation |
|---|---|---|---|
| 2026-12-03 Thursday | HTTP 200, `OutBlock_1` list with 385 rows; all `BAS_DD=20261203` | 11 product rows, 8 outright contracts after excluding spreads | Key, endpoint, date parameter, product filter, and schema work |
| 2026-12-04 Friday | HTTP 200, `{"OutBlock_1": []}` in the failed collection and targeted/raw checks | No rows before product filtering | Previously populated session is unavailable from the source; not a parser discarding contracts |
| 2026-12-05 Saturday | HTTP 200, `{"OutBlock_1": []}` | No rows | Expected non-trading control |

The follow-up made only two new API requests, for December 3 and December 5,
at 01:10 KST, with no retries. It reused the already captured December 4
failure instead of repeating the same unsuccessful request. No collection,
AI run, authentication change, unofficial price, or date substitution was used.

December 4's eight contracts were first added by automated commit `3aac294`
on December 5. The December 6 GitHub daily run
[47617580010](https://github.com/raspos/bokwatch/actions/runs/47617580010)
reported 56 received rows and latest December 4 at 15:22 KST. The local run
again reported 56 rows and latest December 4 at 18:46 KST. Its last successful
source status is `2026-12-06T18:46+09:00`. The existing code re-requested and
replaced that day's rows, so this was not merely a stored date carried forward.

The retained contract months are 2026-12 and 2027-01/02/03/04/05/06/09.
The December contract has observed volume 50 and open interest 391. These
are existing verified observations, not generated replacements. All eight rows
remain identical in the published data commit `12afacb`.

This rules out a normal holiday explanation for the missing December 4 data,
a general authentication failure, and an output-schema/product-filter mismatch
for the current response. It establishes a session-specific upstream empty
response. It does not establish the provider's internal cause, an exact
recovery time, or a permanent outage. The public service pages did not identify
a specific December 4 incident. Do not describe it as fixed or clear its error.

## Installed protection versus PR changes

The installed `~/.bokwatch-task/run_task.py` checks observation keys before
publication. It stops if any existing KRX date/contract disappears. Git HEAD
and the published data stay intact; partial local files remain for inspection.
The next launch refuses such a dirty clone rather than resetting it. This
prevents publication of lost data, but does not repair the collector itself.

PR #1 additionally makes `bokwatch.fetch_futures` retain known observations on
an empty response and record source failure. It also rejects missing or invalid
`OutBlock_1` schemas as errors without retrying them; they cannot be treated as
empty holiday responses. A new, previously unseen empty date alone still cannot
prove either a holiday or freshness. No exchange holiday calendar is inferred
from an empty list.

Until the PR is merged, main and the dedicated operating clone still have the
old collector. If the same source anomaly recurs in a future full run, the local
publication guard stops the push and leaves partial files requiring review.
Other runners on main do not have this local guard. The same-day 08:00 PC task
skips duplicate collection because today's record already exists, so it will
retain the visible KRX failure and return 1 rather than silently clearing it.
No approval or merge was performed during this investigation.
