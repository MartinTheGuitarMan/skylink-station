import os, subprocess, textwrap
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "cold-nightly.sh"


def setup(tmp: Path, runs, exported=(), fc=()):
    for r in runs:
        (tmp / "runs" / r).mkdir(parents=True)
        (tmp / "runs" / r / "summary.json").write_text("{}")
    for r in exported:
        (tmp / "cold" / "skylink" / r).mkdir(parents=True)
        (tmp / "cold" / "skylink" / r / "manifest.json").write_text("{}")
    for r in fc:
        (tmp / "cold" / "skylink-forecasts" / r).mkdir(parents=True)
    (tmp / "cold").mkdir(exist_ok=True)
    stub = tmp / "stub.sh"
    stub.write_text(textwrap.dedent(f'''#!/bin/bash
        echo "$@" >> {tmp}/calls.txt
        [ -n "${{STUB_FAIL:-}}" ] && exit 1
        if [ "$1" = --forecasts ]; then mkdir -p {tmp}/cold/skylink-forecasts/$2; else mkdir -p {tmp}/cold/skylink/$1; echo {{}} > {tmp}/cold/skylink/$1/manifest.json; fi
        '''))
    stub.chmod(0o755)
    return stub


def run(tmp, stub, **env):
    e = dict(os.environ, COLD_ROOT=str(tmp / "cold"), RUNS_DIR=str(tmp / "runs"), STOP_FILE=str(tmp / "stop"), COLD_EXPORT_CMD=str(stub),
             NIGHT_ANYTIME="1", SKIP_MOUNT_CHECK="1", SKIP_WEEKLY="1", HOME=str(tmp), **env)
    return subprocess.run(["bash", str(SCRIPT)], cwd=SCRIPT.parents[1], env=e, capture_output=True, text=True)


def calls(tmp):
    f = tmp / "calls.txt"
    return f.read_text().split("\n")[:-1] if f.exists() else []


def status(tmp):
    return (tmp / "runs" / "cold-nightly-status.txt").read_text()


def test_exports_next_missing_raw_run_only_one(tmp_path):
    stub = setup(tmp_path, ["a", "b", "c"], exported=["a"])
    assert run(tmp_path, stub).returncode == 0
    assert calls(tmp_path) == ["b"]
    assert "exported raw of b" in status(tmp_path) and "NO SECOND COPY" in status(tmp_path)


def test_forecasts_when_raw_is_done(tmp_path):
    stub = setup(tmp_path, ["a"], exported=["a"])
    run(tmp_path, stub)
    assert calls(tmp_path) == ["--forecasts a"]


def test_locked_runs_wait_for_owner(tmp_path):
    stub = setup(tmp_path, ["locked-102"])
    run(tmp_path, stub)
    assert calls(tmp_path) == [] and "waiting (locked): locked-102" in status(tmp_path)
    run(tmp_path, stub, COLD_ALLOW_LOCKED="1")
    assert calls(tmp_path) == ["locked-102 --allow-locked"]


def test_failure_writes_stop_file_and_blocks_next_night(tmp_path):
    stub = setup(tmp_path, ["a"])
    assert run(tmp_path, stub, STUB_FAIL="1").returncode == 1
    assert (tmp_path / "stop").exists() and "FAILED" in status(tmp_path)
    n = len(calls(tmp_path))
    assert run(tmp_path, stub).returncode == 0 and len(calls(tmp_path)) == n and "stopped" in status(tmp_path)


def test_outside_night_window_does_nothing(tmp_path):
    stub = setup(tmp_path, ["a"])
    e = dict(os.environ, COLD_ROOT=str(tmp_path / "cold"), RUNS_DIR=str(tmp_path / "runs"), STOP_FILE=str(tmp_path / "stop"),
             COLD_EXPORT_CMD=str(stub), SKIP_MOUNT_CHECK="1", COLD_HOUR="14", HOME=str(tmp_path))
    e.pop("NIGHT_ANYTIME", None)
    r = subprocess.run(["bash", str(SCRIPT)], cwd=SCRIPT.parents[1], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and calls(tmp_path) == []


def test_dry_run_changes_nothing(tmp_path):
    stub = setup(tmp_path, ["a"])
    e = dict(os.environ, COLD_ROOT=str(tmp_path / "cold"), RUNS_DIR=str(tmp_path / "runs"), STOP_FILE=str(tmp_path / "stop"),
             COLD_EXPORT_CMD=str(stub), NIGHT_ANYTIME="1", SKIP_MOUNT_CHECK="1", HOME=str(tmp_path))
    subprocess.run(["bash", str(SCRIPT), "--dry-run"], cwd=SCRIPT.parents[1], env=e, capture_output=True, text=True)
    assert calls(tmp_path) == [] and "dry run: would export raw of a" in status(tmp_path)
