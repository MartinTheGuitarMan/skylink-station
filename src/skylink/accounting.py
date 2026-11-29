"""C8 point accounting, amended 2026-11-14 (docs/success-criteria.md, Amendments).

    stored raw points = emitted - overflow_dropped - in_flight

`in_flight` is what the link buffer still holds when the run stops: a point that is neither stored nor dropped.
It comes from the run's own state: `skylink-sim` reads Node-RED `GET /state` at stop time and writes
`overflow_dropped`, `in_flight` and `link_state` into `summary.json`. This module also replays the link and the
buffer offline from the generator and the link-model twin (`skylink.agent.linkmodel`), so the logged count can be
checked EXACTLY, and so a run from before the logging existed can still be scored. The replay mirrors
`nodered/functions/gate.js`: a batch is buffered when the link is down at the batch's last event second; a batch
arriving with the link up empties the buffer; on overflow the oldest batches go while more than one is held.
It is valid for a run that was not resumed (a Node-RED restart loses the buffer, which C8 flags anyway).
"""
from __future__ import annotations

from collections import deque
from typing import Iterable

from .agent import linkmodel

Batch = tuple[str, int, int]   # (stream, event second of the batch's last point, number of points)


def link_up_at(trans: list[tuple[int, int]]):
    """Event second -> link up (True/False) after the transitions at or before that second (gate.js clock rule)."""
    secs = [t for t, _ in trans]
    ups = [bool(u) for _, u in trans]
    from bisect import bisect_right

    def up_at(sec: int) -> bool:
        i = bisect_right(secs, sec)
        return True if i == 0 else ups[i - 1]
    return up_at


def buffer_state(batches: Iterable[Batch], trans: list[tuple[int, int]], max_buffer_points: int = 3_000_000) -> dict:
    """Replay the buffer over `batches` (post order). Returns per-stream `in_flight` and `overflow_dropped`
    (points) and `buffered_now` (total points held at the end)."""
    up_at = link_up_at(trans)
    buf: deque[Batch] = deque()
    pts = 0
    dropped: dict[str, int] = {}
    for stream, end_s, n in batches:
        if up_at(end_s):
            buf.clear()
            pts = 0
            continue
        buf.append((stream, end_s, n))
        pts += n
        while pts > max_buffer_points and len(buf) > 1:
            s, _, k = buf.popleft()
            pts -= k
            dropped[s] = dropped.get(s, 0) + k
    held: dict[str, int] = {}
    for s, _, k in buf:
        held[s] = held.get(s, 0) + k
    return {"in_flight": held, "overflow_dropped": dropped, "buffered_now": pts}


def replay_from_config(cfg: dict, max_blocks: int | None = None) -> dict:
    """Offline end-of-run buffer state for a run config (the dict from `load_cfg`, or a run's config.json).
    Regenerates the sensor blocks (about 15 s for 7 days), no VM and no network."""
    from .sim.replay import epoch_us, make_gens
    from .sim.streams import BLOCK_S, SPECS, to_points

    r, sk = cfg["run"], cfg.get("skylink", {})
    e_us = epoch_us(cfg)
    batch_s = r.get("batch_s", 10)
    total = int(r["duration_days"] * 86400 // BLOCK_S)
    gens, _ = make_gens(cfg)
    trans = linkmodel.schedule(r["seed"], total * BLOCK_S, sk.get("mean_up_s", 14400), sk.get("mean_down_s", 2400))

    def batches():
        for k in range(total if max_blocks is None else min(total, max_blocks)):
            blocks = {s: g.block(k) for s, g in gens.items()}
            for b in range(BLOCK_S // batch_s):
                for s, blk in blocks.items():
                    per = SPECS[s].rate_hz * batch_s
                    t = to_points(SPECS[s], blk, b * per, (b + 1) * per, e_us)["t"]
                    if t:
                        yield s, (t[-1] - e_us) // 1_000_000, len(t)

    return buffer_state(batches(), trans, sk.get("max_buffer_points", 3_000_000))


def expected_stored(summary: dict, replay: dict | None = None) -> dict[str, int]:
    """Raw points that must be in the store: emitted - overflow_dropped - in_flight, per stream. Uses the counts the
    run logged at stop time; falls back to `replay` (offline) for a run that logged none."""
    drop = summary.get("overflow_dropped")
    held = summary.get("in_flight")
    if drop is None:
        drop = (replay or {}).get("overflow_dropped", {})
    if held is None:
        held = (replay or {}).get("in_flight", {})
    return {s: int(n) - int(drop.get(s, 0)) - int(held.get(s, 0)) for s, n in (summary.get("emitted") or {}).items()}
