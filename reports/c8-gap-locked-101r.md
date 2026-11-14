# C8 gap in `locked-101r`: cause found

TLDR: The 0.31 % of raw points missing from `locked-101r` are the last 1 870 s of event time, still waiting in the link buffer when the run ended mid-outage, because the stored-points rule ignores buffered points; no database fault is needed to explain it, and the counts match to the point.

Date 2026-11-14. Read-only analysis: nothing was started, queued, written or dropped on either machine; the Docker VM stayed off.

## For the owner, in plain words

The simulated satellite link was **down when the experiment ended**. While the link is down the system holds the sensor readings in a waiting room (the buffer) and sends them to the database only when the link comes back. Seed 101 happens to have an outage that begins 31 minutes before the end of the week, so those last 31 minutes of readings (271 150 points, 0.31 %) were still in the waiting room when the run stopped. They were never lost by the database. The C8 check compares "stored" with "emitted minus dropped for lack of room", and has no term for "still waiting", so it reads them as missing.

Nothing is wrong with InfluxDB, the VM or the disk on that night. The same thing would happen again on any re-run of seed 101, because the outage schedule is fixed by the seed. Seeds 102-105 do not end in an outage, so they are not affected. Fixing the accounting needs a dated amendment to C8, which is the owner's call.

How sure: very high for the cause (the arithmetic matches exactly on all five streams, below). One cheap read-only database query settles it for good (section 4).

## 1. The gap, exactly

| Stream | Emitted | Raw stored | Missing | Missing / rate (Hz) |
|---|---|---|---|---|
| temp | 6 031 090 | 6 012 390 | 18 700 | 1 870 s (10 Hz) |
| pressure | 6 038 663 | 6 019 963 | 18 700 | 1 870 s (10 Hz) |
| wind | 12 056 912 | 12 019 512 | 37 400 | 1 870 s (20 Hz) |
| vibration | 60 342 294 | 60 155 294 | 187 000 | 1 870 s (100 Hz) |
| solar | 3 015 460 | 3 006 110 | 9 350 | 1 870 s (5 Hz) |

Every stream is short by exactly 1 870 s of its own rate, that is 187 batches of 10 s, 271 150 points in all. A fault in the database would not line up that way on five streams.

## 2. Where it sits

Replaying the link model offline (`skylink.agent.linkmodel`, which `tests/test_agent_cases.py` checks against the JavaScript gate transition by transition) for seed 101, 7 days:

- 43 outages. The last one goes down at event second **602 938** and never comes back up before the run ends at 604 800 (1 862 s). The batch that contains second 602 938 starts at 602 930, so the buffer holds batches from 602 930 to 604 800 = **1 870 s**.
- While the link is down the gate (`nodered/functions/gate.js`) writes nothing to InfluxDB raw; points go only to the buffer. They reach raw only at the next link-up, which never came.
- Regenerating the generator output offline (13 s, pure compute): the points emitted from second 602 930 on are temp 18 700, pressure 18 700, wind 37 400, vibration 187 000, solar 9 350. These equal the missing counts **exactly**, and the total emitted equals `summary.json` (sanity check).
- Overflow cannot be the cause: the longest outage is 8 182 s, about 1.19 million points at 145 points/s, under the 3 million limit. Overflow would also drop the oldest points, not the newest.
- The edge arm saw the whole run: its per-hour scored counts for the last hours show no 31-minute hole on any stream (only the known short sensor dropouts). The loss is only on the raw write path.

Link end states for the other seeds (same offline replay):

| Seed | Outages | Last outage | Ends in an outage? | Longest outage (s) |
|---|---|---|---|---|
| 1, 2, 3 (dev) | 43, 34, 39 | closed | no | 8 592, 12 399, 10 926 |
| **101** | 43 | 602 938 to end | **yes, 1 862 s** | 8 182 |
| 102 | 39 | closed | no | 8 103 |
| 103 | 34 | closed | no | 11 451 |
| 104 | 31 | closed | no | 15 505 (about 2.25 M points, under 3 M) |
| 105 | 36 | closed | no | 11 313 |

This is why every dev run passed C8 and only seed 101 fails.

## 3. Hypotheses, ranked

| # | Hypothesis | For | Against | Verdict |
|---|---|---|---|---|
| H1 | Run ended inside an open outage; buffered points never backfilled; C8 has no term for them | Exact match on 5 of 5 streams; start of gap = start of last outage batch; dev seeds end closed and pass; other seeds 102-105 would pass | Not yet confirmed in InfluxDB (VM off) | **Cause** |
| H2 | A write stall or failure (VM cold start 23:00:05, a Time Machine job on the Mini that overlapped the run, Influx compaction) | `check_write.js` only warns on a failed write, no retry | Would not give exactly 187 batches on all five streams ending at the run end; edge arm unaffected; the sim started 31 s after the VM, but that is a coincidence of 31 s, not 31 min | Ruled out by the arithmetic |
| H3 | Buffer overflow (3 M points) | Overflow drops are logged only in Node-RED state, not in `summary.json` | Longest outage 1.19 M points; oldest-first drop would hit other times | Ruled out |
| H4 | Counting artefact in `verdict.py` (time range, tags) | None | Range covers the run plus a day; dev runs count exactly | Ruled out |

## 4. The test that settles it

**Needs the VM** (read-only queries, no run, no drop). Two Flux queries on bucket `raw`, run `locked-101r`:

1. Count of `sensor` points per stream with time at or after epoch + 602 930 s. H1 predicts **0**; the count before that equals emitted minus the tail exactly (for example temp 6 012 390).
2. Last `skylink` row for the run: H1 predicts `up=0` at epoch + 602 938 s with `buffered` around 271 150 and no later `up=1` row.

Cost: VM cold start and stack (about 2-5 min), a few seconds of query, no new data. Caution: on 2026-10-31 InfluxDB compacted at about 3 GB a minute after a cold start, so start it under the free-disk watch with at least the usual headroom (host had 88 GB free on 2026-11-14). Needs the owner's OK. H2 predicts a hole somewhere in the middle or the first minutes and a non-zero count after 602 930.

## 5. Fix, if the owner agrees (not done here)

1. **Amend C8** (dated, in the Amendments section, no threshold changed): stored = emitted − overflow-dropped − points still buffered when the run stops. This is the intent of "points the buffer logged as dropped", because a point in the buffer is neither stored nor dropped.
2. **Record it.** `src/skylink/sim/replay.py` never writes `overflow_dropped` into `summary.json` (the summary has only `emitted` and `posts`), so `verdict.py` reads `{}` and C8 assumes zero overflow in every run. At the end of a run `replay.py` should read Node-RED `GET /state` (`n.dropped`, `buffered_now`, `n.buffered`, `n.backfilled`) and store `overflow_dropped` and `buffered_at_end` per stream. Per-stream numbers need per-stream counters in `gate.js`, because `st.n` is a total across streams today.
3. **Make a gap locatable.** `verdict.py collect` should also store raw counts per stream per hour of event time and compare them with the emitted counts per hour (the sim can write them into `summary.json`), so a gap shows when it happened and not only that it exists.
4. Alternative to the amendment: drain the buffer at run end by forcing the link up and waiting for the backfill. That changes the link behaviour for the last minutes and is not recommended.

## 6. Can `locked-101r` be reinstated?

The owner voided it on 2026-11-13. On this evidence the void was triggered by an accounting gap, not by lost data, so the owner may decide to reinstate it under the amended C8 after the confirming query in section 4. That would also save a 7-day re-run and 100 GB. Nothing here reverses the void; it is the owner's decision, and it should be written as a dated amendment, not done silently. (It is also a locked-seed decision: seed 101 stays unspent if the owner keeps the void.)

## 7. Precondition list for a locked re-run (if the void stands)

- C8 amended and `replay.py` / `gate.js` / `verdict.py` changes from section 5 made, with tests: a unit test with a run that ends in an outage, and one with an overflow.
- Re-running seed 101 unchanged repeats the same shortfall: the schedule is fixed by the seed. Seeds 102-105 end up.
- Host free disk at least 100 GB at 23:00 (86 GB on 2026-11-13); VM disk free (33 GB of 98 on 2026-11-13) and the VM filesystem check done by the owner.
- Code pinned: the commit and the stream hash recorded before the run; no deploy during the run.
- VM running and Node-RED answering `GET /state` before the first post (`vm.sh stack` waits only for InfluxDB health today).
- No VM restart, no `drop-raw.sh`, no Time Machine or other heavy disk job overlapping the run (a backup ran from 22:12 into the run on 2026-11-10; it is not the cause, but it is avoidable).
- The retention session (`skylink-influx-retention`) finished or paused for that night.
