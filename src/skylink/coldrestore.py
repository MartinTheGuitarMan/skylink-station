"""Restore one run's cold export (src/skylink/coldexport.py) into an InfluxDB bucket, and prove the round trip.

    python -m skylink.coldrestore <run> --bucket <name> [--cold /Volumes/Cold] [--runs-dir runs]

Safety, in this order, all before the first write:
  1. the export is verified offline (SHA-256, counts re-read from the Parquet, counts against summary.json);
  2. the cold volume must be mounted;
  3. the target bucket must not already hold any point of that run (no overwrite, no merge). There is no default
     bucket: name a scratch bucket to test, or the original one to bring a dropped run back.
After the write, the target is read back and compared with the Parquet: point count per stream and field, and sum, min
and max of every field (counts and min/max exact, sums to 1e-9 relative: summation order differs). A mismatch raises;
the restored points are left in place for inspection and are never deleted here.
Lines are written with the full float repr, so values round-trip exactly.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path
from typing import Iterator, Protocol

import pyarrow.parquet as pq

from .coldexport import (SUBDIR, ExportError, cold_root, load_summary, verify_dir)
from .influx import esc_tag

BATCH = 5000


class Sink(Protocol):
    def counts(self, bucket: str, run: str) -> dict[str, int]: ...                 # points per stream (any field)
    def write(self, bucket: str, lines: list[str]) -> None: ...                    # line protocol, microseconds
    def stats(self, bucket: str, run: str) -> dict[tuple[str, str], tuple[int, float, float, float]]: ...
    # (stream, field) -> (count, sum, min, max)


class RestoreError(ExportError):
    pass


def _lines(run: str, stream: str, path: Path, fields: list[str]) -> Iterator[str]:
    pre = f"sensor,run={esc_tag(run)},stream={esc_tag(stream)} "
    for batch in pq.ParquetFile(path).iter_batches(batch_size=BATCH):
        d = batch.to_pydict()
        for i, t in enumerate(d["time_us"]):
            yield pre + ",".join(f"{f}={d[f][i]!r}" for f in fields) + f" {t}"


def _expected_stats(d: Path, manifest: dict) -> dict[tuple[str, str], list]:
    out: dict = {}
    for stream, m in manifest["streams"].items():
        if not m["points"]:
            continue
        for batch in pq.ParquetFile(d / m["file"]).iter_batches(batch_size=1_000_000):
            for f in m["fields"]:
                col = batch.column(f).to_pylist()
                e = out.setdefault((stream, f), [0, 0.0, math.inf, -math.inf])
                e[0] += len(col); e[1] += math.fsum(col); e[2] = min(e[2], min(col)); e[3] = max(e[3], max(col))
    return out


def restore_run(sink: Sink, run: str, bucket: str, cold: str | Path, runs_dir: str | Path = "runs",
                require_mount: bool = True) -> dict:
    root = cold_root(cold, require_mount)
    summary = load_summary(Path(runs_dir), run)
    d = root / SUBDIR / run
    manifest = verify_dir(d, summary, run)             # raises on any corruption or count drift
    have = {s: n for s, n in sink.counts(bucket, run).items() if n}
    if have:
        raise RestoreError(f"bucket {bucket!r} already holds points of {run} ({have}): refusing to restore over them")
    for stream, m in sorted(manifest["streams"].items()):
        if not m["points"]:
            continue
        buf: list[str] = []
        for line in _lines(run, stream, d / m["file"], m["fields"]):
            buf.append(line)
            if len(buf) >= BATCH:
                sink.write(bucket, buf); buf = []
        if buf:
            sink.write(bucket, buf)
    want = _expected_stats(d, manifest)
    got = sink.stats(bucket, run)
    if set(got) != set(want):
        raise RestoreError(f"restored (stream, field) set differs: got {sorted(got)}, want {sorted(want)}")
    for k, (n, s, lo, hi) in want.items():
        gn, gs, glo, ghi = got[k]
        if gn != n or glo != lo or ghi != hi or not math.isclose(gs, s, rel_tol=1e-9, abs_tol=1e-9):
            raise RestoreError(f"{k}: restored count/sum/min/max {got[k]} != export {(n, s, lo, hi)}")
    return {"run": run, "bucket": bucket, "points": {s: m["points"] for s, m in manifest["streams"].items()}}


class InfluxSink:
    def __init__(self, influx=None):
        if influx is None:
            from .influx import Influx
            influx = Influx()
        self.ix = influx

    def _q(self, bucket: str, run: str, fn: str) -> list[dict]:
        from .analysis import _rows
        if not run.replace("-", "").replace("_", "").isalnum() or not bucket.replace("-", "").replace("_", "").isalnum():
            raise RestoreError(f"bad run or bucket name {run!r} / {bucket!r}")
        q = (f'from(bucket: "{bucket}") |> range(start: 0) |> filter(fn: (r) => r._measurement == "sensor" and r.run == "{run}")'
             f' |> group(columns: ["stream", "_field"]) |> {fn}()')
        return list(_rows(self.ix.query(q)))

    def counts(self, bucket, run):
        out: dict[str, int] = {}
        for r in self._q(bucket, run, "count"):
            out[r["stream"]] = max(out.get(r["stream"], 0), int(r["_value"]))
        return out

    def write(self, bucket, lines):
        self.ix.write(bucket, lines)

    def stats(self, bucket, run):
        out: dict = {}
        for fn, i in (("count", 0), ("sum", 1), ("min", 2), ("max", 3)):
            for r in self._q(bucket, run, fn):
                out.setdefault((r["stream"], r["_field"]), [0, 0.0, 0.0, 0.0])[i] = float(r["_value"])
        return {k: (int(v[0]), v[1], v[2], v[3]) for k, v in out.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="skylink.coldrestore")
    ap.add_argument("run")
    ap.add_argument("--bucket", required=True, help="target bucket; must exist and hold no points of this run")
    ap.add_argument("--cold", default=os.environ.get("COLD_ROOT", "/Volumes/Cold"))
    ap.add_argument("--runs-dir", default="runs")
    a = ap.parse_args(argv)
    try:
        r = restore_run(InfluxSink(), a.run, a.bucket, a.cold, a.runs_dir)
    except ExportError as e:
        print(f"cold-restore: {e}", file=sys.stderr)
        return 1
    print(f"restore ok: {a.run} into {a.bucket}, {sum(r['points'].values())} points, counts, sums, min and max match the export")
    return 0


if __name__ == "__main__":
    sys.exit(main())
