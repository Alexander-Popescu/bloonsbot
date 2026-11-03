"""Decision and fork logs (``bloonsim/decision/declog.py``, branch ``act-log``; docs/decision/DESIGN.md "Decision and
fork logs").

* schema round trip (records -> dict -> JSON -> records; plain and gzip JSONL writer / reader; version stamps);
* every key of the player's in-memory ``kill_trace`` / ``vuln_trace`` / ``spend_trace`` records is a field of the
  log's records (``ForkRecord.to_trace`` rebuilds the legacy dicts exactly; the key sets pin the maps);
* the fixtures of ``tests/decision/fixtures`` (the B3 boards with the bench rush, the ``test_spend`` boards), recorded
  by ``tools/replay_decisions.py --record``, replay byte-equal on 0 fork workers, on 8 fork workers and in a second
  process (the determinism rule of ACTION_SPACE_SCOPING §2.3);
* logging changes no decision (orders and traces equal with and without a sink) and costs under 2 % of the planted
  match's wall time (measured and printed);
* the evaluation harness writes ``<log_dir>/<game>.decisions.jsonl`` for every decision player when
  ``EvalConfig.log_dir`` is set.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bloonsim.decision.config import preset
from bloonsim.decision.declog import (KILL_MAP, ROLES, VULN_MAP, DecisionRecord, FileSink, ForkRecord, JsonlWriter,
                                      MemorySink, PositionRecord, canonical_json, clean, diff_records, read_log,
                                      strip_volatile, typed, versions)

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
FIXTURES = Path(__file__).with_name("fixtures")
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import replay_decisions as rd  # noqa: E402  (tools/replay_decisions.py: the positions and the replay)

KILL_SAMPLE = {"tick": 100, "round": 10, "cash": 1200.0, "think": "kill", "opp_lives": 150, "plans_total": 12,
               "cash_regime": "eco", "plan": "4xZebraGroup1|allout", "cost": 1000.0, "rbe": 400, "level": 1,
               "verdict": "kill", "lives_before": 150, "lives_taken": 150, "leak_tick": 130, "death_tick": 400,
               "ticks": 300, "sends": 4, "bought": 4, "rejected": [], "reactions": {"all": "kill"}, "robust": True,
               "note": "", "escalated": "", "reaction_delay": 72, "defender": [[120, "up"]]}
VULN_SAMPLE = {"tick": 100, "round": 10, "opp_cash": 2200.5, "armed": "none", "safe": False, "baseline_lost": 2,
               "tolerance": 15, "cash_regime": "banking:3", "mode": "hold", "rush_event": 90,
               "plan": "16xPinkGroup1|allout|boost:first", "cost": 1500.0, "rbe": 160, "set": "tower_boost",
               "verdict": "held", "lives_lost": 3, "leak_tick": 140, "death_tick": None, "ticks": 900, "bought": 16,
               "rejected": [], "reactions": [[120, "tower_boost"]], "note": "", "escalated": "", "eco": 2,
               "offset": 6, "offsets": [[0, "held", 1], [6, "held", 3]], "unjudged_offsets": [18, 36]}


# ------------------------------------------------------------------------------------------------------------------
# schema
# ------------------------------------------------------------------------------------------------------------------

def test_fork_record_round_trip_and_legacy_maps():
    for kind, sample in (("kill", KILL_SAMPLE), ("vuln", VULN_SAMPLE)):
        fr = ForkRecord.from_trace(kind, sample, ids={"fork_id": 1, "query_id": f"{kind}@100", "decision_id": "t100"},
                                   versions={"compute_hash": "x", "base_state_hash": 7})
        assert fr.to_trace() == sample and not fr.extra
        assert fr.ids["role"] == ("kill" if kind == "kill" else "event") and fr.ids["role"] in ROLES
        assert fr.question["rng_sample"] == 0 and fr.question["rng_knob"] == "reference"
        again = ForkRecord.from_dict(json.loads(canonical_json(fr.to_dict())))
        assert again.to_trace() == sample and again.to_dict() == clean(fr.to_dict())
    # an unmapped finder key survives in ``extra`` (nothing is lost; the key-set test below pins today's maps)
    fr = ForkRecord.from_trace("kill", {**KILL_SAMPLE, "new_key": 3})
    assert fr.extra == {"new_key": 3} and fr.to_trace()["new_key"] == 3
    assert ForkRecord.role_of("kill", {"think": "curve:none"}) == "curve"
    assert ForkRecord.role_of("vuln", {"mode": "survive"}) == "survive"
    assert ForkRecord.role_of("vuln", {"mode": "race"}) == "race"
    # the fixed field names of §2.5
    q = ForkRecord.from_trace("vuln", VULN_SAMPLE).question
    assert q["plan"]["key"] == VULN_SAMPLE["plan"] and q["reaction_set"] == "tower_boost" and q["start_offset"] == 6
    assert q["attacker_cash"] == 2200.5 and q["tolerance"] == 15


def test_decision_and_position_records_round_trip(tmp_path):
    dec = DecisionRecord(ids={"match_id": "m", "decision_id": "t12", "tick": 12}, versions={"compute_hash": "c"},
                         state={"tick": 12, "me": {"cash": 1.5}}, thinks=[{"kind": "kill", "wall_ms": 3.0}],
                         choices={"emitted": [], "holds": []}, options=[{"event": "start", "kind": "fix"}],
                         status={"threat_status": "safe"}, latency={"act_wall_ms": 4.2}, spend=None)
    d = json.loads(canonical_json(dec.to_dict()))
    assert DecisionRecord.from_dict(d).to_dict() == d and d["type"] == "decision"
    pos = PositionRecord(kind="b3", map="park", side=1, params={"board": "base"}, config={"seed": 1}, tick=100)
    pd = json.loads(canonical_json(pos.to_dict()))
    assert PositionRecord.from_dict(pd).to_dict() == pd and pos.name == "b3:base"
    # writer / reader, plain and gzip; the fixture form nulls the volatile fields and drops per-record versions
    recs = [{"type": "header", "schema": 1, "versions": {"a": 1}, "match": {"match_id": "m"}}, dec.to_dict(),
            ForkRecord.from_trace("kill", KILL_SAMPLE, versions={"v": 1}).to_dict()]
    for name in ("log.jsonl", "log.jsonl.gz"):
        with JsonlWriter(tmp_path / name) as w:
            for r in recs:
                w.write(r)
        back = read_log(tmp_path / name)
        assert back == [clean(r) for r in recs]
        t = typed(back)
        assert t["header"]["match"] == {"match_id": "m"} and len(t["decisions"]) == 1 and len(t["forks"]) == 1
    # a live reader (overlay, session report) sees a decision the moment it is written: one flush per decision row
    # (header / summary too), the fork rows ride along with the next one; gzip via a sync flush (no end marker yet)
    fork = recs[2]
    for name in ("live.jsonl", "live.jsonl.gz"):
        w = JsonlWriter(tmp_path / name)
        w.write(recs[0])
        assert read_log(tmp_path / name, live=True) == [clean(recs[0])]
        w.write(fork)
        assert read_log(tmp_path / name, live=True) == [clean(recs[0])]  # a fork row alone: not flushed
        w.write(recs[1])
        assert read_log(tmp_path / name, live=True) == [clean(r) for r in recs[:1] + [fork, recs[1]]]
        w.close()
        assert read_log(tmp_path / name) == [clean(r) for r in recs[:1] + [fork, recs[1]]]
    gz = tmp_path / "cut.jsonl.gz"  # a cut tail: live stops quietly, the strict reader still raises
    w = JsonlWriter(gz)
    w.write(recs[1])
    with pytest.raises(EOFError):
        read_log(gz)
    w.close()
    plain = tmp_path / "cut.jsonl"
    plain.write_text(canonical_json(clean(recs[1])) + "\n" + '{"type": "fo', encoding="utf-8")
    assert read_log(plain, live=True) == [clean(recs[1])]
    with JsonlWriter(tmp_path / "fix.jsonl", volatile=False) as w:
        for r in recs:
            w.write(r)
    fixed = read_log(tmp_path / "fix.jsonl")
    assert fixed[0]["versions"] == {"a": 1} and fixed[0]["volatile"] is False
    assert fixed[1]["versions"] is None and fixed[1]["latency"]["act_wall_ms"] is None
    assert fixed[1]["thinks"][0]["wall_ms"] is None and fixed[2]["versions"] is None
    assert strip_volatile({"a": {"wall_ms": 2, "b": [{"worker": 1, "c": 3}]}}) == \
        {"a": {"wall_ms": None, "b": [{"worker": None, "c": 3}]}}
    # diffs: volatile and version differences are not differences; a leaf change is
    other = [dict(recs[0], versions={"a": 2}), dict(recs[1], latency={"act_wall_ms": 9.9}), recs[2]]
    assert diff_records(recs, other) == []
    changed = [recs[0], dict(recs[1], status={"threat_status": "unsafe"}), recs[2]]
    assert any("status.threat_status" in d for d in diff_records(recs, changed))


def test_version_stamps():
    v = versions(preset("default"))
    assert set(v) >= {"behaviour_hash", "compute_hash", "opponent_model_hash", "engine", "code_commit", "schema"}
    assert len(v["behaviour_hash"]) == 16 and len(v["compute_hash"]) == 16 and len(v["opponent_model_hash"]) == 16
    assert "semantics_v1" in v["engine"] and "build" in v["engine"] and isinstance(v["code_commit"], str)
    assert v == versions(preset("default"))
    compute_only = versions(preset("default,kill_finder_forks=8"))
    assert compute_only["compute_hash"] != v["compute_hash"] and compute_only["behaviour_hash"] == v["behaviour_hash"]
    behaviour = versions(preset("default,kill_save_payouts=3"))
    assert behaviour["behaviour_hash"] != v["behaviour_hash"] and behaviour["compute_hash"] != v["compute_hash"]
    assert behaviour["opponent_model_hash"] == v["opponent_model_hash"]


# ------------------------------------------------------------------------------------------------------------------
# the planted B3 position (module-level: one recorded run shared by the tests below)
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def b3_run(gd, tmp_path_factory):
    """``b3:base`` played once with a file sink (volatile fields kept): (player, records, play wall seconds)."""
    import test_vulnfinder as tv

    tv.board(gd, "base")  # the board build is not the logged match
    pos = rd.position_spec("b3:base")
    path = tmp_path_factory.mktemp("declog") / "b3_base.jsonl"
    sink = FileSink(path)
    t0 = time.perf_counter()
    p = rd.play_position(pos, gd, sink)
    wall = time.perf_counter() - t0
    return p, read_log(path), wall


@pytest.mark.needs_game_data
def test_every_legacy_trace_key_is_in_the_records(b3_run):
    p, records, _ = b3_run
    t = typed(records)
    forks = t["forks"]
    assert p.kill_trace and p.vuln_trace and p.spend_trace and p.thinks, "the position exercises both finders"
    assert len(forks) == len(p.kill_trace) + len(p.vuln_trace) == p.log.n_forks
    kills = [f for f in forks if f.kind == "kill"]
    vulns = [f for f in forks if f.kind == "vuln"]
    assert [f.to_trace() for f in kills] == clean(p.kill_trace)
    assert [f.to_trace() for f in vulns] == clean(p.vuln_trace)
    assert not any(f.extra for f in forks)
    # the maps cover exactly the finders' keys of today (a new key lands in ``extra`` and fails here)
    assert {k for r in p.kill_trace for k in r} == set(KILL_MAP)
    assert {k for r in p.vuln_trace for k in r} == set(VULN_MAP)
    assert {f.ids["role"] for f in forks} <= set(ROLES) and {"kill", "threat"} <= {f.ids["role"] for f in forks}
    # every fork carries the version stamps, the belief state's hash, the rng sample and its query / decision ids
    for f in forks:
        assert isinstance(f.versions["base_state_hash"], int) and f.versions["compute_hash"]
        assert f.question["rng_sample"] == 0 and f.ids["query_id"].endswith(f"@{f.context['tick']}")
        assert f.ids["decision_id"] == f"t{f.context['tick']}" and f.order["prior_rank"] >= 0
    # the spend decision's records, verbatim, and every think
    decs = t["decisions"]
    assert [d.spend for d in decs if d.spend] == clean(p.spend_trace)
    assert sum(len(d.thinks) for d in decs) == len(p.thinks)
    think_ids = {th["query_id"] for d in decs for th in d.thinks}
    assert {f.ids["query_id"] for f in forks} <= think_ids
    # the state block and the status group
    d0 = next(d for d in decs if d.thinks)
    assert d0.state["me"]["board"] and d0.state["them"]["cash_est"]["regime"] and d0.state["round"] == 10
    assert set(d0.status) >= {"threat_status", "kill_hot", "responding", "danger_until", "need", "kill_hold",
                              "kill_pending", "counter", "kill_order"}
    assert records[0]["type"] == "header" and records[-1]["type"] == "summary"
    assert records[0]["position"]["kind"] == "b3" and records[-1]["spend_stats"] == p.spend_stats
    # option rows (ALPHAGO §2b): a fix starts with the verdict that gated it (the FixNeed's GateRef: the report's
    # think, "held") and the failing plans, and ends with its outcome; the rows are the player's own
    rows = [o for d in decs for o in d.options]
    starts = [o for o in rows if o["event"] == "start" and o["kind"] == "fix"]
    ends = [o for o in rows if o["event"] == "end" and o["kind"] == "fix"]
    assert starts and ends
    assert all(o["gate"]["query_id"].startswith(("threat@t", "event@t")) and o["gate"]["verdict"] == "held"
               and o["gate"]["plans"] and o["key"].startswith("fix:") and o["params"]["needed_by"] for o in starts)
    assert all(o["outcome"] == "bought" or o["outcome"].startswith(("dropped: ", "replaced by ")) for o in ends)
    assert [(o["tick"], o["event"], o["key"]) for o in rows] == \
        [(o["tick"], o["event"], o["key"]) for o in p.option_log]


@pytest.mark.needs_game_data
def test_candidates_choices_and_holds_come_from_the_arbiter(b3_run, gd):
    """Branch ``act-candidates``: every decision record of a planted match with purchases lists the arbiter's
    candidates (kind, key, cost, source, gate, score, rank), every emitted action carries its gate and every hold
    its reason and source; the rows equal the player's capped ``spend_records`` where those exist."""
    p, records, _ = b3_run
    decs = typed(records)["decisions"]
    assert decs and any(d.choices["emitted"] for d in decs), "the position buys something"
    kinds_seen: set[str] = set()
    for d in decs:
        assert d.candidates, d.ids
        for i, c in enumerate(d.candidates):
            assert {"kind", "key", "cost", "source", "gate", "score", "rank", "open"} <= set(c) and c["rank"] == i
            if c["kind"] in ("fix", "send_plan", "reaction", "line_step", "eco_send"):
                assert set(c["gate"]) == {"kind", "query_id", "verdict"}, c
        for e in d.choices["emitted"]:
            assert e["kind"] != "collect" and e["actions"] and e["gate"] and set(e["gate"]) == {"kind", "query_id", "verdict"}
            kinds_seen.add(e["kind"])
        for h in d.choices["holds"]:
            assert h["reason"] in ("fix", "kill", "reserve", "pending", "order", "step", "need") and h["source"]
            assert {"amount", "until", "reason", "source", "gate"} <= set(h)
    assert kinds_seen & {"fix", "line_step", "eco_send", "reaction", "send_plan"}, kinds_seen
    by_tick = {d.ids["tick"]: d for d in decs}
    for row in p.spend_records:
        d = by_tick[row["tick"]]
        assert d.candidates == clean(row["candidates"])
        assert d.choices["emitted"] == clean([c for c in row["choices"] if c["kind"] != "collect"])
        assert d.choices["holds"] == clean(row["holds"]) and d.choices["eco_held"] == row["eco_held"]
    # the spend board: the fix candidate, its hold (reason fix, source = the fix label, gated by the report), then
    # the purchase through the FixAction with the same gate
    decs = typed(rd.record("spend:fixhold", gd))["decisions"]
    fix = decs[0].candidates[0]
    assert fix["kind"] == "fix" and fix["key"] == "fix:new:Bloonchi" and fix["open"] is False
    assert fix["gate"]["kind"] == "fix" and fix["gate"]["verdict"] == "held" and fix["gate"]["query_id"].startswith("threat@t")
    hold = decs[0].choices["holds"][0]
    assert hold["reason"] == "fix" and hold["source"] == "new:Bloonchi" and hold["gate"] == fix["gate"]
    bought = decs[-1].choices["emitted"][0]
    assert bought["kind"] == "fix" and bought["gate"] == fix["gate"] and bought["actions"] == ["PlaceTower"]
    assert [c["kind"] for c in decs[-1].candidates][:1] == ["fix"] and decs[-1].candidates[0]["open"] is False


@pytest.mark.needs_game_data
def test_fixtures_replay_byte_equal(gd, b3_run):
    """Every fixture replays to the same lines (volatile fields nulled, per-record versions dropped)."""
    _, base_records, _ = b3_run
    files = sorted(FIXTURES.glob("decisions_*.jsonl*"))
    assert len(files) >= 5, files
    for path in files:
        orig = read_log(path)
        pos = PositionRecord.from_dict(orig[0]["position"])
        if pos.name == "b3:base:default:8.0":
            new = base_records
        else:
            sink = MemorySink(volatile=False)
            rd.play_position(pos, gd, sink)
            new = sink.records
        diffs = diff_records(orig, new)
        assert not diffs, (path.name, diffs[:10])
        from bloonsim.decision.declog import _fixture_form

        want = [canonical_json(r) for r in orig]
        got = [canonical_json(_fixture_form(r)) for r in new]
        # the header's versions / compute are informational (they move with every commit): compared above on
        # match + position only; every other line is byte-equal
        assert got[1:] == want[1:], path.name


@pytest.mark.needs_game_data
def test_same_records_on_eight_fork_workers(gd, b3_run):
    _, records, _ = b3_run
    sink = MemorySink()
    p = rd.play_position(rd.position_spec("b3:base"), gd, sink, workers=8)
    assert p.log.n_forks == typed(records)["forks"].__len__()
    diffs = diff_records(records, sink.records)
    assert not diffs, diffs[:10]


@pytest.mark.needs_game_data
def test_same_records_in_a_second_process(gd, b3_run, tmp_path):
    _, records, _ = b3_run
    out = tmp_path / "b3_other_process.jsonl"
    cmd = [sys.executable, str(TOOLS / "replay_decisions.py"), "--record", "b3:base", "--out", str(out)]
    res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=900)
    assert res.returncode == 0, res.stderr[-2000:]
    diffs = diff_records(records, read_log(out))
    assert not diffs, diffs[:10]


@pytest.mark.needs_game_data
def test_logging_changes_no_decision_and_costs_under_two_percent(gd, b3_run):
    p_logged, records, wall = b3_run
    log_wall = p_logged.log.wall_s
    frac = log_wall / wall
    print(f"\ndecision log overhead: {log_wall * 1e3:.0f} ms of {wall:.1f} s = {100 * frac:.2f} % "
          f"({p_logged.log.n_decisions} decisions, {p_logged.log.n_forks} forks, "
          f"{sum(len(canonical_json(r)) for r in records) / 1024:.0f} KB)")
    assert frac < 0.02, f"log overhead {100 * frac:.2f} %"
    plain = rd.play_position(rd.position_spec("b3:base"), gd, None)
    assert plain.log is None
    assert plain.orders == p_logged.orders
    assert plain.kill_trace == p_logged.kill_trace and plain.vuln_trace == p_logged.vuln_trace
    assert plain.spend_trace == p_logged.spend_trace and plain.spend_stats == p_logged.spend_stats
    assert [t.outcome for t in plain.thinks] == [t.outcome for t in p_logged.thinks]


@pytest.mark.needs_game_data
def test_spend_positions_log_holds_and_option_outcomes(gd):
    recs = rd.record("spend:fixhold", gd)
    decs = typed(recs)["decisions"]
    # eco is held for the fix on every decision: held money twice, then the purchase (eco still held while buying)
    assert [d.spend["eco_held"] for d in decs] == ["fix", "fix", "fix"]
    assert [bool(d.spend["held"]) for d in decs] == [True, True, False]
    assert decs[0].choices["holds"][0]["reason"] == "fix" and decs[0].choices["holds"][0]["amount"] == 600.0
    assert decs[-1].choices["emitted"][0]["actions"] == ["PlaceTower"] and decs[-1].choices["holds"] == []
    rows = [o for d in decs for o in d.options]
    assert [(o["event"], o["kind"], o["key"]) for o in rows] == [("start", "fix", "fix:new:Bloonchi"),
                                                                 ("end", "fix", "fix:new:Bloonchi")]
    assert rows[0]["gate"]["plans"] == ["1xBFBGroup1|allout|boost:first"] and rows[1]["outcome"] == "bought"
    assert rows[0]["gate"]["verdict"] == "held" and rows[0]["params"]["needed_by"] == 212 and rows[1]["cost"] == 600.0
    recs = rd.record("spend:dropped", gd)
    rows = [o for d in typed(recs)["decisions"] for o in d.options]
    assert rows[-1]["event"] == "end" and rows[-1]["outcome"].startswith("dropped: the report at t")


@pytest.mark.needs_game_data
def test_harness_writes_decision_logs(gd, tmp_path):
    import dataclasses

    from bloonsim.eval.harness import EvalConfig, evaluate

    cfg = EvalConfig(bot="search:off", opponent="br:greedy", maps=("park",), seed=5, rounds=4, max_games=2, batch=2,
                     workers=0, sprt_stop=False, log_dir=str(tmp_path))
    s = evaluate(cfg, gd)
    assert len(s["records"]) == 2
    files = sorted(p.name for p in tmp_path.glob("*.decisions.jsonl"))
    assert files == ["g0_park_bot0.decisions.jsonl", "g0_park_bot0_opp.decisions.jsonl",
                     "g1_park_bot1.decisions.jsonl", "g1_park_bot1_opp.decisions.jsonl"], files
    for name in files:
        recs = read_log(tmp_path / name)
        assert recs[0]["type"] == "header" and recs[-1]["type"] == "summary"
        assert recs[0]["match"]["match_id"] == name.split(".")[0] and recs[0]["match"]["seed"]
        assert set(recs[0]["versions"]) >= {"behaviour_hash", "compute_hash", "opponent_model_hash", "engine",
                                            "code_commit"}
        decs = typed(recs)["decisions"]
        assert decs and all(d.versions["compute_hash"] == recs[0]["versions"]["compute_hash"] for d in decs)
        assert all(d.ids["seed"] == recs[0]["match"]["seed"] for d in decs)
        assert "spot_margin" not in recs[0]  # [live-log-gaps] harness players place with margin 0: no key
    # the same games without a log directory: identical outcomes (the log changes no decision)
    s2 = evaluate(dataclasses.replace(cfg, log_dir=None), gd)
    key = ("winner", "end_tick", "bot_lives", "opp_lives", "state_hash")
    assert [tuple(r[k] for k in key) for r in s["records"]] == [tuple(r[k] for k in key) for r in s2["records"]]


def test_header_carries_the_spot_margin_only_when_nonzero(tmp_path):
    """[live-log-gaps] The live bot places with ``SPOT_MARGIN_PX`` (``live.loop.make_search_player(spot_margin=)``):
    the header says so, so a replay of the log can build the same player; margin 0 (every harness player) writes no
    key, the header is the one written before the key existed; ``spot_margin_of`` reads it back from a path, a
    record list or the header (0.0 when absent)."""
    from types import SimpleNamespace

    from bloonsim.decision.declog import DecisionLogger, spot_margin_of
    from bloonsim.players.scripted import SPOT_MARGIN_PX

    info = SimpleNamespace(map_name="park", player=0, my_map_side="left")
    heads = {}
    for margin in (0.0, SPOT_MARGIN_PX):
        sink = MemorySink()
        DecisionLogger(sink, preset("default"), match_id="m", seed=1).begin(
            info, SimpleNamespace(name="search:default", spot_margin=margin))
        heads[margin] = sink.records[0]
    assert heads[0.0]["type"] == "header" and "spot_margin" not in heads[0.0]
    assert heads[SPOT_MARGIN_PX]["spot_margin"] == SPOT_MARGIN_PX == 8.0
    # the margin is the only difference; a player without the attribute (a mock) writes none either
    assert {k: v for k, v in heads[SPOT_MARGIN_PX].items() if k != "spot_margin"} == heads[0.0]
    sink = MemorySink()
    DecisionLogger(sink, preset("default"), match_id="m").begin(info, SimpleNamespace(name="x"))
    assert "spot_margin" not in sink.records[0]
    # reading it back
    path = tmp_path / "dec.jsonl.gz"
    with FileSink(path) as w:
        w.write(heads[SPOT_MARGIN_PX])
        w.write({"type": "summary"})
    assert spot_margin_of(path) == spot_margin_of(read_log(path)) == spot_margin_of(heads[SPOT_MARGIN_PX]) == 8.0
    assert spot_margin_of([heads[0.0]]) == spot_margin_of(heads[0.0]) == spot_margin_of([]) == 0.0
