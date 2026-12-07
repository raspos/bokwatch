# Dedicated Windows daily task

The PC's `BOKWATCH-daily` task runs at 08:00 KST from a dedicated clone,
separate from the OneDrive development checkout. Its deployed entry point is
`%USERPROFILE%\.bokwatch-task\run_task.py` (a copy of `scripts/windows_task.py`).
The repository's older `scripts/local_daily.ps1` is a separate launcher.

Before replacing an installed runner or settings, back up those files, the
clone's `.git/config`, current logs, and the scheduled task XML. Preserve any
uncommitted data and local commits; never reset the clone to discard them.
The runner deliberately refuses a dirty clone and preserves conflicting commits
for review. After inspecting and committing pending data, rerunning will rebase
and push those commits even if today's collection is skipped.

Create `settings.json` beside the installed runner (no API keys in this file):

```json
{
  "env_file": "C:/path/to/existing/project/.env",
  "collection_timeout_seconds": 2400
}
```

Use Python 3.12's `pythonw.exe` with the installed `run_task.py` as argument
and `.bokwatch-task` as the working directory. Set the scheduler's instance
policy to `IgnoreNew`, and its execution limit to at least 50 minutes, allowing
the 40 minute collection budget plus Git operations and orderly cleanup.
Use task priority 6 (normal); the previous task used priority 7 and its live
Python process ran at `BelowNormal` priority.
The runner also holds an OS file lock, so manual invocations cannot overlap.
All subprocesses run without console windows. Keep the existing daily trigger
and account; running while the PC sleeps still depends on the scheduler's wake
settings and whether the machine is available.

Existing valid Git identity is preserved. If absent, the runner configures only
this clone with the same `bokwatch-bot` identity used in `daily.yml`, and checks
it before collecting. Global Git settings are never changed.

The full pipeline runs once per KST date using `SKIP_IF_DONE_TODAY=1`.
A previous source error does not trigger duplicate AI runs. Source failures
remain in `site/data/status.json`, with the last normal and failed attempt times.
`site/data/update.json` records the pipeline result separately: a completed build
with a held source is `partial`, not a failed publication, and the PC task returns
zero after a successful push. A timeout, failed final build, retained overall
failure, or failed Git operation still produces a nonzero task result. A timeout or failed final build keeps
partial files for inspection and does not publish them. On Windows, timeout
cleanup kills the collector's process tree, including its current child process.
Publication also stops if the collection removes existing KRX observation keys.
The KRX collector preserves a known trading day's prices on an empty response
and marks the source as failed, instead of replacing those observations with zero rows.
An unseen empty weekday is unconfirmed availability, not proof of a holiday or
successful collection. Older empty dates followed by received newer observations
do not on their own imply a current hold. The public header distinguishes
`갱신 완료`, `갱신 완료 · 일부 자료 보류`, and `전체 갱신 실패`; held sources show
the observation date, retained contracts, and last normal collection time without
internal exception text. A failed push cannot update a static website, so a
50-hour overdue warning also remains visible from its last published completion.
`log.txt` records stages and exit status; `run_daily.out` contains current full
output, and earlier output is archived under `history/`.

Data commits push to `main` and use the existing `_deploy.yml` workflow.
`[skip kv provisioning]` in the commit message prevents creating new KV
infrastructure while retaining the existing binding and Pages deployment.
Verify the deployment run and production JSON after publishing. Do not treat
a successful Git push as proof of deployment or advance a market observation's
date just because the page was rebuilt.
