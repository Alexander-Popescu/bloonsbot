"""The searched counter table (branch ``train-counter``; ``docs/training/G4_PLAN_2026-10-21.md`` §3.6,
``docs/training/COUNTERS.md``): ``bloonsim/decision/counters.py``, ``match/forks.py`` ``FixSpec``, the three hooks.

* keys: board family / plan family / round bucket strings (hand-computed), equal from a state and from an
  observation of the same tick, both sides;
* ``FixSpec`` records == ``vulnfinder.fix_with_reactions`` table rows (held, lives lost; ``past_break_ticks=0``,
  the batch forker's forks stop at the break) on 2 meta positions x 2 failing plans x 3 candidates, inline and on
  3 workers;
* build / lookup / coverage on a synthetic label file (hand-computed cells), deterministic bytes and hash; the
  human-table check (``tools/counter_table.py check-human``) runs;
* the hooks off = byte-equal (the B3 ``base`` and ``spend:fixhold`` plays: no candidate, choice, verdict, think or
  order differs); on, with a planted table: the table's fix is the first fix candidate of the B3 threat thinks, the
  reserve hold appears in ``choices.holds`` with its source and keeps eco above it, ``defender_fixes`` reaches the
  ``KillFinder`` (its recipe rebuilt on a 2-worker pool hashes as the parent's) and the defender buys the fix; with
  hooks 1-2 on no verdict of the planted boards changes before the plays diverge.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.decision import counters as C
from bloonsim.decision.declog import MemorySink, strip_volatile

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures"
for p in (TOOLS, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

ME = 1
BUCKET = 13
LEVEL = 3000.0  # the fixed opponent cash of the fix lattice: the meta boards at round 13 break under it
META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


# ------------------------------------------------------------------------------------------------------------------
# keys
# ------------------------------------------------------------------------------------------------------------------

def test_keys_hand_computed():
    towers = [("DartMonkey", 2, 0), ("Bloonchipper", 2, 0), ("DartMonkey", 2, 0), ("BananaFarm", 2, 0),
              ("DartMonkey", 2, 0), ("BananaFarm", 0, 3), ("MonkeyApprentice", 1, 2), ("MonkeyApprentice", 1, 2)]
    assert C.board_family(towers) == "Bloonchipper:20,DartMonkey:20x3+,MonkeyApprentice:12x2,F1-2,B"
    assert C.board_family([]) == "F0"
    assert C.board_family([("BananaFarm", 2, 2)] * 4) == "F3-5"
    assert C.board_family([("BananaFarm", 0, 0)] * 6 + [("TackTower", 0, 0)]) == "TackTower:00,F6+"
    assert [C.round_bucket(r) for r in (1, 3, 4, 9, 11, 13, 14, 19, 24, 29, 30, 40)] == \
        [0, 0, 4, 8, 10, 13, 13, 18, 22, 25, 30, 30]
    assert C.next_calendar_round(19) == 20 and C.next_calendar_round(12) == 13 and C.next_calendar_round(30) is None
    plan = SimpleNamespace(composition=(("ZebraGroup1+c", 3), ("RainbowSpaced1", 2), ("ZebraGroup1+c", 1)),
                           spacing="spaced:2", boost="first")
    assert C.plan_family(plan) == "ZebraGroup+c+RainbowSpaced|spaced|boost"
    assert C.plan_family(SimpleNamespace(composition=(("LeadGroup1+c+r", 9),), spacing="allout", boost="none")) == \
        "LeadGroup+c+r|allout"
    assert C.plan_family(SimpleNamespace(composition=(("BFBGroup1", 1),), spacing="delay:4", boost="mid")) == \
        "BFBGroup|delay|boost"
    for lb, res, acts in (("up:BombTower:02.1", ("BombTower", 0, 3), [["UpgradeTower", "BombTower", "02", 1]]),
                          ("up2:Bloonchipper:20.0", ("Bloonchipper", 4, 0),
                           [["UpgradeTower", "Bloonchipper", "20", 0]] * 2),
                          ("new:NinjaMonkey", ("NinjaMonkey", 0, 0), [["PlaceTower", "NinjaMonkey"]]),
                          ("sell_up", None, [["SellTower", "eco"], ["UpgradeTower", "dearest"]])):
        assert C.fix_result(lb) == res and C.fix_actions(lb) == acts and C.fix_kind(lb) == lb.split(":")[0]
    with pytest.raises(ValueError):
        C.parse_fix("up:BombTower:2.1")
    assert C.plan_family_has("ZebraSpaced+c+r+LeadSpaced|allout", "camo")
    assert C.plan_family_has("ZebraSpaced+c+r+LeadSpaced|allout", "lead")
    assert not C.plan_family_has("ZebraSpaced+r|allout", "camo") and C.plan_family_has("MOABGroup|allout", "MOAB")


@pytest.fixture(scope="module")
def streams(gd):
    from bloonsim.decision.positions import record_streams
    from bloonsim.match.pool import meta_jobs

    return record_streams(meta_jobs(2, maps=("park",), max_round=BUCKET + 1, seed=1), workers=0, gd=gd)


@pytest.fixture(scope="module")
def positions(gd, streams):
    from bloonsim.decision.positions import replay_positions, sample_positions

    pos = sample_positions(streams, buckets=(BUCKET,), per_bucket=1, sides=(ME,), seed=1, workers=0, gd=gd)
    pairs = list(replay_positions(pos, streams, workers=0, gd=gd))
    assert len(pairs) == 2 and all(ms is not None for _, ms in pairs)
    return pairs


@pytest.mark.needs_game_data
def test_families_equal_from_state_and_observation(gd, positions):
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.match.observation import build_observation

    for _, ms in positions:
        for side in (0, 1):
            obs = build_observation(ms, gd, side, ms.config.visibility[side], ms.tick)
            fam = C.board_family(C.towers_of_state(ms, side), gd)
            assert fam == C.board_family(C.towers_of_obs(obs), gd)
            assert C.board_family(C.towers_of_state(ms, 1 - side), gd) == \
                C.board_family(C.towers_of_obs(obs, opponent=True), gd)
            assert fam.endswith(("F0", "F1-2", "F3-5", "F6+", ",B")) and "MonkeyApprentice:" in fam
        plans = lattice_for_state(ms, 0, gd, cash=LEVEL).plans(12)
        fams = [C.plan_family(p) for p in plans]
        assert all("|" in f and not any(ch.isdigit() for ch in f) for f in fams)
        assert [C.plan_family(p) for p in plans] == fams  # pure


# ------------------------------------------------------------------------------------------------------------------
# FixSpec == fix_with_reactions
# ------------------------------------------------------------------------------------------------------------------

def _fix_rows(recs, plan_keys):
    """(label, cost, held all, lost) per candidate over ``plan_keys`` from FixSpec records (fix_with_reactions'
    loss: lives + the death / unresolved penalties)."""
    from bloonsim.decision.search import DEATH_PENALTY, UNRESOLVED_PENALTY

    by: dict[str, list] = {}
    for r in recs:
        q, a = r["question"], r["answer"]
        if q.get("set_name") != "fix" or q["plan"]["key"] not in plan_keys:
            continue
        lb = q["fix"]["label"]
        s = by.setdefault(lb, [q["fix"]["cost"], True, 0])
        s[1] = s[1] and a["verdict"] == "held"
        s[2] += int(a["lives_lost"]) + (DEATH_PENALTY if a["verdict"] == "dead" else 0) + \
            (UNRESOLVED_PENALTY if a["verdict"] == "unresolved" else 0)
    return by


@pytest.mark.needs_game_data
def test_fix_spec_records_equal_fix_with_reactions_inline_and_on_three_workers(gd, positions):
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.positions import position_id
    from bloonsim.decision.vulnfinder import RushVuln, VulnReport, fix_with_reactions
    from bloonsim.match.forks import FixSpec, iter_forks, run_forks

    spec = FixSpec(levels=(LEVEL,), max_plans=6, candidates=3)
    n_checked = 0
    for u, recs in iter_forks(positions, [spec], executor=InProcessExecutor(strict=True), gd=gd):
        assert u.kind == "fix" and len(u.cands) == 3
        dicts = [r.to_dict() for r in recs]
        assert all(d["ids"]["query_id"] == f"batch:fix:3000@{position_id(u.pos)}" for d in dicts)
        assert all(d["question"]["board_family"] == u.family and d["question"]["round_bucket"] == BUCKET
                   for d in dicts)
        worst = u.failing()[:2]
        assert len(worst) == 2, [it.verdict for it in u.items]  # the planted level breaks two plans at least
        # the report the fix search reads, from the unit's phase 1 (its armed set = the joint set, its trigger)
        vulns = [RushVuln(plan=it.plan, base=it.rec, outcome=it.rec, verdict=it.verdict) for it in worst]
        rep = VulnReport(tick=int(u.ms.tick), me=ME, tolerance=int(u.forker.tolerance), armed=tuple(u.joint),
                         vulns=vulns, plans_total=len(vulns), trigger=u.fix_trigger,
                         baseline_lost=int(u.baseline.rec.lives_lost), baseline_leaks=tuple(u.leaks or ()))
        # [dec-fork-horizon] the batch forker's fix lattice keeps the forks that stop at the break (the counter
        # table's labels): it equals fix_with_reactions without the past-break ranking (past_break_ticks=0)
        fix = fix_with_reactions(u.ms, ME, rep, u.policy, u.cands, gd=gd, opp_cash=u.cash, threats=2,
                                 sim_s=float(spec.sim_s), period=int(spec.period), max_forks=2 * len(u.cands),
                                 executor=InProcessExecutor(strict=True), past_break_ticks=0)
        got = _fix_rows(dicts, {str(it.plan.key) for it in worst})
        assert len(fix.table) == 3
        for label, cost, held, lost in fix.table:
            assert got[label] == [round(cost, 2), held, lost], (label, got[label], (cost, held, lost))
        n_checked += 1
    assert n_checked == 2
    # the same records on 3 workers
    pos = [p for p, _ in positions]
    inline, pooled = MemorySink(), MemorySink()
    st0 = run_forks(pos, [spec], workers=0, states=positions, gd=gd, sink=inline)
    pool = ForkPool(gd, 3, verify_recipes=True)
    try:
        st3 = run_forks(pos, [spec], batch=4, states=positions, gd=gd, sink=pooled, executor=pool)
    finally:
        pool.close()
    a = [strip_volatile(r, versions=True) for r in inline.by_type("fork")]
    b = [strip_volatile(r, versions=True) for r in pooled.by_type("fork")]
    assert a == b and st0.forks == st3.forks == len(a) and any(r["question"].get("fix") for r in a)
    assert pool.stats.recipe_fallbacks == 0


# ------------------------------------------------------------------------------------------------------------------
# build / lookup / coverage (synthetic labels)
# ------------------------------------------------------------------------------------------------------------------

def _rec(pid, fam, bucket, set_name, plan, pf, verdict, lost=0, leak=None, fix=None, cost=0.0, tick=1000, tag="g"):
    q = {"level": "cash", "board_family": fam, "round_bucket": bucket, "set_name": set_name,
         "plan": {"key": plan} if plan else None, "plan_family": pf}
    if fix is not None:
        q["fix"] = {"label": fix, "cost": cost}
    return {"type": "fork", "kind": "vuln", "ids": {"query_id": f"batch:fix:cash@{pid}", "position_id": pid,
                                                    "match_id": tag},
            "question": q, "answer": {"verdict": verdict, "lives_lost": lost, "leak_tick": leak},
            "context": {"tick": tick}}


def _synthetic():
    """Two positions of cell (A, 10, Red|allout) and one of (A, 13, Blue|spaced|boost); position 1 has two failing
    Red plans, so a fix holds there only if it holds both."""
    fam = "DartMonkey:20,F0"
    out = []
    # position 1 (game g1): plans r1, r2 of Red fail; b1 (Blue) held under joint
    p1 = "match:1:10:p1:t1000"
    out += [_rec(p1, fam, 10, "baseline", None, None, "held"),
            _rec(p1, fam, 10, "joint", "4xRedGroup1|allout", "RedGroup|allout", "broken", 9),
            _rec(p1, fam, 10, "joint", "6xRedGroup1|allout", "RedGroup|allout", "dead", 40),
            _rec(p1, fam, 10, "joint", "2xBlueSpaced1|spaced:2|boost:first", "BlueSpaced|spaced|boost", "held")]
    for plan, outs in (("4xRedGroup1|allout", {"up:DartMonkey:20.1": ("held", 0, None, 210.0),
                                               "new:NinjaMonkey": ("held", 2, 1300, 500.0),
                                               "sell_up": ("broken", 9, 1100, 0.0)}),
                       ("6xRedGroup1|allout", {"up:DartMonkey:20.1": ("held", 1, 1250, 210.0),
                                               "new:NinjaMonkey": ("broken", 7, 1200, 500.0),
                                               "sell_up": ("dead", 40, 1050, 0.0)})):
        for lb, (v, lost, leak, cost) in outs.items():
            out.append(_rec(p1, fam, 10, "fix", plan, "RedGroup|allout", v, lost, leak, lb, cost, tag="g1"))
    # position 2 (game g2): one Red plan fails
    p2 = "match:2:11:p1:t2000"
    out += [_rec(p2, fam, 10, "joint", "5xRedGroup1|allout", "RedGroup|allout", "broken", 12, tick=2000, tag="g2")]
    for lb, (v, lost, leak, cost) in {"up:DartMonkey:20.1": ("held", 0, None, 230.0),
                                      "new:NinjaMonkey": ("held", 0, None, 500.0),
                                      "sell_up": ("broken", 5, 2090, 0.0)}.items():
        out.append(_rec(p2, fam, 10, "fix", "5xRedGroup1|allout", "RedGroup|allout", v, lost, leak, lb, cost,
                        tick=2000, tag="g2"))
    # position 3 (game g3): Blue fails, no fix holds
    p3 = "match:3:13:p1:t3000"
    out += [_rec(p3, fam, 13, "joint", "3xBlueSpaced1|spaced:2|boost:first", "BlueSpaced|spaced|boost", "broken", 8,
                 tick=3000, tag="g3")]
    for lb, (v, lost, leak, cost) in {"up:DartMonkey:20.0": ("broken", 6, 3100, 150.0),
                                      "new:NinjaMonkey": ("broken", 3, 3200, 500.0)}.items():
        out.append(_rec(p3, fam, 13, "fix", "3xBlueSpaced1|spaced:2|boost:first", "BlueSpaced|spaced|boost", v,
                        lost, leak, lb, cost, tick=3000, tag="g3"))
    for r in out:  # the match tags of the games (positions 1 and 2 already set for the fix rows)
        r["ids"]["match_id"] = {"match:1": "g1", "match:2": "g2", "match:3": "g3"}[r["ids"]["position_id"][:7]]
    return fam, out


def test_build_lookup_coverage_synthetic(tmp_path):
    fam, recs = _synthetic()
    data = C.build_table(recs, name="syn", built={"labels": [["syn.jsonl", "0" * 16]]})
    rows = {(r["family"], r["round"], r["plan_family"]): r for r in data["rows"]}
    assert set(rows) == {(fam, 10, "RedGroup|allout"), (fam, 13, "BlueSpaced|spaced|boost")}
    red = rows[(fam, 10, "RedGroup|allout")]
    # held in both positions: only up:DartMonkey:20.1 (new:NinjaMonkey fails r2 in position 1: half the cell)
    assert red["n"] == 2 and red["fix"]["label"] == "up:DartMonkey:20.1" and red["held_frac"] == 1.0
    assert red["fix"]["cost"] == 230.0 and red["fix"]["kind"] == "up" and not red["flagged"]
    assert red["fix"]["actions"] == [["UpgradeTower", "DartMonkey", "20", 1]]
    assert red["lives_lost_max"] == 1 and red["leak_margin_ticks"] == 250  # leak 1250 - tick 1000
    assert red["alternatives"] == [{"label": "new:NinjaMonkey", "cost": 500.0, "held_frac": 0.5},
                                   {"label": "sell_up", "cost": 0.0, "held_frac": 0.0}]
    blue = rows[(fam, 13, "BlueSpaced|spaced|boost")]
    # nothing held: the largest share (0 for both), then the cheaper; flagged
    assert blue["flagged"] and blue["fix"]["label"] == "up:DartMonkey:20.0" and blue["held_frac"] == 0.0
    assert blue["lives_lost_max"] == 6 and blue["leak_margin_ticks"] == 100 and blue["n"] == 1
    assert data["built"]["positions"] == 3 and data["built"]["plan_families"] == \
        ["BlueSpaced|spaced|boost", "RedGroup|allout"]
    # deterministic bytes; load -> lookup by exact keys only; hash = sha16 of the file
    p1, p2 = tmp_path / "a" / "syn.json.gz", tmp_path / "b" / "syn.json.gz"
    s1 = C.write_table(data, p1)
    s2 = C.write_table(C.build_table(list(recs), name="syn", built={"labels": [["syn.jsonl", "0" * 16]]}), p2)
    assert s1 == s2 and p1.read_bytes() == p2.read_bytes()
    t = C.CounterTable.load(str(p1))
    assert t.hash == s1 and t.name == "syn" and len(t.rows) == 2
    assert t.lookup(fam, 10, "RedGroup|allout").label == "up:DartMonkey:20.1"
    assert t.lookup(fam, 13, "RedGroup|allout") is None and t.lookup("DartMonkey:30,F0", 10, "RedGroup|allout") is None
    assert [r.plan_family for r in t.rows_for(fam, 10)] == ["RedGroup|allout"]
    assert t.top_fixes(fam, 10) == (("up:DartMonkey:20.1", (("UpgradeTower", "DartMonkey", "20", 1),)),)
    assert C.cover_fix(t.rows_for(fam, 10)) == ("up:DartMonkey:20.1", 230.0)
    assert C.cover_fix(t.rows_for(fam, 13)) == ("up:DartMonkey:20.0", 150.0)  # flagged only: the first row's fix
    assert C.table_stamp(str(p1)) == {"name": str(p1), "sha16": s1}
    # coverage: every position's breaking families have rows; an unseen family is not covered
    cov = C.coverage(t, recs)
    assert cov["positions"] == 3 and cov["covered"] == 3 and cov["breaking_cells"] == 3
    other = [dict(r, question={**r["question"], "board_family": "TackTower:00,F0"}) for r in recs[:3]]
    cov2 = C.coverage(t, other)
    assert cov2 == {"positions": 1, "covered": 0, "covered_frac": 0.0, "key_covered": 0, "key_covered_frac": 0.0,
                    "breaking_cells": 1, "cells_with_row": 0, "cells_frac": 0.0}
    # the split by game: every record of one game in one half; train + holdout = all
    splits = {C.game_split(r) for r in recs if r["ids"]["match_id"] == "g1"}
    assert len(splits) == 1
    n_tr = C.build_table(recs, name="syn", split="train")["built"]["positions"]
    n_ho = C.build_table(recs, name="syn", split="holdout")["built"]["positions"]
    assert n_tr + n_ho == 3


def test_check_human_runs_on_a_table(tmp_path, capsys):
    import counter_table as ct

    rows = [{"family": "DartMonkey:20,F0", "round": 13, "plan_family": "LeadSpaced|allout", "n": 3,
             "fix": {"label": "new:BombTower", "kind": "new", "cost": 550.0, "actions": C.fix_actions("new:BombTower")},
             "held_frac": 1.0, "lives_lost_max": 0, "leak_margin_ticks": None,
             "alternatives": [{"label": "up:DartMonkey:30.0", "cost": 1900.0, "held_frac": 1.0}], "flagged": False}]
    data = {"schema": 1, "name": "hum", "rows": rows,
            "built": {"plan_families": ["LeadSpaced|allout", "ZebraSpaced+c|allout"]}}
    path = tmp_path / "hum.json.gz"
    C.write_table(data, path)
    human = json.loads((ROOT / "docs" / "training" / "counters_human.json").read_text())
    assert len(human["counters"]) >= 50 and len({c["id"] for c in human["counters"]}) == len(human["counters"])
    res = {r["id"]: r for r in C.check_human(C.CounterTable.load(str(path)), human)}
    assert res["lead_bomb_00"]["status"] == "present" and res["lead_bomb_00"]["price"] == 550.0
    assert res["lead_dart_40"]["status"] == "present" and res["lead_dart_40"]["label"] == "up:DartMonkey:30.0"
    assert res["camo_ninja_00"]["status"] == "table_gap"  # camo plans were forked, no row answers with a ninja
    assert res["moab_bomb_03"]["status"] == "lattice_gap"  # no MOAB plan family in the labels
    assert set(r["status"] for r in res.values()) <= {"present", "table_gap", "lattice_gap", "engine_gap"}
    out = tmp_path / "check.json"
    assert ct.main(["check-human", "--table", str(path), "--json", str(out),
                    "--positions", str(FIXTURES / "d9_human_positions.jsonl")]) == 0
    rep = json.loads(out.read_text())
    assert rep["counts"]["present"] >= 2 and rep["hash"] == C.CounterTable.load(str(path)).hash
    assert rep["human_rushes"] and all("|recorded" in f["plan_family"] for f in rep["human_rushes"])
    assert ct.main(["show", "--table", str(path)]) == 0
    assert "new:BombTower" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------------------------
# the hooks
# ------------------------------------------------------------------------------------------------------------------

def _behaviour_file(tmp_path, name, **counter):
    """A copy of the fixture behaviour with its counter block updated (``table`` -> a planted table's path)."""
    d = json.loads((FIXTURES / "counter_test.json").read_text())
    d["name"] = name
    d["counter"].update(counter)
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(d, indent=1))
    return str(p)


SEED_FIX = "up:Bloonchipper:20.1"  # the cheapest fix on the B3 base board of player 1 ($300)
DEFENDER_FIX = "up:MonkeyApprentice:01.0"  # on player 0's board ($200)
RESERVE_FIX = "new:Bloonchipper"


def _planted_table(gd, path):
    """The planted table: player 1's B3 base family at round 10 with SEED_FIX for every plan family of the
    opponent lattice at four cash levels (the threat thinks' plan families), player 0's family with DEFENDER_FIX,
    and the empty board ('F0', the spend boards) at calendar round 20 with RESERVE_FIX."""
    import test_vulnfinder as tv
    from bloonsim.decision.vulnfinder import opponent_plans

    ms = tv.board(gd, "base")
    f1 = C.board_family(C.towers_of_state(ms, 1), gd)
    f0 = C.board_family(C.towers_of_state(ms, 0), gd)
    pfs: list[str] = []
    for cash in (500, 1000, 1500, 3000):
        for p in opponent_plans(ms, 1, gd, cash=cash, max_plans=24, minimal=True):
            if C.plan_family(p) not in pfs:
                pfs.append(C.plan_family(p))

    def row(fam, rnd, pf, label, cost):
        return {"family": fam, "round": rnd, "plan_family": pf, "n": 1,
                "fix": {"label": label, "kind": C.fix_kind(label), "cost": cost, "actions": C.fix_actions(label)},
                "held_frac": 1.0, "lives_lost_max": 0, "leak_margin_ticks": None, "alternatives": [],
                "flagged": False}

    rows = [row(f1, 10, pf, SEED_FIX, 300.0) for pf in pfs]
    rows += [row(f0, 10, "PinkGroup|allout", DEFENDER_FIX, 200.0), row("F0", 20, "MOABGroup|allout", RESERVE_FIX, 600.0)]
    C.write_table({"schema": 1, "name": "planted", "built": {"note": "tests/decision/test_counters.py"},
                   "rows": rows}, path)
    return ms, f0, f1


@pytest.fixture(scope="module")
def planted(gd, tmp_path_factory):
    d = tmp_path_factory.mktemp("counters")
    path = d / "planted.json.gz"
    ms, f0, f1 = _planted_table(gd, path)
    return SimpleNamespace(dir=d, table=str(path), ms=ms, f0=f0, f1=f1)


def _play(gd, name, behaviour):
    import replay_decisions as rd

    sink = MemorySink(volatile=False)
    p = rd.play_position(rd.position_spec(name, behaviour), gd, sink)
    return sink.records, list(p.spend_records), p


@pytest.fixture(scope="module")
def default_plays(gd):
    return {n: _play(gd, n, None) for n in ("b3:base", "spend:fixhold")}


@pytest.mark.needs_game_data
def test_hooks_off_change_nothing(gd, planted, default_plays, tmp_path):
    import replay_decisions as rd
    from bloonsim.decision.champions import stamp

    off = _behaviour_file(tmp_path, "counter_off", table=planted.table, seed_fixes=False, reserve=False,
                          defender=False)
    for name in ("b3:base", "spend:fixhold"):
        ra, ca, _ = default_plays[name]
        rb, cb, p = _play(gd, name, off)
        cmp = rd.compare_records(name, ra, rb, ca, cb)
        assert all(v == 0 for v in cmp["counts"].values()), cmp
        assert p.behaviour.get("counter.table") == planted.table
    # the registry stamps the table a behaviour names; the default behaviour names none (champion 0)
    assert stamp()["counter_table"] is None
    st = stamp(off)["counter_table"]
    assert st["name"] == planted.table and st["sha16"] == C.CounterTable.load(planted.table).hash


@pytest.mark.needs_game_data
def test_seed_and_reserve_on_keep_every_verdict(gd, planted, default_plays, tmp_path, monkeypatch):
    """Hooks 1-2 on with the planted table: the B3 base threat thinks fork the table's fix first; no verdict of
    either planted board changes before the plays diverge."""
    import replay_decisions as rd
    from bloonsim.decision.player import SearchPlayer

    on = _behaviour_file(tmp_path, "counter_on", table=planted.table, seed_fixes=True, reserve=True, defender=False)
    seen: list[tuple] = []
    orig = SearchPlayer._prep_threat

    def spy(self, obs, event=None, survive=False):
        tk, inp = orig(self, obs, event, survive)
        fam = C.board_family(C.towers_of_obs(obs) or (), gd)
        seen.append((int(obs.tick), fam, [c.label for c in inp.params["candidates"]], event is None))
        return tk, inp

    monkeypatch.setattr(SearchPlayer, "_prep_threat", spy)
    report = {}
    for name in ("b3:base", "spend:fixhold"):
        ra, ca, _ = default_plays[name]
        rb, cb, _ = _play(gd, name, on)
        cmp = rd.compare_records(name, ra, rb, ca, cb)
        report[name] = cmp["counts"]
        assert cmp["verdicts"] == [], cmp["verdicts"]
    hit = [s for s in seen if s[1] == planted.f1]
    assert any(periodic for *_, periodic in hit), seen
    for _, _, labels, periodic in hit:  # the table's fix first (deduplicated against the player's own upgrade)
        if periodic or "counter:" + SEED_FIX in labels:  # (an event think: only what the cash now pays)
            assert labels[0] == "counter:" + SEED_FIX and sum(lb.endswith(SEED_FIX) for lb in labels) == 1, labels
    assert report["b3:base"]["candidates"] + report["b3:base"]["fork_order"] + report["b3:base"]["thinks"] > 0
    assert all(v == 0 for v in report["spend:fixhold"].values())  # round 18, unbound: neither hook applies
    print(f"hooks 1-2 on: {len(hit)} of {len(seen)} threat thinks seeded; diffs {report}")


def _spend_player(gd, rnd, cash, behaviour):
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=300.0, lives=150),
                           PlayerSpec(cash=500.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = SearchPlayer(preset("default"), gd=gd, behaviour=load_behaviour(behaviour) if behaviour else None)
    p.reset(match_info(ms, gd, 0))
    p.model = None
    return p, build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)


@pytest.mark.needs_game_data
def test_reserve_hold_before_a_calendar_round(gd, planted, tmp_path):
    on = _behaviour_file(tmp_path, "counter_reserve", table=planted.table, seed_fixes=False, reserve=True,
                         defender=False)
    cash = 700.0
    p, obs = _spend_player(gd, 19, cash, on)
    assert C.board_family(C.towers_of_obs(obs), gd) == "F0"
    near = replace(obs, next_round_in=10.0)  # round 20 (calendar) starts in 10 s
    h = p._counter_reserve(near)
    assert h is not None and h.source == "counter:" + RESERVE_FIX and h.reason == "reserve" and h.amount == 600.0
    assert h.until == near.tick + 600 and h.gate.kind == "fix"
    assert p._counter_reserve(replace(obs, next_round_in=30.0)) is None  # outside the 20 s window
    p18, obs18 = _spend_player(gd, 18, cash, on)
    assert p18._counter_reserve(replace(obs18, next_round_in=10.0)) is None  # round 19 is not a calendar round
    cands = p._candidates(near, [], [])
    assert any(r.source == "counter:" + RESERVE_FIX for r in cands.reserves)
    out = p._spend(near, [], [])
    holds = p.last_arbitration.rows()["holds"]
    assert any(x["source"] == "counter:" + RESERVE_FIX and x["reason"] == "reserve" and x["amount"] == 600.0
               for x in holds), holds
    eco_on = sum(x.cost for x in out if x.kind == "send")
    # the same decision without the hook: eco is not held above the fix's price
    q, obs_q = _spend_player(gd, 19, cash, None)
    out_q = q._spend(replace(obs_q, next_round_in=10.0), [], [])
    eco_off = sum(x.cost for x in out_q if x.kind == "send")
    left_after_line = cash - sum(x.cost for x in out if x.kind != "send")
    assert eco_on <= max(0.0, left_after_line - 600.0) + 1e-6, [(x.kind, x.cost) for x in out]
    assert eco_on <= eco_off and eco_off > eco_on, (eco_on, eco_off, [(x.kind, x.cost) for x in out_q])
    print(f"reserve: eco ${eco_on:.0f} with the hold vs ${eco_off:.0f} without; holds {holds}")


@pytest.mark.needs_game_data
def test_defender_fixes_reach_the_kill_finder(gd, planted, tmp_path):
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation

    ms = planted.ms
    beh = _behaviour_file(tmp_path, "counter_def", table=planted.table, seed_fixes=False, reserve=False,
                          defender=True)
    p = SearchPlayer(preset("default"), gd=gd, behaviour=load_behaviour(beh))
    p.reset(match_info(ms, gd, 1))
    obs = build_observation(ms, gd, 1, ms.config.visibility[1], ms.tick)
    model = p._defender_model(obs)
    want = C.CounterTable.load(planted.table).top_fixes(planted.f0, 10, 3)
    assert model["defender_fixes"] == want and want[0][0] == DEFENDER_FIX
    plain = SearchPlayer(preset("default"), gd=gd)
    plain.reset(match_info(ms, gd, 1))
    assert "defender_fixes" not in plain._defender_model(obs)  # off: the model as before
    # the kill finder: the fix in its recipe; one income-reaction fork buys it (no lookahead: the fix comes first)
    plan = lattice_for_state(ms, 1, gd, cash=1500.0).plans(1)[0]
    kw = dict(attacker_cash=1500.0, reactions=("income",), defender_forks=0,
              defender_towers=tuple(ms.players[0].loadout.towers))
    kf = KillFinder(ms, 0, gd, executor=InProcessExecutor(strict=True), defender_fixes=model["defender_fixes"], **kw)
    assert kf.defender_fixes == want and kf._recipe.ctor_kwargs["defender_fixes"] == want
    rec = kf.fork(kf.kill_job(plan, ("income",)))
    assert any(w == "fix:" + DEFENDER_FIX for _, w in rec.choices), rec.choices
    base = KillFinder(ms, 0, gd, executor=InProcessExecutor(strict=True), **kw)
    assert "defender_fixes" not in base._recipe.ctor_kwargs
    rec0 = base.fork(base.kill_job(plan, ("income",)))
    assert not any(w.startswith("fix:") for _, w in rec0.choices)
    kf.close()
    base.close()
    # rebuilt from its recipe on a 2-worker pool: the base hashes as the parent's, the record is the same
    pool = ForkPool(gd, 2, verify_recipes=True)
    try:
        kp = KillFinder(ms, 0, gd, executor=pool, defender_fixes=model["defender_fixes"], **kw)
        got = kp.fork(kp.kill_job(plan, ("income",)))
        kp.close()
        assert pool.stats.recipe_fallbacks == 0
    finally:
        pool.close()
    assert got == rec
    print(f"defender: fixes {[f[0] for f in want]}; with {rec.verdict} {rec.lives_taken} lives "
          f"choices {list(rec.choices)[:3]}; without {rec0.verdict} {rec0.lives_taken}")
    # the coordinator's defender check (tools/counter_table.py defender) runs on a position
    import counter_table as ct
    from bloonsim.decision.declog import PositionRecord

    pos = PositionRecord(kind="b3", map="park", side=1, params={"board": "base"}, config={}, source={},
                         tick=int(ms.tick))
    res = ct.defender_check([(pos, ms)], C.CounterTable.load(planted.table), gd, InProcessExecutor(strict=True),
                            max_forks=4, max_plans=2)
    assert res["positions"] == 1 and res["rows"][0]["fixes"] == [DEFENDER_FIX]
    assert res["rows"][0]["off"] in ("kill", "fragile", "none", "already")
