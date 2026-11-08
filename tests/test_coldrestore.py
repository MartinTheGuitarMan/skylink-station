"""Cold restore: in-memory sink, no InfluxDB, no real Cold volume."""
import math
import re
import subprocess
from pathlib import Path

import pytest

from skylink import coldexport as ce
from skylink import coldrestore as cr
from test_coldexport import Fake, env, do  # noqa: F401  (fixtures and the fake export source)

ROOT = Path(__file__).resolve().parents[1]


class MemSink:
    """Parses the line protocol it is given, answers counts/stats like the real one. `corrupt` perturbs one value."""
    def __init__(self, corrupt=False, lose=0):
        self.b: dict[str, list] = {}
        self.corrupt, self.lose = corrupt, lose

    def write(self, bucket, lines):
        for ln in lines:
            m = re.match(r"sensor,run=(\S+),stream=(\S+) (\S+) (\d+)$", ln)
            fields = {k: float(v) for k, v in (kv.split("=") for kv in m.group(3).split(","))}
            self.b.setdefault(bucket, []).append((m.group(1), m.group(2), int(m.group(4)), fields))

    def _rows(self, bucket, run):
        rows = [r for r in self.b.get(bucket, []) if r[0] == run]
        return rows[self.lose:] if self.lose else rows

    def counts(self, bucket, run):
        out = {}
        for _, s, _, _ in self._rows(bucket, run):
            out[s] = out.get(s, 0) + 1
        return out

    def stats(self, bucket, run):
        acc = {}
        for i, (_, s, _, f) in enumerate(self._rows(bucket, run)):
            for k, v in f.items():
                v = v + 1.0 if self.corrupt and i == 0 else v
                e = acc.setdefault((s, k), [0, 0.0, math.inf, -math.inf])
                e[0] += 1; e[1] += v; e[2] = min(e[2], v); e[3] = max(e[3], v)
        return {k: tuple(v) for k, v in acc.items()}


def exported(env):
    do(Fake(), env)
    return env[0], env[1]


def test_roundtrip(env):
    cold, runs = exported(env)
    sink = MemSink()
    r = cr.restore_run(sink, "dev-1", "scratch", cold, runs, require_mount=False)
    assert r["points"] == {"a": 2500, "b": 1000}
    assert sink.counts("scratch", "dev-1") == {"a": 2500, "b": 1000}
    assert sorted(sink.stats("scratch", "dev-1")) == [("a", "value"), ("b", "aux"), ("b", "value")]


def test_existing_run_in_target_is_refused_and_nothing_written(env):
    cold, runs = exported(env)
    sink = MemSink()
    sink.write("raw", ["sensor,run=dev-1,stream=a value=1.0 5"])
    with pytest.raises(cr.RestoreError, match="already holds"):
        cr.restore_run(sink, "dev-1", "raw", cold, runs, require_mount=False)
    assert len(sink.b["raw"]) == 1


def test_other_run_in_target_is_fine(env):
    cold, runs = exported(env)
    sink = MemSink()
    sink.write("raw", ["sensor,run=dev-2,stream=a value=1.0 5"])
    cr.restore_run(sink, "dev-1", "raw", cold, runs, require_mount=False)


def test_corrupt_export_is_refused_before_any_write(env):
    cold, runs = exported(env)
    f = cold / "skylink" / "dev-1" / "a.parquet"
    f.write_bytes(f.read_bytes()[:-9] + b"corruption")
    sink = MemSink()
    with pytest.raises(ce.ExportError):
        cr.restore_run(sink, "dev-1", "scratch", cold, runs, require_mount=False)
    assert not sink.b


def test_missing_volume(env, tmp_path):
    with pytest.raises(ce.ExportError, match="not mounted"):
        cr.restore_run(MemSink(), "dev-1", "scratch", tmp_path / "Cold", env[1])   # real mount check on


def test_no_export(env):
    with pytest.raises(ce.ExportError):
        cr.restore_run(MemSink(), "dev-1", "scratch", env[0], env[1], require_mount=False)


def test_count_mismatch_after_write(env):
    cold, runs = exported(env)
    with pytest.raises(cr.RestoreError, match="restored"):
        cr.restore_run(MemSink(lose=1), "dev-1", "scratch", cold, runs, require_mount=False)


def test_value_mismatch_after_write(env):
    cold, runs = exported(env)
    with pytest.raises(cr.RestoreError, match="restored"):
        cr.restore_run(MemSink(corrupt=True), "dev-1", "scratch", cold, runs, require_mount=False)


def test_lines_round_trip_floats_exactly(env):
    cold, runs = exported(env)
    ls = list(cr._lines("dev-1", "b", cold / "skylink" / "dev-1" / "b.parquet", ["aux", "value"]))
    assert ls[1].startswith("sensor,run=dev-1,stream=b aux=1.0,value=0.5 ")


def test_script_refusals(tmp_path):
    r = subprocess.run([str(ROOT / "scripts/cold-restore.sh"), "dev-1"], capture_output=True, text=True)
    assert r.returncode == 2
    r = subprocess.run([str(ROOT / "scripts/cold-restore.sh"), "dev-1", "scratch"], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "COLD_ROOT": str(tmp_path / "nope")})
    assert r.returncode == 1 and "not mounted" in r.stderr
