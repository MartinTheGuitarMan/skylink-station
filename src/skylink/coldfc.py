"""Cold storage export of one run's scoring rows (InfluxDB bucket `forecasts`), and its restore.

InfluxDB (bucket `forecasts`, measurements `error`, `forecast`, `drift`) -> `<cold>/skylink-forecasts/<run>/`:
  <measurement>-<stream>.parquet   zstd Parquet, long layout: `time_us` int64, `field`, `value` float64 and one string
                                   column per tag (arm, horizon, kind, model, phase, rt; "" = the tag is absent)
  manifest.json                    per file: rows, time span, SHA-256, and count/sum/min/max of `value` per
                                   (stream, tags, field), the aggregates the copy is checked with
  SHA256SUMS                       `sha256sum -c` format, covers the Parquet files and manifest.json

The sibling of `skylink.coldexport` (raw sensor points); the raw layout and its `--verify` are untouched. Same safety rules:
built in a hidden `.partial-*` directory, verified there, renamed last; a directory without the prefix is finished and
verified; locked runs need `--allow-locked`; the cold volume must be mounted. Nothing is ever deleted from InfluxDB here.

Verification (before the rename, all of it):
  1. every file re-read: checksums, row counts against the manifest, aggregates recomputed from the Parquet against the manifest;
  2. against the SOURCE: the same aggregates computed by InfluxDB (Flux count/sum/min/max grouped by stream, tags, field) must
     equal the Parquet: counts, min and max exactly, sums to 1e-9 relative.

    python -m skylink.coldfc export <run> [--allow-locked] [--cold ...] [--runs-dir runs]
    python -m skylink.coldfc verify <run> [--cold ...]               (offline, no InfluxDB)
    python -m skylink.coldfc restore <run> --bucket <scratch> [--stream S]... [--measurement M]...
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Protocol

import pyarrow as pa
import pyarrow.parquet as pq

from .coldexport import (DEFAULT_COLD, ExportError, _fsync_dir, _parse_time_us, _windows, check_exportable,
                         cold_root, load_summary, sha256_file)

SUBDIR = "skylink-forecasts"
FORMAT = "skylink-cold-forecasts-v1"
MANIFEST = "manifest.json"
SUMS = "SHA256SUMS"
BUCKET = "forecasts"
MEASUREMENTS = ("error", "forecast", "drift")
TAGS = ("arm", "horizon", "kind", "model", "phase", "rt")
KEYCOLS = ("stream",) + TAGS + ("field",)          # what every aggregate is grouped by
PRODUCTION_BUCKETS = {"forecasts", "raw", "metrics", "agent"}
BATCH_LINES = 20000


class RestoreError(ExportError):
    pass


@dataclass
class Chunk:
    """Rows of one (measurement, stream) window. Every list has the same length."""
    times_us: list[int]
    tags: dict[str, list[str]]       # TAGS -> values ("" when absent)
    field: list[str]
    value: list[float]


Agg = dict[tuple, tuple[int, float, float, float]]      # KEYCOLS values -> (count, sum, min, max)


class Source(Protocol):
    def streams(self, run: str, measurement: str) -> list[str]: ...
    def span_us(self, run: str, measurement: str, stream: str) -> tuple[int, int] | None: ...
    def chunks(self, run: str, measurement: str, stream: str, start_us: int, stop_us: int) -> Iterator[Chunk]: ...
    def aggregates(self, bucket: str, run: str, measurement: str) -> Agg: ...


def _schema() -> pa.Schema:
    return pa.schema([("time_us", pa.int64()), ("field", pa.string()), ("value", pa.float64())]
                     + [(t, pa.string()) for t in TAGS])


# ---- aggregates over Parquet -------------------------------------------------------------------------------------------

def parquet_aggregates(path: Path, stream: str) -> tuple[int, Agg]:
    """(rows, aggregates) recomputed from the file, in 1 M row batches. Sums use fsum over the batch partials."""
    parts: dict[tuple, list] = {}
    rows = 0
    for batch in pq.ParquetFile(path).iter_batches(batch_size=1_000_000):
        rows += batch.num_rows
        t = pa.Table.from_batches([batch]).select(["field", "value"] + list(TAGS))
        g = t.group_by(["field"] + list(TAGS)).aggregate([("value", "count"), ("value", "sum"), ("value", "min"), ("value", "max")])
        d = g.to_pydict()
        for i in range(g.num_rows):
            k = (stream,) + tuple(d[c][i] or "" for c in TAGS) + (d["field"][i],)
            e = parts.setdefault(k, [0, [], math.inf, -math.inf])
            e[0] += d["value_count"][i]
            e[1].append(d["value_sum"][i])
            e[2] = min(e[2], d["value_min"][i])
            e[3] = max(e[3], d["value_max"][i])
    return rows, {k: (e[0], math.fsum(e[1]), e[2], e[3]) for k, e in parts.items()}


def _agg_to_json(agg: Agg) -> list[dict]:
    out = []
    for k in sorted(agg):
        n, s, lo, hi = agg[k]
        out.append({**dict(zip(KEYCOLS, k)), "n": n, "sum": s, "min": lo, "max": hi})
    return out


def _agg_from_json(rows: list[dict]) -> Agg:
    return {tuple(r[c] for c in KEYCOLS): (r["n"], r["sum"], r["min"], r["max"]) for r in rows}


def compare_agg(want: Agg, got: Agg, what: str) -> None:
    """Counts, min and max exact, sum to 1e-9 relative. Raises ExportError on the first difference."""
    if set(want) != set(got):
        a, b = sorted(set(want) - set(got)), sorted(set(got) - set(want))
        raise ExportError(f"{what}: series differ: only in the copy {a[:3]}, only in the other {b[:3]} ({len(a)} / {len(b)})")
    for k, (n, s, lo, hi) in want.items():
        gn, gs, glo, ghi = got[k]
        if gn != n or glo != lo or ghi != hi or not math.isclose(gs, s, rel_tol=1e-9, abs_tol=1e-9):
            raise ExportError(f"{what}: {dict(zip(KEYCOLS, k))}: {(gn, gs, glo, ghi)} != {(n, s, lo, hi)}")


# ---- verify an export directory (offline) ------------------------------------------------------------------------------

def verify_dir(d: Path, run: str) -> dict:
    mf = d / MANIFEST
    if not mf.is_file() or not (d / SUMS).is_file():
        raise ExportError(f"{d}: manifest or checksum file missing")
    try:
        manifest = json.loads(mf.read_text())
    except ValueError as e:                      # includes UnicodeDecodeError
        raise ExportError(f"{d}: manifest unreadable: {e}")
    if manifest.get("format") != FORMAT or manifest.get("run") != run:
        raise ExportError(f"{d}: manifest is not a {FORMAT} manifest of {run}")
    sums = {}
    for line in (d / SUMS).read_text().splitlines():
        if line.strip():
            h, _, name = line.partition("  ")
            sums[name] = h
    want = {f["file"] for f in manifest["files"].values()} | {MANIFEST}
    if set(sums) != want:
        raise ExportError(f"{d}: SHA256SUMS lists {sorted(sums)}, expected {sorted(want)}")
    for name, h in sums.items():
        if not (d / name).is_file() or sha256_file(d / name) != h:
            raise ExportError(f"{d}: checksum mismatch or missing file: {name}")
    for name, m in manifest["files"].items():
        rows, agg = parquet_aggregates(d / m["file"], m["stream"])
        if rows != m["rows"]:
            raise ExportError(f"{name}: file has {rows} rows, manifest says {m['rows']}")
        compare_agg(_agg_from_json(m["aggregates"]), agg, f"{name} (file vs manifest)")
    return manifest


# ---- export ------------------------------------------------------------------------------------------------------------

def _write_file(src: Source, run: str, meas: str, stream: str, path: Path) -> dict | None:
    span = src.span_us(run, meas, stream)
    if span is None:
        return None
    n, first, last, writer = 0, None, None, None
    try:
        for a, b in _windows(*span):
            for ch in src.chunks(run, meas, stream, a, b):
                if not ch.times_us:
                    continue
                if not (len(ch.times_us) == len(ch.field) == len(ch.value) and all(len(v) == len(ch.times_us) for v in ch.tags.values())):
                    raise ExportError(f"{meas}/{stream}: column lengths differ in window {a}")
                if set(ch.tags) != set(TAGS):
                    raise ExportError(f"{meas}/{stream}: tag columns {sorted(ch.tags)} are not {list(TAGS)}")
                if writer is None:
                    writer = pq.ParquetWriter(path, _schema(), compression="zstd", compression_level=6)
                writer.write_table(pa.table({"time_us": pa.array(ch.times_us, pa.int64()), "field": pa.array(ch.field, pa.string()),
                                             "value": pa.array(ch.value, pa.float64()),
                                             **{t: pa.array(ch.tags[t], pa.string()) for t in TAGS}}, schema=_schema()))
                n += len(ch.times_us)
                lo, hi = min(ch.times_us), max(ch.times_us)
                first = lo if first is None else min(first, lo)
                last = hi if last is None else max(last, hi)
    finally:
        if writer is not None:
            writer.close()
    return {"rows": n, "first_us": first, "last_us": last} if n else None


def export_run(src: Source, run: str, cold: str | Path = DEFAULT_COLD, runs_dir: str | Path = "runs",
               allow_locked: bool = False, require_mount: bool = True, bucket: str = BUCKET, log=print) -> dict:
    root = cold_root(cold, require_mount)
    summary = load_summary(Path(runs_dir), run)
    check_exportable(run, summary, allow_locked)
    parent = root / SUBDIR
    final = parent / run
    if final.exists():
        raise ExportError(f"{final} exists: already exported (use `verify`); remove it by hand to redo")
    parent.mkdir(exist_ok=True)
    for stale in parent.glob(f".partial-{run}-*"):
        shutil.rmtree(stale, ignore_errors=True)
    part = parent / f".partial-{run}-{os.getpid()}"
    part.mkdir()
    try:
        manifest = {"format": FORMAT, "run": run, "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "source": f"influxdb bucket {bucket}", "compression": "zstd", "summary_hash": summary.get("hash"), "files": {}}
        for meas in MEASUREMENTS:
            source_agg = src.aggregates(bucket, run, meas)       # what InfluxDB itself says is there
            copied: Agg = {}
            for stream in sorted(src.streams(run, meas)):
                name = f"{meas}-{stream}"
                info = _write_file(src, run, meas, stream, part / f"{name}.parquet")
                if info is None:
                    continue
                rows, agg = parquet_aggregates(part / f"{name}.parquet", stream)
                if rows != info["rows"]:
                    raise ExportError(f"{name}: wrote {info['rows']} rows, file holds {rows}")
                info.update({"file": f"{name}.parquet", "measurement": meas, "stream": stream,
                             "sha256": sha256_file(part / f"{name}.parquet"), "bytes": (part / f"{name}.parquet").stat().st_size,
                             "aggregates": _agg_to_json(agg)})
                manifest["files"][name] = info
                copied.update(agg)
                log(f"  {name}: {info['rows']} rows, {info['bytes']} bytes")
            compare_agg(source_agg, copied, f"{meas} (copy vs InfluxDB)")
            log(f"{meas}: aggregates equal InfluxDB ({len(copied)} series-fields)")
        if not manifest["files"]:
            raise ExportError(f"{run}: no points in bucket {bucket}")
        (part / MANIFEST).write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
        names = sorted(m["file"] for m in manifest["files"].values()) + [MANIFEST]
        (part / SUMS).write_text("".join(f"{sha256_file(part / n)}  {n}\n" for n in names))
        verify_dir(part, run)
        for f in part.iterdir():
            fd = os.open(f, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        _fsync_dir(part)
        os.rename(part, final)
        _fsync_dir(parent)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return manifest


# ---- restore -----------------------------------------------------------------------------------------------------------

class Sink(Protocol):
    def aggregates(self, bucket: str, run: str, measurement: str) -> Agg: ...
    def write(self, bucket: str, lines: list[str]) -> None: ...


def _esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace(",", "\\,").replace(" ", "\\ ").replace("=", "\\=")


def _lines(run: str, meas: str, stream: str, path: Path) -> Iterator[str]:
    for batch in pq.ParquetFile(path).iter_batches(batch_size=BATCH_LINES):
        d = batch.to_pydict()
        for i in range(batch.num_rows):
            tags = "".join(f",{t}={_esc(d[t][i])}" for t in TAGS if d[t][i])
            yield f"{meas},run={_esc(run)},stream={_esc(stream)}{tags} {d['field'][i]}={d['value'][i]!r} {d['time_us'][i]}"


def restore_run(sink: Sink, run: str, bucket: str, cold: str | Path, runs_dir: str | Path = "runs", streams: list[str] | None = None,
                measurements: list[str] | None = None, require_mount: bool = True, log=print) -> dict:
    """Write an export (or a slice of it: given streams and measurements) into `bucket`, read it back, compare with the Parquet."""
    if bucket in PRODUCTION_BUCKETS:
        raise RestoreError(f"{bucket!r} is a production bucket: restore only into a scratch bucket you created")
    root = cold_root(cold, require_mount)
    load_summary(Path(runs_dir), run)
    d = root / SUBDIR / run
    manifest = verify_dir(d, run)
    pick = {n: m for n, m in manifest["files"].items()
            if (not streams or m["stream"] in streams) and (not measurements or m["measurement"] in measurements)}
    if not pick:
        raise RestoreError("no file of the export matches the requested streams and measurements")
    for meas in sorted({m["measurement"] for m in pick.values()}):
        have = sink.aggregates(bucket, run, meas)
        if have:
            raise RestoreError(f"bucket {bucket!r} already holds {meas} points of {run}: refusing to restore over them")
    for name, m in sorted(pick.items()):
        buf: list[str] = []
        for line in _lines(run, m["measurement"], m["stream"], d / m["file"]):
            buf.append(line)
            if len(buf) >= BATCH_LINES:
                sink.write(bucket, buf)
                buf = []
        if buf:
            sink.write(bucket, buf)
        log(f"  restored {name}: {m['rows']} rows")
    for meas in sorted({m["measurement"] for m in pick.values()}):
        want: Agg = {}
        for m in pick.values():
            if m["measurement"] == meas:
                want.update(_agg_from_json(m["aggregates"]))
        compare_agg(want, sink.aggregates(bucket, run, meas), f"{meas} (restored vs export)")
    return {"run": run, "bucket": bucket, "rows": sum(m["rows"] for m in pick.values()), "files": sorted(pick)}


# ---- InfluxDB --------------------------------------------------------------------------------------------------------

def _check_name(*names: str) -> None:
    for n in names:
        if not n or not n.replace("-", "").replace("_", "").isalnum():
            raise ExportError(f"bad name {n!r}")


class InfluxSource:
    def __init__(self, influx=None):
        if influx is None:
            from .influx import Influx
            influx = Influx()
        self.ix = influx

    @staticmethod
    def _rows(txt: str):
        from .analysis import _rows
        return _rows(txt)

    def _base(self, bucket: str, run: str, meas: str, extra: str = "", rng: str = "range(start: 0)") -> str:
        _check_name(bucket, run, meas)
        return (f'from(bucket: "{bucket}") |> {rng} |> filter(fn: (r) => r._measurement == "{meas}" and r.run == "{run}"{extra})')

    def streams(self, run: str, measurement: str) -> list[str]:
        q = self._base(BUCKET, run, measurement) + ' |> keep(columns: ["stream"]) |> group() |> distinct(column: "stream")'
        return sorted(r["_value"] for r in self._rows(self.ix.query(q)))

    def span_us(self, run: str, measurement: str, stream: str):
        _check_name(stream)
        ext = f' and r.stream == "{stream}"'
        lo = [_parse_time_us(r["_time"]) for r in self._rows(self.ix.query(self._base(BUCKET, run, measurement, ext) + " |> first()"))]
        hi = [_parse_time_us(r["_time"]) for r in self._rows(self.ix.query(self._base(BUCKET, run, measurement, ext) + " |> last()"))]
        return (min(lo), max(hi)) if lo and hi else None

    def chunks(self, run: str, measurement: str, stream: str, start_us: int, stop_us: int) -> Iterator[Chunk]:
        _check_name(stream)
        rng = f"range(start: time(v: {start_us * 1000}), stop: time(v: {stop_us * 1000}))"
        q = self._base(BUCKET, run, measurement, f' and r.stream == "{stream}"', rng)
        meta = {"", "result", "table", "_start", "_stop", "_time", "_value", "_field", "_measurement", "run", "stream"}
        t, f, v = [], [], []
        tags: dict[str, list[str]] = {k: [] for k in TAGS}
        for r in self._rows(self.ix.query(q)):
            extra = set(r) - meta - set(TAGS)
            if extra:
                raise ExportError(f"{measurement}/{stream}: unexpected columns {sorted(extra)}")
            t.append(_parse_time_us(r["_time"]))
            f.append(r["_field"])
            v.append(float(r["_value"]))
            for k in TAGS:
                tags[k].append(r.get(k, ""))
        if t:
            yield Chunk(t, tags, f, v)

    def aggregates(self, bucket: str, run: str, measurement: str) -> Agg:
        cols = '["stream", ' + ", ".join(f'"{c}"' for c in TAGS) + ', "_field"]'
        out: dict[tuple, list] = {}
        for fn, i in (("count", 0), ("sum", 1), ("min", 2), ("max", 3)):
            q = self._base(bucket, run, measurement) + f' |> group(columns: {cols}) |> {fn}()'
            for r in self._rows(self.ix.query(q)):
                k = (r["stream"],) + tuple(r.get(c, "") for c in TAGS) + (r["_field"],)
                out.setdefault(k, [0, 0.0, 0.0, 0.0])[i] = float(r["_value"])
        return {k: (int(e[0]), e[1], e[2], e[3]) for k, e in out.items()}

    def write(self, bucket: str, lines: list[str]) -> None:
        self.ix.write(bucket, lines)


# ---- CLI ---------------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="skylink.coldfc")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("export", "verify", "restore"):
        p = sub.add_parser(name)
        p.add_argument("run")
        p.add_argument("--cold", default=os.environ.get("COLD_ROOT", DEFAULT_COLD))
        p.add_argument("--runs-dir", default="runs")
        if name == "export":
            p.add_argument("--allow-locked", action="store_true")
        if name == "restore":
            p.add_argument("--bucket", required=True, help="scratch bucket; must exist, must hold no points of this run")
            p.add_argument("--stream", action="append", help="restore only this stream (repeatable)")
            p.add_argument("--measurement", action="append", help="restore only this measurement (repeatable)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "export":
            m = export_run(InfluxSource(), a.run, a.cold, a.runs_dir, a.allow_locked)
            rows = sum(f["rows"] for f in m["files"].values())
            size = sum(f["bytes"] for f in m["files"].values())
            print(f"export ok: {a.run}, {rows} rows in {len(m['files'])} files, {size} bytes, aggregates equal InfluxDB")
        elif a.cmd == "verify":
            m = verify_dir(cold_root(a.cold) / SUBDIR / a.run, a.run)
            print(f"verify ok: {a.run}, {sum(f['rows'] for f in m['files'].values())} rows in {len(m['files'])} files")
        else:
            r = restore_run(InfluxSource(), a.run, a.bucket, a.cold, a.runs_dir, a.stream, a.measurement)
            print(f"restore ok: {a.run} into {a.bucket}, {r['rows']} rows, counts, sums, min and max match the export")
    except ExportError as e:
        print(f"cold-forecasts: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
