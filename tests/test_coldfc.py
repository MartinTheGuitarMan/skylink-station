"""Cold forecasts export and restore: fake InfluxDB, no real Cold volume."""
import json
import math
import os
import random
import re
import subprocess
from pathlib import Path

import pytest

from skylink import coldfc as cf
from skylink.coldexport import ExportError

ROOT = Path(__file__).resolve().parents[1]
H = 3_600_000_000
T0 = 1_700_000_000_000_000


def make_rows(run="dev-1", seed=1):
    """error: 2 streams x 2 models x 2 horizons x 3 hours (one old-style series without phase/rt); forecast: yhat; drift: few."""
    rnd = random.Random(seed)
    rows = {"error": [], "forecast": [], "drift": []}   # (stream, time, tags, field, value)
    for stream, n in (("temp", 400), ("wind", 150)):
        for model in ("m1", "m2"):
            for hz in ("5", "30"):
                tags = {"arm": "river", "horizon": hz, "kind": "", "model": model, "phase": "normal", "rt": "1"}
                if model == "m2" and stream == "wind":
                    tags["phase"] = tags["rt"] = ""          # run from before the phase and rt tags
                for i in range(n):
                    t = T0 + i * (3 * H // n)
                    y, yh = rnd.random() * 10, rnd.random() * 10
                    for fld, val in (("err", yh - y), ("abs_err", abs(yh - y)), ("y", y)):
                        rows["error"].append((stream, t, tags, fld, val))
                    rows["forecast"].append((stream, t, tags, "yhat", yh))
    rows["drift"].append(("temp", T0 + 5, {"arm": "river", "horizon": "0", "kind": "crash", "model": "m1", "phase": "", "rt": ""}, "v", 1.0))
    return rows


class Fake:
    def __init__(self, rows=None, drop_one=False, extra_col=False):
        self.rows = rows or make_rows()
        self.drop_one, self.extra_col = drop_one, extra_col

    def streams(self, run, meas):
        return sorted({r[0] for r in self.rows[meas]})

    def span_us(self, run, meas, stream):
        ts = [r[1] for r in self.rows[meas] if r[0] == stream]
        return (min(ts), max(ts)) if ts else None

    def chunks(self, run, meas, stream, a, b):
        rs = [r for r in self.rows[meas] if r[0] == stream and a <= r[1] < b]
        if self.drop_one and rs and meas == "error" and stream == "temp":
            rs = rs[1:]                                   # the export loses a row: the check against the source must notice
        if rs:
            yield cf.Chunk([r[1] for r in rs], {k: [r[2][k] for r in rs] for k in cf.TAGS}, [r[3] for r in rs], [r[4] for r in rs])

    def aggregates(self, bucket, run, meas):
        out = {}
        for s, t, tags, f, v in self.rows[meas]:                   # always the full source, whatever was exported
            k = (s,) + tuple(tags[c] for c in cf.TAGS) + (f,)
            n, sm, lo, hi = out.get(k, (0, 0.0, math.inf, -math.inf))
            out[k] = (n + 1, sm + v, min(lo, v), max(hi, v))
        return out


@pytest.fixture
def env(tmp_path):
    cold, runs = tmp_path / "Cold", tmp_path / "runs"
    cold.mkdir()
    (runs / "dev-1").mkdir(parents=True)
    (runs / "dev-1" / "summary.json").write_text(json.dumps({"run": "dev-1", "finished": True, "hash": "h", "emitted": {"a": 1}}))
    return cold, runs


def do(src, env, **kw):
    cold, runs = env
    return cf.export_run(src, "dev-1", cold, runs, require_mount=False, log=lambda *_: None, **kw)


def test_export_and_verify_round_trip(env):
    m = do(Fake(), env)
    d = env[0] / "skylink-forecasts" / "dev-1"
    assert (d / "manifest.json").exists() and (d / "SHA256SUMS").exists()
    assert set(m["files"]) == {"error-temp", "error-wind", "forecast-temp", "forecast-wind", "drift-temp"}
    assert m["files"]["error-temp"]["rows"] == 400 * 4 * 3
    assert cf.verify_dir(d, "dev-1")["run"] == "dev-1"
    assert not list((env[0] / "skylink-forecasts").glob(".partial-*"))
    assert subprocess.run(["shasum", "-a", "256", "-c", "SHA256SUMS"], cwd=d, capture_output=True).returncode == 0


def test_absent_tags_stay_empty_and_values_exact(env):
    do(Fake(), env)
    import pyarrow.parquet as pq
    t = pq.read_table(env[0] / "skylink-forecasts/dev-1/error-wind.parquet").to_pydict()
    assert "" in t["phase"] and "normal" in t["phase"]
    src = [r for r in make_rows()["error"] if r[0] == "wind" and r[3] == "y"]
    got = sorted(v for v, f in zip(t["value"], t["field"]) if f == "y")
    assert got == sorted(r[4] for r in src)


def test_export_that_lost_a_row_is_refused_and_leaves_nothing(env):
    with pytest.raises(ExportError, match="copy vs InfluxDB"):
        do(Fake(drop_one=True), env)
    assert not (env[0] / "skylink-forecasts" / "dev-1").exists()
    assert not list((env[0] / "skylink-forecasts").glob(".partial-*"))


def test_unexpected_tag_column_is_refused(env):
    class Odd(Fake):
        def chunks(self, run, meas, stream, a, b):
            for ch in super().chunks(run, meas, stream, a, b):
                ch.tags["surprise"] = ["x"] * len(ch.times_us)
                yield ch
    with pytest.raises(ExportError, match="tag columns"):
        do(Odd(), env)


def test_locked_needs_flag_and_unfinished_refused(env):
    cold, runs = env
    (runs / "locked-1").mkdir()
    (runs / "locked-1" / "summary.json").write_text(json.dumps({"finished": True, "emitted": {"a": 1}}))
    with pytest.raises(ExportError, match="locked"):
        cf.export_run(Fake(), "locked-1", cold, runs, require_mount=False)
    (runs / "dev-2").mkdir()
    (runs / "dev-2" / "summary.json").write_text(json.dumps({"finished": False, "emitted": {"a": 1}}))
    with pytest.raises(ExportError, match="not finished"):
        cf.export_run(Fake(), "dev-2", cold, runs, require_mount=False)


def test_existing_export_not_overwritten_and_unmounted_refused(env):
    do(Fake(), env)
    with pytest.raises(ExportError, match="already exported"):
        do(Fake(), env)
    with pytest.raises(ExportError, match="not mounted"):
        cf.export_run(Fake(), "dev-1", env[0], env[1], require_mount=True)


@pytest.mark.parametrize("victim", ["error-temp.parquet", "manifest.json"])
def test_corruption_is_caught_by_verify(env, victim):
    do(Fake(), env)
    d = env[0] / "skylink-forecasts" / "dev-1"
    with open(d / victim, "r+b") as f:
        f.seek(40)
        b = f.read(1)
        f.seek(40)
        f.write(bytes([b[0] ^ 0xFF]))
    with pytest.raises(ExportError):
        cf.verify_dir(d, "dev-1")


def test_wrong_manifest_aggregate_is_caught_even_with_matching_checksums(env):
    do(Fake(), env)
    d = env[0] / "skylink-forecasts" / "dev-1"
    m = json.loads((d / "manifest.json").read_text())
    m["files"]["error-temp"]["aggregates"][0]["sum"] += 1.0
    (d / "manifest.json").write_text(json.dumps(m))
    sums = "".join(f"{cf.sha256_file(d / n)}  {n}\n" for n in sorted(f["file"] for f in m["files"].values()) + ["manifest.json"])
    (d / "SHA256SUMS").write_text(sums)
    with pytest.raises(ExportError, match="file vs manifest"):
        cf.verify_dir(d, "dev-1")


class MemSink:
    """Parses the line protocol it receives. `corrupt` perturbs one value."""
    def __init__(self, corrupt=False, preload=None):
        self.b: dict[str, list] = {} if preload is None else preload
        self.corrupt = corrupt

    def write(self, bucket, lines):
        for ln in lines:
            m = re.match(r"(\w+),(\S+) (\w+)=(\S+) (\d+)$", ln)
            meas, tagstr, fld, val, ts = m.groups()
            tags = dict(kv.split("=") for kv in tagstr.split(","))
            v = float(val) + (1.0 if self.corrupt and not self.b.get(bucket) else 0.0)
            self.b.setdefault(bucket, []).append((meas, tags, fld, v, int(ts)))

    def aggregates(self, bucket, run, meas):
        out = {}
        for me, tags, f, v, _ in self.b.get(bucket, []):
            if me != meas or tags["run"] != run:
                continue
            k = (tags["stream"],) + tuple(tags.get(c, "") for c in cf.TAGS) + (f,)
            n, sm, lo, hi = out.get(k, (0, 0.0, math.inf, -math.inf))
            out[k] = (n + 1, sm + v, min(lo, v), max(hi, v))
        return out


def test_restore_round_trip_full_and_slice(env):
    do(Fake(), env)
    cold, runs = env
    s = MemSink()
    r = cf.restore_run(s, "dev-1", "scratch", cold, runs, require_mount=False, log=lambda *_: None)
    assert r["rows"] == sum(1 for m in ("error", "forecast", "drift") for _ in make_rows()[m])
    assert all("phase" not in t for me, t, *_ in s.b["scratch"] if t["stream"] == "wind" and t.get("model") == "m2")  # absent stays absent
    s2 = MemSink()
    r2 = cf.restore_run(s2, "dev-1", "scratch", cold, runs, streams=["wind"], measurements=["error"], require_mount=False, log=lambda *_: None)
    assert r2["files"] == ["error-wind"] and len(s2.b["scratch"]) == 150 * 4 * 3


def test_restore_refusals(env):
    do(Fake(), env)
    cold, runs = env
    with pytest.raises(cf.RestoreError, match="production bucket"):
        cf.restore_run(MemSink(), "dev-1", "forecasts", cold, runs, require_mount=False)
    pre = MemSink()
    pre.write("scratch", ["error,run=dev-1,stream=temp,arm=river,model=m1,horizon=5 err=1.0 5"])
    with pytest.raises(cf.RestoreError, match="already holds"):
        cf.restore_run(pre, "dev-1", "scratch", cold, runs, require_mount=False)
    with pytest.raises(cf.RestoreError, match="no file"):
        cf.restore_run(MemSink(), "dev-1", "scratch", cold, runs, streams=["nope"], require_mount=False)


def test_restore_mismatch_raises_and_corrupt_export_refused_before_write(env):
    do(Fake(), env)
    cold, runs = env
    with pytest.raises(ExportError, match="restored vs export"):
        cf.restore_run(MemSink(corrupt=True), "dev-1", "scratch", cold, runs, require_mount=False, log=lambda *_: None)
    d = cold / "skylink-forecasts" / "dev-1"
    with open(d / "error-temp.parquet", "r+b") as f:
        f.seek(40); f.write(b"\xff")
    s = MemSink()
    with pytest.raises(ExportError):
        cf.restore_run(s, "dev-1", "scratch", cold, runs, require_mount=False)
    assert s.b == {}


def test_script_refusals(tmp_path):
    env = {**os.environ, "COLD_ROOT": str(tmp_path / "nocold"), "FORECASTS_ANYTIME": "1"}
    r = subprocess.run(["bash", str(ROOT / "scripts/cold-export.sh"), "--forecasts", "dev-s1"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert r.returncode != 0 and "not mounted" in r.stderr
    r = subprocess.run(["bash", str(ROOT / "scripts/cold-export.sh"), "--forecasts", "locked-x"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert r.returncode != 0 and "locked" in r.stderr
    env.pop("FORECASTS_ANYTIME")
    r = subprocess.run(["bash", str(ROOT / "scripts/cold-export.sh"), "--forecasts", "dev-s1"], capture_output=True, text=True,
                       env={**env, "FORECASTS_HOUR": "14"}, cwd=ROOT)
    assert r.returncode != 0 and "night" in r.stderr
