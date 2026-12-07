"""Dedicated Windows scheduler runner, installed as ~/.bokwatch-task/run_task.py.

settings.json beside the installed runner must contain env_file (an existing .env
path). collection_timeout_seconds defaults to 2400, matching daily.yml's budget.
This file is installed explicitly; fetching main never replaces the local runner.
"""
from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

HOME = Path(__file__).resolve().parent
NOWINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BOT_NAME = "bokwatch-bot"
BOT_EMAIL = "bokwatch-bot@users.noreply.github.com"  # daily.yml's existing identity


def log(message: str) -> None:
    with (HOME / "log.txt").open("a", encoding="utf-8") as stream:
        stream.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")


@contextmanager
def execution_lock(path: Path):
    """OS releases the lock even if Task Scheduler terminates the runner."""
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, encoding="utf-8",
        errors="replace", timeout=180, creationflags=NOWINDOW,
    )
    if check and result.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])}: {result.stderr.strip()[-1200:]}")
    return result


def ensure_identity(repo: Path) -> None:
    name = git(repo, "config", "--get", "user.name", check=False).stdout.strip()
    email = git(repo, "config", "--get", "user.email", check=False).stdout.strip()
    if not (name and email):
        git(repo, "config", "--local", "user.name", BOT_NAME)
        git(repo, "config", "--local", "user.email", BOT_EMAIL)
        log("저장소 로컬 작성자: daily.yml의 bokwatch-bot 사용")
    git(repo, "var", "GIT_AUTHOR_IDENT")  # Fail before collecting, rather than at commit.


def sync_repo(repo: Path) -> None:
    if git(repo, "status", "--porcelain").stdout.strip():
        raise RuntimeError("미게시 변경 보존: 작업 트리가 깨끗하지 않아 중단. 변경 검토·커밋 후 재실행 필요")
    if git(repo, "branch", "--show-current").stdout.strip() != "main":
        raise RuntimeError("운영 복제본이 main이 아니므로 중단")
    git(repo, "fetch", "--quiet", "origin", "main")
    result = git(repo, "rebase", "origin/main", check=False)
    if result.returncode:
        git(repo, "rebase", "--abort", check=False)
        raise RuntimeError("원격 조정 충돌: 로컬 커밋을 보존하고 중단. 수동 검토 필요")


def run_collection(repo: Path, env: dict, timeout: int) -> int:
    output = HOME / "run_daily.out"
    if output.exists():
        history = HOME / "history"
        history.mkdir(exist_ok=True)
        output.replace(history / f"run_daily_{datetime.now():%Y%m%d_%H%M%S_%f}.out")
    python = str(Path(sys.executable).with_name("python.exe")) if os.name == "nt" else sys.executable
    with output.open("w", encoding="utf-8") as stream:
        proc = subprocess.Popen(
            [python, "-u", "run_daily.py"], cwd=repo, env=env,
            stdout=stream, stderr=subprocess.STDOUT, creationflags=NOWINDOW,
        )
        log(f"수집 시작(pid {proc.pid}, 제한 {timeout}초), 출력: {output}")
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # run_daily starts child collectors; killing only its parent leaves writers alive.
            if os.name == "nt":
                killed = subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, timeout=30, creationflags=NOWINDOW,
                )
                if killed.returncode and proc.poll() is None:
                    raise RuntimeError("시간 초과 프로세스 트리 종료 실패; 재실행 전에 프로세스 점검 필요")
            else:
                proc.kill()
            proc.wait(timeout=30)
            log(f"run_daily 시간 초과({timeout}초), 프로세스 트리 종료. 부분 결과는 커밋하지 않고 보존")
            code = 124
    lines = output.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines:
        if any(word in line for word in ("성공]", "실패", "건너뜀", "latest")):
            log("  " + line[:300])
    if code:
        log("마지막 출력: " + " | ".join(lines[-5:])[-1200:])
    return code


def publish(repo: Path) -> None:
    ensure_futures_history(repo)
    git(repo, "add", "-A", "--", "data", "site")
    changed = git(repo, "diff", "--cached", "--quiet", check=False).returncode
    if changed == 1:
        git(repo, "commit", "-m", f"daily(local): {datetime.now():%Y-%m-%d %H:%M} KST [skip kv provisioning]")
    elif changed:
        raise RuntimeError("스테이징 차이 확인 실패")
    # Also retries a prior committed but unpushed run, even when collection skipped.
    for attempt in range(3):
        sync_repo(repo)
        result = git(repo, "push", "origin", "HEAD:main", check=False)
        if result.returncode == 0:
            log("push 확인: " + git(repo, "rev-parse", "HEAD").stdout.strip())
            return
        if attempt == 2:
            raise RuntimeError(f"push 실패(로컬 커밋 보존): {result.stderr[-1000:]}")


def ensure_futures_history(repo: Path) -> None:
    """Block publication if a transient API response removed known contracts."""
    old = git(repo, "show", "HEAD:data/futures.csv", check=False)
    if old.returncode:
        return  # Not present in an older clone yet.
    previous = {(row["date"], row["month"]) for row in csv.DictReader(io.StringIO(old.stdout))}
    with (repo / "data/futures.csv").open(encoding="utf-8", newline="") as stream:
        current = {(row["date"], row["month"]) for row in csv.DictReader(stream)}
    missing = previous - current
    if missing:
        raise RuntimeError(f"기존 KRX 관측 {len(missing)}행 누락: 부분 결과를 보존하고 게시 중단")


def main() -> int:
    settings = json.loads((HOME / "settings.json").read_text(encoding="utf-8-sig"))
    env_file = Path(settings["env_file"])
    timeout = int(settings.get("collection_timeout_seconds", 2400))
    if not env_file.is_file() or timeout <= 0:
        raise RuntimeError("키 파일 또는 collection_timeout_seconds 설정 확인 필요")
    repo = HOME / "repo"
    if not (repo / ".git").exists():
        raise RuntimeError("전용 운영 복제본 repo/ 없음")
    with execution_lock(HOME / "run.lock"):
        log("시작")
        ensure_identity(repo)
        sync_repo(repo)
        env = dict(os.environ, BOKWATCH_ENV_FILE=str(env_file), PYTHONIOENCODING="utf-8",
                   PYTHONUTF8="1", SKIP_IF_DONE_TODAY="1")
        # Do not rerun every collector/AI merely because yesterday had a failed source.
        code = run_collection(repo, env, timeout)
        if code:
            log(f"수집 실패(코드 {code}): 변경을 보존하고 게시 중단")
            return code
        publish(repo)
        update_path = repo / "site/data/update.json"
        if update_path.exists() and json.loads(update_path.read_text(encoding="utf-8")).get("ok") is False:
            log("전체 갱신 실패 기록 유지: 운영 갱신 확인 필요")
            return 1
        status = json.loads((repo / "site/data/status.json").read_text(encoding="utf-8"))
        failed = [key for key, value in status.items() if value.get("ok") is False]
        if failed:
            log(f"게시 완료, 일부 자료 갱신 보류: {failed} (오류·마지막 정상 시각 유지)")
        # Source availability is reported in status.json, not as a failed publication.
        # Collection/build/timeout and Git failures still return a nonzero result.
        return 0


if __name__ == "__main__":
    try:
        rc = main()
        log(f"끝(코드 {rc})")
    except Exception as exc:
        log(f"오류: {type(exc).__name__}: {exc}")
        rc = 1
    sys.exit(rc)
