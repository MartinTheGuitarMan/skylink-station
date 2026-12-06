import argparse
import importlib.util
import json
from pathlib import Path

import pytest

from skylink.agent import alerts, minions

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("agent_eval", ROOT / "scripts" / "agent_eval.py")
ae = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ae)


def case(i, label, tag):
    return alerts.Case(id=i, stream="wind", second=0, label=label, kind="jump", context={"note": f"{tag}-{label}-{i}"})


def write(path, tag):
    cs = [case(f"c{i}-{lab}", lab, tag) for lab in alerts.LABELS for i in range(4)]   # ids collide across pools on purpose
    path.write_text(json.dumps([c.__dict__ for c in cs]))


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(ae, "OUT", tmp_path)
    return tmp_path


def build_args(seeds, locked):
    return argparse.Namespace(seeds=seeds, days=1, locked_final=locked)


def test_locked_build_refuses_dev_seeds(out):
    with pytest.raises(AssertionError, match="locked seeds 101-105 only"):
        ae.build(build_args("1,2,101", True))
    assert not list(out.iterdir())


def test_dev_build_refuses_locked_seeds(out):
    with pytest.raises(AssertionError, match="not for development"):
        ae.build(build_args("1,103", False))


def test_locked_build_writes_separate_file(out, monkeypatch):
    monkeypatch.setattr(alerts, "aggregate_series", lambda sd, days, streams: ({"wind": [0.0]}, None))
    monkeypatch.setattr(alerts, "edge_cases", lambda *a: ([case("x", "real_event", "L")], {"dropped": {}}))
    monkeypatch.setattr(alerts, "artefact_cases", lambda *a: [])
    write(out / "cases.json", "DEV")
    before = (out / "cases.json").read_text()
    ae.build(build_args("101,102", True))
    assert (out / "cases-locked.json").exists() and (out / "cases.json").read_text() == before


def run_args(run_id, locked, fewshot=1):
    return argparse.Namespace(models="m=fake", per_class=2, id=run_id, timeout=5, fewshot=fewshot, knowledge=None,
                              until=None, menus=False, locked_final=locked)


@pytest.fixture
def hints(monkeypatch):
    seen = []

    def mk(*a, **k):
        return minions.FakeTransport(lambda tool, args: (seen.append(args["hint"]), {"label": "real_event"})[1])
    monkeypatch.setattr(ae, "MinionsClient", mk)
    return seen


def test_locked_run_takes_examples_from_dev_pool_only(out, hints):
    write(out / "cases.json", "DEV")
    write(out / "cases-locked.json", "LOCK")
    ae.run(run_args("t", True))
    assert hints and all("DEV-" in h and "LOCK-" not in h for h in hints)
    r = json.loads((out / "t" / "result.json").read_text())
    assert r["locked_final"] is True and r["cases_file"] == "cases-locked.json"
    assert r["fewshot_source"] == "cases.json (dev seeds)"


def test_locked_run_needs_dev_cases_for_fewshot(out, hints):
    write(out / "cases-locked.json", "LOCK")
    with pytest.raises(SystemExit, match="dev cases"):
        ae.run(run_args("t", True))
    assert not hints


def test_locked_run_without_fewshot_needs_no_dev_cases(out, hints):
    write(out / "cases-locked.json", "LOCK")
    ae.run(run_args("t", True, fewshot=0))
    assert hints and all("Worked examples" not in h for h in hints)


def test_dev_run_unchanged(out, hints):
    write(out / "cases.json", "DEV")
    ae.run(run_args("t", False))
    r = json.loads((out / "t" / "result.json").read_text())
    assert not {"locked_final", "cases_file", "fewshot_source"} & set(r)
    assert all("Worked examples" in h and "DEV-" in h for h in hints)
