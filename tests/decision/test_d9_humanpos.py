"""D9 human positions (``bloonsim/trace/humanpos.py``; ROADMAP D9, ALPHAGO §3 stage 6) on a planted headless match
whose rushes and outcomes are known (``tests/decision/_d9_planted.py``: a held red rush, a natural leak, a blue rush
the defender dies after), exported with ``trace.sim_export`` and read back through the D5 pipeline.

* the builder finds both planted rushes (sends as scripted) and the leak, with the outcome the exported match had;
* the replay's states equal a direct run of the match at the position ticks, and every position is reproducible;
  delaying one placement makes the first divergence that placement's frame (the same frame ``trace.diff`` reports)
  and disqualifies exactly the positions after it, with the cause recorded;
* the labels (``run_forks`` with the recorded plan) equal a direct ``find_kill`` / ``find_vulnerabilities`` call on
  the same (plan, reaction set), inline and on a pool, and are valid ``declog.ForkRecord`` batch records;
* the judgement: the held rush agrees for both finders, the blue rush is a kill-finder disagreement of cause
  ``horizon`` (the rush takes 120 of 137 lives inside the fork's window; natural round 5 finishes the defender after
  it), the leak is seen by the baseline fork; the report and the test-set file round-trip.
"""

from __future__ import annotations

import json

import pytest

from bloonsim.trace import humanpos as H
from tests.decision import _d9_planted as P

pytestmark = pytest.mark.needs_game_data


@pytest.fixture(scope="module")
def planted(gd, tmp_path_factory):
    path, m = P.export(gd, tmp_path_factory.mktemp("d9") / "btdb_planted_park_Assault_m1.btrace")
    return path, m


@pytest.fixture(scope="module")
def build(planted):
    path, _ = planted
    return H.build_trace(path, "planted", sha=False)


@pytest.fixture(scope="module")
def labels(build):
    return H.label_positions(build)


def _line(build, eid):
    return next(x for x in build.lines if x["human"]["id"] == eid)


# ------------------------------------------------------------------------------------------------------------------
# pure helpers
# ------------------------------------------------------------------------------------------------------------------

def test_outcome_classes_and_leak_episodes():
    lives = [[1, 150], [100, 148], [130, 140], [900, 139], [2000, 0]]
    o = H.outcome(lives, 50, 1000, 1)
    assert (o["class"], o["lives_before"], o["lives_after"], o["lives_lost"], o["died"]) == ("leaked", 150, 139, 11,
                                                                                             False)
    assert o["leak_tick"] == 99 and o["death_tick"] is None and o["window"] == [50, 999]
    assert o["lives"] == [[99, 148], [129, 140], [899, 139]]
    assert H.outcome(lives, 50, 2000, 1)["class"] == "lethal" and H.outcome(lives, 50, 2000, 1)["death_tick"] == 1999
    assert H.outcome(lives, 200, 800, 1)["class"] == "held"
    # drops closer than the gap are one episode; a rise is not a drop
    assert H.leak_episodes(lives, gap=600) == [(100, 130, 10), (900, 900, 1), (2000, 2000, 139)]
    assert H.leak_episodes([[1, 10], [5, 12], [7, 11]], gap=600) == [(7, 7, 1)]


# ------------------------------------------------------------------------------------------------------------------
# the builder
# ------------------------------------------------------------------------------------------------------------------

def test_planted_rushes_and_leak_found_with_their_outcomes(build, planted):
    _, m = planted
    ids = [(x["human"]["id"], x["tick"], x["human"]["attacker"], x["human"]["defender"]) for x in build.lines]
    assert ids == [("rush00", 1900, 1, 0), ("leak00", 3730, 0, 1), ("rush01", 4400, 0, 1)]
    off = build.info["offset"]
    for (p, bs, t0, n, gap), eid in zip(P.RUSHES, ("rush00", "rush01")):
        h = _line(build, eid)["human"]
        assert [(s["tick"], s["bloonset"], s["camo"], s["regrow"]) for s in h["sends"]] == \
            [(t0 + k * gap, bs, False, False) for k in range(n)]
        assert all(s["queued"] and s["head"] is not None and s["end"] > s["head"] for s in h["sends"])
        assert h["boost"] is None and h["powers_not_played"] == [] and h["extra_sends"] == 0
        assert _line(build, eid)["source"]["frame"] == t0 - 1 + off
    r0, r1, lk = (_line(build, e)["human"] for e in ("rush00", "rush01", "leak00"))
    # the held red rush: player 0 ends the match on 150 lives
    assert m.state.players[0].lives == 150
    assert (r0["outcome"]["class"], r0["outcome"]["lives_lost"], r0["cost"]) == ("held", 0, 350.0)
    # player 0's second Bloonchipper (tick 2300) is its reaction to the red rush
    assert r0["reaction"]["responses"] == 1 and r0["reaction"]["response"][0]["type"] == "PlaceTower"
    assert r0["reaction"]["delay"] == 2300 - r0["reaction"]["first_spawn"]
    # the lethal blue rush: player 1 dies at the match's end tick
    assert m.result is not None and m.result.reason == "lives" and m.state.players[1].lives == 0
    o = r1["outcome"]
    assert (o["class"], o["died"], o["lives_before"], o["lives_after"]) == ("lethal", True, 137, 0)
    assert o["death_tick"] == m.result.tick
    # the leak: natural round 4 on player 1's single Apprentice, 13 lives, LEAK_LEAD_TICKS before the first one
    assert (lk["event"], lk["outcome"]["lives_lost"], lk["sends"]) == ("leak", 13, [])
    assert lk["outcome"]["leak_tick"] == 3730 + H.LEAK_LEAD_TICKS
    assert all(x["human"]["reproducible"] and x["human"]["native"] is None for x in build.lines)
    assert build.replay["diverged"] is False and len(build.states) == 3
    # the recorded plan: the sends at their stamps, the waves' recorded spawn ticks, the engine's prices
    pid = H.position_id_of(_line(build, "rush00"))
    plan = build.plans[pid]
    assert plan.purchase_ticks == tuple(1900 + 40 * k for k in range(14)) and plan.tick0 == 1900
    assert plan.composition == (("RedGroup1", 14),) and plan.cost == 350.0 and plan.spacing == "recorded"
    assert plan.first_spawn_tick == r0["sends"][0]["head"] and len(plan.wave_pops) == 14
    assert build.plans[H.position_id_of(_line(build, "leak00"))] is None


def _canonical(ms, gd):
    """Both fields of ``ms`` in the diff's canonical form (positions, not ids: two placements of one tick may get
    their ids in another order in the replay than in the script)."""
    from bloonsim.trace.sim_export import SimExporter, sim_frames
    from bloonsim.trace.view import Names, canonical

    ex = SimExporter(gd)
    frames = sim_frames(ex, ms)
    return [canonical(fr, Names(ex.tower_names, ex.power_names, 0, 1), None) for fr in frames]


def test_replayed_states_equal_the_match_and_fork_config_is_a_participants(gd, build):
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state
    from bloonsim.trace.view import compare

    want = {x["tick"]: H.position_id_of(x) for x in build.lines}
    m = Match.new(P.config(), gd)
    sc = P.script()
    seen = {}
    while m.state.tick <= max(want):
        if m.state.tick in want:
            seen[m.state.tick] = clone_state(m.state, drop_events=True)
        for p, a in sc.get(m.state.tick, ()):
            m.submit(p, [a], at_tick=m.state.tick)
        m.step()
    for t, pid in want.items():
        fs = build.states[pid]
        assert fs.tick == t and not fs.config.spectator and fs.config.local_slot is None
        for a, b in zip(_canonical(fs, gd), _canonical(seen[t], gd), strict=True):
            assert list(compare(a, b, tol=0.0)) == [], t
        assert [p.cash for p in fs.players] == [p.cash for p in seen[t].players]
        assert [p.lives for p in fs.players] == [p.lives for p in seen[t].players]


def test_reproducibility_rule_on_a_perturbed_replay(gd, planted):
    from bloonsim.match.actions import PlaceTower
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import inputs as I

    path, _ = planted
    ctx = DS.open_context(path)
    _rec, inp = DS.extract(path, ctx)
    acts, _ = I.from_json(inp)
    # delay player 0's second placement (stamp 2300) by 10 ticks
    i = next(k for k, a in enumerate(acts) if isinstance(a.action, PlaceTower) and a.player == 0 and a.tick == 2300)
    acts[i] = I.TimedAction(2310, 0, acts[i].action)
    b = H.build_trace(path, "planted", ctx=ctx, actions=acts, sha=False)
    rep = DS.replay(ctx, acts, ignore=H.REPLAY_IGNORE)
    assert rep.diverged and b.replay["diverged"] and b.replay["divergence"]["frame"] == rep.tick == 2300 + ctx.offset
    by = {x["human"]["id"]: x["human"] for x in b.lines}
    assert by["rush00"]["reproducible"] is True and by["rush00"]["diverged_in_window"] is True
    assert by["rush00"]["window_divergence"]["frame"] == rep.tick
    for eid in ("leak00", "rush01"):
        h = by[eid]
        assert h["reproducible"] is False and h["divergence"]["frame"] == rep.tick
        assert h["divergence"]["slot"] == rep.slot and h["divergence"]["path"] == rep.first.path
    assert set(H.position_id_of(x) for x in b.lines if x["human"]["reproducible"]) == set(b.states)
    j = H.judge(next(x for x in b.lines if x["human"]["id"] == "rush01"), [])
    assert j["kill"]["status"] == j["vuln"]["status"] == "unjudged" and j["kill"]["cause"] == "unreproducible"


# ------------------------------------------------------------------------------------------------------------------
# the labeller
# ------------------------------------------------------------------------------------------------------------------

def test_labels_are_batch_fork_records_equal_to_direct_finder_calls(gd, build, labels):
    from bloonsim.decision.declog import KILL_MAP, VULN_MAP, ForkRecord
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.decision.killfinder import KillBudget, find_kill
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    recs, errors = labels
    assert errors == []
    by_key = {}
    for r in recs:
        fr = ForkRecord.from_dict(r)
        assert fr.to_dict() == r and fr.ids["role"] == "batch" and fr.answer["source"] == "batch"
        assert set(fr.to_trace()) == set(KILL_MAP if fr.kind == "kill" else VULN_MAP)
        p = r["question"].get("plan")
        by_key[(r["ids"]["position_id"], r["kind"], p["key"] if p else "baseline", r["question"]["reaction_set"])] = r
    assert len(by_key) == len(recs)
    for eid in ("rush00", "rush01"):
        line = _line(build, eid)
        pid, d = H.position_id_of(line), line["human"]["defender"]
        ms, plan = build.states[pid], build.plans[pid]
        cash = float(ms.players[1 - d].cash)
        # the kill finder from the attacker's side
        res = find_kill(ms, d, [plan], KillBudget(max_forks=10 ** 6, refine_forks=0, stop_at_first_robust=False,
                                                  prune_margin=None, cost_prune=False),
                        gd=gd, attacker_cash=cash, executor=InProcessExecutor())
        (v,) = res.evaluated
        r = by_key[(pid, "kill", plan.key, "none")]
        a = r["answer"]
        assert (a["verdict"], a["lives_taken"], a["leak_tick"], a["death_tick"], a["ticks"]) == \
            (v.verdict, v.lives_taken, v.leak_tick, v.death_tick, v.ticks)
        assert r["question"]["side"] == 1 - d and r["question"]["attacker_cash"] == round(cash, 2)
        for name, verdict in v.reactions.items():
            if verdict != "kill*":
                assert by_key[(pid, "kill", plan.key, name)]["answer"]["verdict"] == verdict
        assert by_key[(pid, "kill", "baseline", "baseline")]["answer"]["leak_tick"] == res.natural_leak
        # the vulnerability finder from the defender's side
        tol = int(int(ms.players[d].lives) * 0.10)
        rep = find_vulnerabilities(ms, d, [plan], ReactionPolicy(gd, d, ReactionConfig()),
                                   VulnBudget(max_forks=10 ** 6, prune=False), gd=gd, opp_cash=cash, tolerance=tol,
                                   executor=InProcessExecutor())
        n = 0
        for row in rep.trace:
            if row.get("escalated") or row.get("offset"):
                continue
            rr = by_key.get((pid, "vuln", row["plan"], row["set"]))
            if rr is None:
                assert row["set"] not in ("none", "baseline"), row
                continue
            n += 1
            a = rr["answer"]
            assert (a["verdict"], a["lives_lost"], a["leak_tick"], a["death_tick"], a["ticks"]) == \
                (row["verdict"], row["lives_lost"], row["leak_tick"], row["death_tick"], row["ticks"]), row
        assert n >= 2
        assert by_key[(pid, "vuln", "baseline", "baseline")]["answer"]["lives_lost"] == rep.baseline_lost


def test_labels_inline_equal_pool(build, labels):
    from bloonsim.decision.declog import strip_volatile

    inline, _ = labels
    pooled, errors = H.label_positions(build, workers=2)
    assert errors == []
    assert [strip_volatile(r, versions=True) for r in pooled] == [strip_volatile(r, versions=True) for r in inline]


def test_human_units_are_installed_only_for_the_call(build):
    from bloonsim.match import forks as FK

    orig = FK._units
    with H._human_units({}):
        assert FK._units is not orig
    assert FK._units is orig


# ------------------------------------------------------------------------------------------------------------------
# judgement, report and files
# ------------------------------------------------------------------------------------------------------------------

def test_judgement_and_report(build, labels, tmp_path):
    recs, errors = labels
    rep = H.agreement_report(build.lines, recs, errors=errors)
    by = {r["id"]: r for r in rep["positions"]}
    assert (by["rush00"]["kill"]["status"], by["rush00"]["kill"]["predicted"]) == ("agree", "survives")
    assert (by["rush00"]["vuln"]["status"], by["rush00"]["vuln"]["predicted"]) == ("agree", "held")
    k = by["rush01"]["kill"]
    assert (k["status"], k["predicted"], k["recorded"], k["cause"]) == ("disagree", "survives", "lethal", "horizon")
    assert k["none"]["verdict"] == "held" and k["none"]["lives_taken"] > 100
    assert by["rush01"]["vuln"]["status"] == "agree" and by["rush01"]["vuln"]["recorded"] == "dead"
    assert by["leak00"]["leak"]["status"] == "agree" and "leak" not in by["rush00"]
    assert rep["agreement"]["kill"] == {"agree": 2, "disagree": 1, "unjudged": 0, "not_reproducible": 0,
                                        "rate": 2 / 3, "causes": {"horizon": 1}}
    assert rep["agreement"]["vuln"]["agree"] == 3 and rep["agreement"]["leak"]["agree"] == 1
    assert [d["position_id"] for d in rep["disagreements"]] == [by["rush01"]["position_id"]]
    rd = rep["reaction_delay"]["all"]
    assert rd["rushes"] == 2 and rd["samples"] == sorted(
        x["human"]["reaction"]["delay"] for x in build.lines if x["human"]["reaction"]["delay"] is not None)
    json.dumps(rep, allow_nan=False)
    md = H.report_markdown(rep)
    assert "## Disagreements" in md and "horizon" in md and "## Recorded human reaction delays" in md
    # the test-set file: header + position lines; decision.positions reads the lines as position records
    from bloonsim.decision.positions import read_positions as read_records

    p = H.write_positions(tmp_path / "d9.positions.jsonl", H.file_header([build]), build.lines)
    header, lines = H.read_positions(p)
    assert header["schema"] == H.SCHEMA and header["traces"]["planted"]["match_id"] == build.rec["match_id"]
    assert lines == json.loads(json.dumps(build.lines))
    pos, streams = read_records(p)
    assert streams is None and [q.kind for q in pos] == ["human"] * 3 and [q.tick for q in pos] == [1900, 3730, 4400]
    assert H.agreement_report(lines, recs)["agreement"] == rep["agreement"]


def test_committed_report_is_the_stored_test_set_judged():
    """The committed agreement report (``docs/decision/results/d9_agreement.json``) is what the stored positions and
    fork records give (no trace needed): every labelled position has its records, the counts and the disagreements
    are the report's."""
    from pathlib import Path

    from bloonsim.decision.declog import read_log

    paths = [Path(H.FIXTURE), Path(H.FORKS_FIXTURE), Path(H.REPORT_JSON)]
    if not all(p.exists() for p in paths):
        pytest.skip("the D9 test set is not built (tools/d9_positions.py run)")
    header, lines = H.read_positions(paths[0])
    forks = [r for r in read_log(paths[1]) if r.get("type") == "fork"]
    assert header["schema"] == H.SCHEMA and header["builder_version"] == H.BUILDER_VERSION
    labelled = {H.position_id_of(x) for x in lines if x["human"]["reproducible"] and not x["human"]["native"]}
    assert {r["ids"]["position_id"] for r in forks} == labelled
    rep = H.agreement_report(lines, forks)
    committed = json.loads(paths[2].read_text(encoding="utf-8"))
    assert rep["agreement"] == committed["agreement"]
    assert rep["disagreements"] == committed["disagreements"]
    assert rep["reaction_delay"] == committed["reaction_delay"]


def test_events_without_replay_match_the_built_ones(planted, build):
    path, _ = planted
    b = H.build_trace(path, "planted", replay=False, sha=False)
    strip = ("reproducible", "divergence", "diverged_in_window", "window_divergence", "native")
    assert [{k: v for k, v in x["human"].items() if k not in strip} for x in b.lines] == \
        [{k: v for k, v in x["human"].items() if k not in strip} for x in build.lines]
    assert all(x["human"]["reproducible"] is None for x in b.lines) and b.states == {}
