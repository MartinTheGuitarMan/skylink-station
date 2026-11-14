"""C8 accounting, amended 2026-11-14: stored = emitted - overflow_dropped - in_flight (buffer content at stop)."""
import json
import subprocess
from pathlib import Path

from skylink import accounting as A
from skylink import verdict as V
from skylink.agent import linkmodel
from skylink.sim.replay import link_state_at_stop, load_cfg
from skylink.sim.streams import SPECS

ROOT = Path(__file__).resolve().parent.parent
STREAMS = ["temp", "pressure", "wind", "vibration", "solar"]


def nominal(from_s, to_s, batch_s=10, streams=STREAMS):
    """Batches in post order with the nominal point count (no sensor dropouts)."""
    for t0 in range(from_s, to_s, batch_s):
        for s in streams:
            yield s, t0 + batch_s - 1, int(SPECS[s].rate_hz * batch_s)


def rec(emitted, raw, held, drop=None, replay=None):
    r = {"run": "x", "emitted": emitted, "raw_points": raw, "in_flight": held, "overflow_dropped": drop or {}}
    if replay is not None:
        r["replay"] = replay
    return r


def test_run_ending_mid_outage_passes_with_the_exact_in_flight_count():
    trans = [(100, 0)]                           # link down at second 100, never up again
    st = A.buffer_state(nominal(0, 200), trans)
    # batches whose last second is 109 onward are buffered: seconds 100-109 .. 190-199 -> 10 batches per stream
    assert st["in_flight"] == {s: 10 * int(SPECS[s].rate_hz * 10) for s in STREAMS} and not st["overflow_dropped"]
    emitted = {s: 20 * int(SPECS[s].rate_hz * 10) for s in STREAMS}
    raw = {s: emitted[s] - st["in_flight"][s] for s in STREAMS}
    c = V.c8(rec(emitted, raw, st["in_flight"], replay=st))
    assert c["holds"] and c["replay_diffs"] == {}


def test_one_lost_point_still_voids_the_run():
    st = A.buffer_state(nominal(0, 200), [(100, 0)])
    emitted = {s: 20 * int(SPECS[s].rate_hz * 10) for s in STREAMS}
    raw = {s: emitted[s] - st["in_flight"][s] for s in STREAMS}
    raw["wind"] -= 1
    c = V.c8(rec(emitted, raw, st["in_flight"], replay=st))
    assert not c["holds"] and c["diffs"]["wind"] == -1


def test_one_extra_point_also_voids_the_run():
    st = A.buffer_state(nominal(0, 200), [(100, 0)])
    emitted = {s: 20 * int(SPECS[s].rate_hz * 10) for s in STREAMS}
    raw = {s: emitted[s] - st["in_flight"][s] for s in STREAMS}
    raw["temp"] += 1
    assert not V.c8(rec(emitted, raw, st["in_flight"], replay=st))["holds"]


def test_logged_in_flight_that_differs_from_the_replay_voids_the_run():
    st = A.buffer_state(nominal(0, 200), [(100, 0)])
    emitted = {s: 20 * int(SPECS[s].rate_hz * 10) for s in STREAMS}
    held = dict(st["in_flight"], temp=st["in_flight"]["temp"] - 1)       # the log is off by one point
    raw = {s: emitted[s] - held[s] for s in STREAMS}                    # and the store agrees with the log
    c = V.c8(rec(emitted, raw, held, replay=st))
    assert c["diffs"]["temp"] == 0 and c["replay_diffs"] == {"temp.in_flight": -1} and not c["holds"]


def test_run_ending_with_the_link_up_has_zero_in_flight():
    st = A.buffer_state(nominal(0, 200), [(50, 0), (80, 1)])
    assert st["in_flight"] == {} and st["buffered_now"] == 0
    emitted = {s: 20 * int(SPECS[s].rate_hz * 10) for s in STREAMS}
    assert V.c8(rec(emitted, dict(emitted), {}, replay=st))["holds"]


def test_runs_from_before_the_amendment_count_in_flight_as_zero():
    emitted = {s: 1000 for s in STREAMS}
    assert V.c8({"run": "old", "emitted": emitted, "raw_points": dict(emitted)})["holds"]


def test_overflow_drops_oldest_first_and_is_counted_per_stream():
    st = A.buffer_state(nominal(0, 200), [(0, 0)], max_buffer_points=5000)
    assert sum(st["in_flight"].values()) == st["buffered_now"] <= 5000 or len(st["in_flight"]) == 1
    assert sum(st["overflow_dropped"].values()) > 0
    total = sum(int(SPECS[s].rate_hz * 10) * 20 for s in STREAMS)
    assert total == st["buffered_now"] + sum(st["overflow_dropped"].values())


# ---- locked-101r, reproduced offline from the link model (no VM) -----------------------------------------------------

EMITTED_101R = {"temp": 6031090, "pressure": 6038663, "wind": 12056912, "vibration": 60342294, "solar": 3015460}
RAW_101R = {"temp": 6012390, "pressure": 6019963, "wind": 12019512, "vibration": 60155294, "solar": 3006110}
MISSING_101R = {"temp": 18700, "pressure": 18700, "wind": 37400, "vibration": 187000, "solar": 9350}


def test_locked_101r_ends_in_an_outage_with_271150_points_in_flight_from_the_link_model():
    T = 7 * 86400
    trans = linkmodel.schedule(101, T)
    last_down = [t for t, up in trans if not up][-1]
    assert (last_down, trans[-1]) == (602938, (602938, 0))             # the last outage never closes
    st = A.buffer_state(nominal(595000, T), trans)                     # link is up at 595000; no sensor dropouts in the tail
    assert st["in_flight"] == MISSING_101R and st["buffered_now"] == 271150 and not st["overflow_dropped"]
    c = V.c8(rec(EMITTED_101R, RAW_101R, st["in_flight"], replay=st))
    assert c["holds"] and sum(c["in_flight"].values()) == 271150
    assert not V.c8(rec(EMITTED_101R, RAW_101R, {}, replay=None))["holds"]      # the pre-amendment reading


def test_locked_101r_full_replay_from_the_generators_matches_the_gap_exactly():
    cfg = load_cfg(str(ROOT / "config/scenario-default.toml"), 101, 7.0)
    st = A.replay_from_config(cfg)
    assert st["in_flight"] == MISSING_101R and not st["overflow_dropped"]


# ---- the Python replay equals the Node-RED gate, and /state reports the same numbers -----------------------------------

def _gate(cfg, seconds=3000, seed=1):
    inp = {"seed": seed, "seconds": seconds, "hz": 10, "cfg": cfg}
    out = subprocess.run(["node", str(ROOT / "tests/gate_harness.mjs")], input=json.dumps(inp),
                         capture_output=True, text=True, check=True, cwd=ROOT).stdout
    return json.loads(out)


def test_buffer_replay_equals_the_gate_including_overflow_and_the_state_endpoint():
    for cfg, seconds in (({"mean_up_s": 60, "mean_down_s": 40, "backfill_chunk_points": 100, "max_buffer_points": 10**9}, 3000),
                         ({"mean_up_s": 30, "mean_down_s": 400, "backfill_chunk_points": 100, "max_buffer_points": 500}, 3000),
                         ({"mean_up_s": 300, "mean_down_s": 100000, "backfill_chunk_points": 100, "max_buffer_points": 10**9}, 1500)):
        g = _gate(cfg, seconds)
        full = {"mean_up_s": 14400, "mean_down_s": 2400} | cfg
        trans = linkmodel.schedule(1, seconds, full["mean_up_s"], full["mean_down_s"])
        py = A.buffer_state((("temp", s, 10) for s in range(seconds)), trans, cfg["max_buffer_points"])
        assert py["buffered_now"] == g["bufPts"] == g["state"]["buffered_now"]
        assert py["in_flight"].get("temp", 0) == g["state"]["buffered_by"].get("temp", 0)
        assert py["overflow_dropped"].get("temp", 0) == g["state"]["dropped_by"].get("temp", 0) == g["n"]["dropped"]


def test_end_of_run_state_is_logged_from_the_run_and_a_dead_endpoint_does_not_lose_the_summary():
    class Resp:
        def __init__(self, j): self.j = j
        def raise_for_status(self): return self
        def json(self): return self.j

    class Http:
        def get(self, url):
            assert url.endswith("/state")
            return Resp({"up": False, "clock": 604800, "buffered_now": 271150, "n": {"dropped": 0},
                         "buffered_by": MISSING_101R, "dropped_by": {}})

    out = link_state_at_stop(Http(), "http://nr", EMITTED_101R)
    assert out["in_flight"] == MISSING_101R and out["overflow_dropped"] == {} and out["link_state"]["up"] is False

    class Dead:
        def get(self, url): raise OSError("down")
    assert link_state_at_stop(Dead(), "http://nr", EMITTED_101R) == {}


def test_expected_stored_uses_the_logged_counts_and_falls_back_to_the_replay():
    s = {"emitted": {"temp": 100}, "in_flight": {"temp": 30}, "overflow_dropped": {"temp": 5}}
    assert A.expected_stored(s) == {"temp": 65}
    assert A.expected_stored({"emitted": {"temp": 100}}, {"in_flight": {"temp": 30}, "overflow_dropped": {}}) == {"temp": 70}
