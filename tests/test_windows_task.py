"""Recovery guarantees for the dedicated PC runner; no network or collection."""
import json
import os
import subprocess

import pytest

from scripts import windows_task as task


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setattr(task, "HOME", tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global-config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(remote)], check=True, capture_output=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "clone", str(remote), str(repo)], check=True, capture_output=True)
    (repo / "data").mkdir()
    (repo / "site/data").mkdir(parents=True)
    (repo / "data/rates.csv").write_text("old\n", encoding="utf-8")
    (repo / "site/data/status.json").write_text("{}", encoding="utf-8")
    task.ensure_identity(repo)
    task.git(repo, "add", "data", "site")
    task.git(repo, "commit", "-m", "initial")
    task.git(repo, "push", "origin", "main")
    return repo, remote


def test_identity_uses_existing_automation_identity_and_keeps_valid_local_setting(repos):
    repo, _ = repos
    assert task.git(repo, "config", "--local", "user.email").stdout.strip() == task.BOT_EMAIL
    task.git(repo, "config", "--local", "user.name", "Existing automation")
    task.git(repo, "config", "--local", "user.email", "existing@example.test")
    task.ensure_identity(repo)
    assert task.git(repo, "config", "--local", "user.email").stdout.strip() == "existing@example.test"


def test_dirty_repository_is_never_reset(repos):
    repo, _ = repos
    path = repo / "data/rates.csv"
    path.write_text("unpublished\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="미게시 변경 보존"):
        task.sync_repo(repo)
    assert path.read_text(encoding="utf-8") == "unpublished\n"


def test_skip_still_pushes_committed_pending_data(repos):
    repo, remote = repos
    (repo / "data/rates.csv").write_text("new\n", encoding="utf-8")
    task.git(repo, "add", "data/rates.csv")
    task.git(repo, "commit", "-m", "previous run never pushed")
    task.publish(repo)
    assert task.git(repo, "rev-parse", "HEAD").stdout == task.git(remote, "rev-parse", "main").stdout


def test_publication_rejects_deleted_krx_observations(repos):
    repo, remote = repos
    path = repo / "data/futures.csv"
    path.write_text("date,month,settle\n2026-12-04,2026-12,96.885\n", encoding="utf-8")
    task.git(repo, "add", "data/futures.csv")
    task.git(repo, "commit", "-m", "existing observations")
    path.write_text("date,month,settle\n", encoding="utf-8")
    remote_head = task.git(remote, "rev-parse", "main").stdout
    with pytest.raises(RuntimeError, match="기존 KRX 관측 1행 누락"):
        task.publish(repo)
    assert task.git(remote, "rev-parse", "main").stdout == remote_head
    assert path.read_text(encoding="utf-8") == "date,month,settle\n"


def test_conflicting_remote_keeps_local_commit_and_aborts_rebase(repos, tmp_path):
    repo, remote = repos
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(remote), str(other)], check=True, capture_output=True)
    task.ensure_identity(other)
    for worktree, value in ((repo, "local\n"), (other, "remote\n")):
        (worktree / "data/rates.csv").write_text(value, encoding="utf-8")
        task.git(worktree, "add", "data/rates.csv")
        task.git(worktree, "commit", "-m", value.strip())
    local_head = task.git(repo, "rev-parse", "HEAD").stdout
    task.git(other, "push", "origin", "main")
    with pytest.raises(RuntimeError, match="원격 조정 충돌"):
        task.sync_repo(repo)
    assert task.git(repo, "rev-parse", "HEAD").stdout == local_head
    assert (repo / "data/rates.csv").read_text(encoding="utf-8") == "local\n"
    assert not (repo / ".git/rebase-merge").exists()


def test_failure_does_not_publish_partial_output(repos, tmp_path, monkeypatch):
    repo, remote = repos
    env_file = tmp_path / "keys.env"
    env_file.touch()
    (tmp_path / "settings.json").write_text(json.dumps({"env_file": str(env_file)}), encoding="utf-8")
    head = task.git(remote, "rev-parse", "main").stdout

    def timeout(*args):
        (repo / "data/rates.csv").write_text("partial\n", encoding="utf-8")
        return 124

    monkeypatch.setattr(task, "run_collection", timeout)
    assert task.main() == 124
    assert task.git(remote, "rev-parse", "main").stdout == head
    assert (repo / "data/rates.csv").read_text(encoding="utf-8") == "partial\n"


def test_published_source_hold_is_not_a_failed_task(repos, tmp_path, monkeypatch):
    repo, remote = repos
    env_file = tmp_path / "keys.env"
    env_file.touch()
    (tmp_path / "settings.json").write_text(json.dumps({"env_file": str(env_file)}), encoding="utf-8")
    def collect(*args):
        (repo / "site/data/status.json").write_text(json.dumps({"krx": {"ok": False, "last_success": "2026-12-06T18:46+09:00"}}), encoding="utf-8")
        return 0
    monkeypatch.setattr(task, "run_collection", collect)
    assert task.main() == 0
    assert task.git(repo, "rev-parse", "HEAD").stdout == task.git(remote, "rev-parse", "main").stdout
    assert json.loads((repo / "site/data/status.json").read_text())["krx"]["ok"] is False


def test_lock_prevents_overlap_and_recovers_after_release(tmp_path):
    path = tmp_path / "run.lock"
    with task.execution_lock(path):
        with pytest.raises(OSError):
            with task.execution_lock(path):
                pytest.fail("second run acquired the same lock")
    with task.execution_lock(path):
        pass


@pytest.mark.skipif(os.name != "nt", reason="Windows scheduler process-tree cleanup")
def test_real_timeout_terminates_the_child_collector(tmp_path, monkeypatch):
    import ctypes
    monkeypatch.setattr(task, "HOME", tmp_path)
    (tmp_path / "run_daily.py").write_text(
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "Path('child.pid').write_text(str(child.pid))\n"
        "print('collector started', flush=True)\n"
        "time.sleep(60)\n", encoding="utf-8",
    )
    try:
        assert task.run_collection(tmp_path, dict(os.environ), 5) == 124
        pid = int((tmp_path / "child.pid").read_text())
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if handle:
            try:
                code = ctypes.c_ulong()
                assert kernel.GetExitCodeProcess(handle, ctypes.byref(code))
                assert code.value != 259  # STILL_ACTIVE
            finally:
                kernel.CloseHandle(handle)
    finally:
        pid_file = tmp_path / "child.pid"
        if pid_file.exists():
            subprocess.run(["taskkill", "/PID", pid_file.read_text(), "/T", "/F"], capture_output=True)
