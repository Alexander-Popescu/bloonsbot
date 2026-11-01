"""Threat classes, the pro rush profile, the react window and the threat vote (branch ``dec-threat-classes``; ROADMAP
B9 forward plan (a)-(d); ``decision/threats.py``, ``decision/profiles.py``; DESIGN.md "Verdicts robust to what the
opponent controls", "Threat classes").

* the profile build on a small fixture of records (the normal-rules / boss / pro-room filter, per-round rush rate,
  size, families, lives lost, the tolerance table, the manifest stamp);
* :class:`RushProfile` reach / outside / pooling;
* :func:`threats.classify`: watch / must (pre-empt or react by the window rule) / hold_by (the moved deadline) / field;
* the majority vote on a B3 board (real forks);
* a planted pro-opening decision log through the threat think's run and finish and the spend decision: the share of
  decisions that hold eco for a threat with the classes off (the pro behaviour as on main) and on.
"""

from __future__ import annotations

import importlib.util
import pathlib
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from bloonsim.decision import profiles as PF
from bloonsim.decision import threats as TH


# ------------------------------------------------------------------------------------------------------------------
# the profile build
# ------------------------------------------------------------------------------------------------------------------

def _send(p, tick, r, bloonset, bloon, cost, income, eco=0.0):
    return {"p": p, "tick": tick, "r": r, "dt": 10, "bloonset": bloonset, "bloon": bloon, "cost": cost, "eco": eco,
            "income_before": income, "cash_before": 1000.0, "camo": False, "regen": False, "head": None, "end": None,
            "arrive": None}


def _rec(mid, *, ruleset="Default", room=("ZOMG", "rules_zomg"), mode="Arena", sends=(), lost1=(0, 10, 10)):
    """One match: slot 0 loses nothing, slot 1 loses ``lost1`` lives in rounds 1-3."""
    l1 = 150
    rs1 = {}
    lives1 = [[0, 150]]
    for i, r in enumerate((1, 2, 3)):
        rs1[str(r)] = {"lives": l1, "tick": 360 * r}
        l1 -= lost1[i]
        lives1.append([360 * r + 100, l1])
    return {"match_id": mid, "map": "park", "mode": mode, "ruleset": ruleset, "kind": "battles_tv_replay",
            "room": {"name": room[0], "icon": room[1]}, "sends_attributed": True, "rules": [], "actions": [],
            "ticks": [0, 5000], "sends": list(sends), "lives": {"0": [[0, 150]], "1": lives1},
            "round_state": {"0": {str(r): {"lives": 150, "tick": 360 * r} for r in (1, 2, 3)}, "1": rs1},
            "result": {"final_lives": [150, l1]},
            "players": [{"slot": 0, "name": "a", "towers": []}, {"slot": 1, "name": "b", "towers": []}]}


def _fixture_records():
    sends = [_send(0, 800, 2, "PinkGroup1", "Pink", 150.0, 250.0), _send(0, 900, 2, "PinkGroup1", "Pink", 150.0, 250.0),
             _send(1, 850, 2, "RedGroup1", "Red", 25.0, 250.0, eco=1.0),  # an eco send: not a rush
             _send(1, 1200, 3, "ZebraGroup1", "Zebra", 220.0, 300.0),
             _send(1, 1250, 3, "ZebraGroup1", "Zebra", 220.0, 300.0)]
    return [_rec("A", sends=sends),
            _rec("B", ruleset="FreePowerups_BoostsOnly", sends=sends),  # special rules
            _rec("C", room=("Boss_Dreadbloon", ""), sends=sends),  # a boss arena
            _rec("D", room=("Ceramic", "rules_ceramic"), sends=sends),  # below pro level
            _rec("E", ruleset="PlayWithFire", sends=sends)]


def test_profile_build_on_a_fixture():
    prof = PF.build_profile(_fixture_records(), manifest_sha256="abc", dataset="fixture", commit="c0")
    assert prof["schema"] == PF.SCHEMA and prof["dataset"]["manifest_sha256"] == "abc"
    assert prof["dataset"]["records"] == 5 and prof["dataset"]["kept"] == 1 and prof["dataset"]["slots"] == 2
    assert prof["skipped"] == {"boss arena": 1, "not a pro room": 1, "ruleset FreePowerups_BoostsOnly": 1,
                               "ruleset PlayWithFire": 1}
    assert prof["filter"]["rulesets"] == ["Default"] and "dreadbloon" in prof["filter"]["exclude_room_words"]
    r1, r2, r3 = (prof["rounds"][k] for k in ("1", "2", "3"))
    assert r1["player_rounds"] == 2 and r1["rushes"] == 0 and r1["rate"] == 0.0
    # round 2: slot 0's two Pink groups ($300 >= max($250, its $250 income)) are one rush; the eco send is not
    assert r2["rushes"] == 1 and r2["rate"] == 0.5 and r2["families"] == {"YP": 1}
    assert r2["size"]["sorted"] == [1.2] and r2["size"]["n"] == 1
    assert r3["rushes"] == 1 and r3["families"] == {"BWZ": 1} and r3["size"]["sorted"] == [round(440 / 300, 4)]
    # lives lost by round over the slots alive: slot 1 lost 0 / 10 / 10
    assert r2["lives_lost"]["n"] == 2 and r2["lives_lost"]["p50"] == 5.0 and r2["lives_lost"]["p75"] == 7.5
    assert r2["lives_lost"]["any"] == 0.5 and r1["lives_lost"]["p75"] == 0.0
    # the tolerance table: the p75 rounded per round, 0 from round 22 (the behaviour validator's rule)
    assert prof["tolerance"]["lives"] == "0:0,1:0,2:8,3:8,22:0"
    from bloonsim.decision.config import leak_tolerance

    t = prof["tolerance"]["lives"]
    assert [leak_tolerance(t, r) for r in (1, 2, 3, 10, 22, 40)] == [0, 8, 8, 8, 0, 0]


def test_profile_rulesets_flag_and_packaged_file():
    prof = PF.build_profile(_fixture_records(), rulesets=("Default", "FreePowerups_BoostsOnly"))
    assert prof["dataset"]["kept"] == 2 and prof["rounds"]["2"]["rushes"] == 2
    # the packaged profile: built from the dataset with its manifest stamped, normal rules only, n per round
    p = PF.load_profile()
    assert p.data["schema"] == PF.SCHEMA and p.data["dataset"]["manifest_sha256"]
    assert p.data["filter"]["rulesets"] == ["Default"] and p.data["dataset"]["kept"] > 100
    assert all("player_rounds" in x and "rushes" in x for x in p.data["rounds"].values())
    from bloonsim.decision.behaviour import TOLERANCE_ZERO_FROM_ROUND
    from bloonsim.decision.config import leak_tolerance

    assert all(leak_tolerance(p.tolerance_table(), r) == 0 for r in range(TOLERANCE_ZERO_FROM_ROUND, 60))


def _profile(rounds):
    return PF.RushProfile({"rounds": {str(r): v for r, v in rounds.items()}})


def _row(rushes, fams, sizes):
    return {"player_rounds": 300, "rushes": rushes, "families": fams, "size": {"sorted": sorted(sizes)},
            "lives_lost": {"p75": 0.0}}


def test_reach_outside_and_pooling():
    prof = _profile({8: _row(100, {"YP": 92, "BWZ": 8}, [1.0] * 50 + [3.0] * 45 + [8.0] * 5),
                     29: _row(10, {"Blimp": 10}, [2.0] * 10), 30: _row(5, {"Blimp": 5}, [2.0] * 5),
                     31: _row(10, {"YP": 10}, [2.0] * 10)})
    assert prof.outside(8, "BWZ", 1.0)[0] is True  # 8 % of the round's rushes are Black / Zebra
    assert prof.outside(8, "Ceramic", 1.0)[0] is True  # none
    assert prof.outside(8, "YP", 3.0)[0] is False  # 92 % Pink-class, 50 % reach size 3
    out, rc = prof.outside(8, "YP", 8.0)
    assert out is True and rc["size_pct"] == 5.0  # 5 % reach size 8
    assert prof.outside(8, "YP", 8.0, pct=5.0)[0] is False  # the threshold is the parameter
    # round 30 has 5 rushes: pooled with 29 and 31 (25) for min 20
    p = prof.pooled(30, 20)
    assert p["rounds"] == (29, 31) and p["rushes"] == 25 and p["families"] == {"Blimp": 15, "YP": 10}
    # never enough rushes: unknown, never watch
    assert prof.outside(30, "Blimp", 2.0, min_rushes=1000) == (None, None)


# ------------------------------------------------------------------------------------------------------------------
# classify
# ------------------------------------------------------------------------------------------------------------------

class _GD:
    SENDS = {"PinkGroup1": ("Pink", 90.0), "BlackGroup1": ("Black", 150.0), "ZebraGroup1": ("Zebra", 220.0),
             "CeramicGroup1": ("Ceramic", 450.0)}

    def send(self, bs):
        b, c = self.SENDS[bs]
        return SimpleNamespace(bloon=b, cost=c)


def _plan(key, bloonset, n, *, t0=1000, first=1010, spacing="allout"):
    cost = _GD.SENDS[bloonset][1] * n
    return SimpleNamespace(key=key, cost=cost, spacing=spacing, sends=tuple(SimpleNamespace(bloonset=bloonset)
                                                                           for _ in range(n)),
                           purchase_ticks=tuple(t0 + 6 + i for i in range(n)), tick0=t0, first_spawn_tick=first,
                           rbe=100)


def _vuln(plan, leak, verdict="broken", offset=0):
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln

    o = ForkOutcome(verdict=verdict, set_key="none", lives_before=150, lives_lost=20, leak_tick=leak, offset=offset)
    return RushVuln(plan=plan, base=o, verdict=verdict)


PROF8 = _profile({8: _row(100, {"YP": 92, "BWZ": 8}, [0.5] * 50 + [3.0] * 45 + [8.0] * 5)})


def _inputs(**kw):
    base = dict(round_=8, now=1000, opp_cash=500.0, opp_income=400.0, payouts=(1100, 1460, 1820),
                latency_ticks=84, margin_ticks=60, react=True, pct=10.0, min_rushes=20)
    return TH.ThreatInputs(**{**base, **kw})


def test_classify_watch_must_react_preempt_hold_by_field():
    field = _plan("field", "PinkGroup1", 1)
    field.spacing, field.sends = "seen", ()  # the rush on our field (an event re-check's plan)
    vs = [_vuln(_plan("react", "PinkGroup1", 3), leak=1010 + 300),  # $270 now, first leak 300 ticks after spawn
          _vuln(_plan("preempt", "PinkGroup1", 3), leak=1010 + 100),  # leaks 100 ticks in: under 84 + 60
          _vuln(_plan("later", "PinkGroup1", 9), leak=1400),  # $810 > $500: one payout away
          _vuln(_plan("watch", "BlackGroup1", 2), leak=1100),  # Black: 8 % of the round's pro rushes
          _vuln(field, leak=1050)]
    rows = {r.plan: r for r in TH.classify(vs, _inputs(), _GD(), PROF8)}
    r = rows["react"]
    assert (r.cls, r.action, r.travel, r.window) == ("must", "react", 300, 300 - 84 - 60)
    r = rows["preempt"]
    assert (r.cls, r.action, r.window) == ("must", "preempt", 100 - 144)
    r = rows["later"]
    # $310 short at $400 income: the first payout after now (1100); the plan's own lead (6) on top
    assert (r.cls, r.action, r.affordable_at, r.needed_by) == ("hold_by", "later", 1100, 1106)
    assert rows["watch"].cls == "watch" and rows["watch"].reach["family_pct"] == 8.0
    assert (rows["field"].cls, rows["field"].action) == ("field", "preempt")
    # threat.react off: every must plan is pre-empted
    rows2 = {r.plan: r for r in TH.classify(vs, _inputs(react=False), _GD(), PROF8)}
    assert rows2["react"].action == "preempt"
    # the window at a later start offset: the leak is measured from that offset's first spawn
    w, travel = TH.react_window(_vuln(_plan("o", "PinkGroup1", 3), leak=1010 + 18 + 300, offset=18), _inputs())
    assert travel == 300 and w == 300 - 144
    # a fork with no leak tick (unresolved) is pre-empted
    rr = TH.classify([_vuln(_plan("u", "PinkGroup1", 3), leak=None, verdict="unresolved")], _inputs(), _GD(), PROF8)
    assert rr[0].action == "preempt" and rr[0].window is None


def test_decide_targets_and_needed_by():
    rows = TH.classify([_vuln(_plan("react", "PinkGroup1", 3), leak=1400),
                        _vuln(_plan("watch", "BlackGroup1", 2), leak=1100)], _inputs(), _GD(), PROF8)
    d = TH.decide(rows)
    assert d.targets == ("react",) and d.react and not d.accept and d.counts() == {"react": 1, "watch": 1}
    d = TH.decide([r for r in rows if r.cls == "watch"])
    assert d.accept and not d.targets
    vs = [_vuln(_plan("later", "PinkGroup1", 9), leak=1400), _vuln(_plan("preempt", "PinkGroup1", 3), leak=1050)]
    rows = TH.classify(vs, _inputs(), _GD(), PROF8)
    d = TH.decide(rows)
    assert d.targets == ("later", "preempt") and not d.react
    # the deadline: the later plan's moved tick vs the pre-empted plan's own first purchase (default rule)
    assert TH.needed_by(rows, vs[:1], lambda v: v.plan.purchase_ticks[0], 1000) == 1106
    assert TH.needed_by(rows, vs, lambda v: v.plan.purchase_ticks[0], 1000) == 1006


def test_affordable_at():
    assert TH.affordable_at(400.0, _inputs()) == 1000  # affordable now
    assert TH.affordable_at(1300.0, _inputs()) == 1460  # $800 short: two payouts
    assert TH.affordable_at(2500.0, _inputs()) == 1820 + 2 * TH.PAYOUT_TICKS  # past the schedule: one per 6 s
    assert TH.affordable_at(1300.0, _inputs(payouts=None)) == 1000 + 2 * TH.PAYOUT_TICKS
    assert TH.affordable_at(1300.0, _inputs(opp_income=0.0)) is None


def test_behaviour_keys_pro_on_default_off():
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.thinks import threat_vote

    d, p = load_behaviour("default"), load_behaviour("pro")
    assert d.get("threat.classes") is None and d.get("leak_tolerance.source") is None
    assert threat_vote(d, 1) == (1, "strict") and threat_vote(d, 5) == (5, "strict")
    assert p.get("threat.classes") is True and p.get("threat.react") is True
    assert p.get("leak_tolerance.source") == "profile" and threat_vote(p, 1) == (5, "majority")


def test_versions_stamp_carries_the_vote():
    from bloonsim.eval.harness import fmt_versions, stamp_spec

    s = stamp_spec("search:default,behaviour=pro")
    assert (s["rng_samples"], s["threat_rng_samples"], s["threat_vote"]) == (1, 5, "majority")
    s0 = stamp_spec("search")
    assert (s0["rng_samples"], s0["threat_rng_samples"], s0["threat_vote"]) == (1, 1, "strict")
    assert "vote 1 samples (threat 5, majority)" in fmt_versions({"bot": s, "engine_hash": "e", "code_commit": "c"})


@pytest.mark.needs_game_data
def test_profile_tolerance_in_the_player(gd):
    """``leak_tolerance.source = profile``: the threat think's tolerance is the profile's table; default unchanged."""
    from bloonsim.decision.config import leak_tolerance

    sp = _spend_helpers()
    tab = PF.load_profile().tolerance_table()
    for rnd in (4, 9, 18):
        p, ms, obs = sp._setup(gd, rnd, 500.0, spec="default,behaviour=pro")
        assert p._tolerance(obs) == min(leak_tolerance(tab, rnd), 149)
        p0, _, obs0 = sp._setup(gd, rnd, 500.0)
        assert p0._tolerance(obs0) == leak_tolerance("0:35,10:15,13:5,22:0", rnd)


# ------------------------------------------------------------------------------------------------------------------
# the vote (real forks on a B3 board)
# ------------------------------------------------------------------------------------------------------------------

def _load(name):
    path = pathlib.Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(f"_tc_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _spend_helpers():
    return _load("test_spend.py")


@pytest.mark.parametrize("tol,cash", [(15, 1500.0), (0, 4000.0)])
def test_majority_vote_on_a_b3_board(gd, tol, cash):
    """K = 5, rule majority on the ``base`` board: every forked plan held or broken / dead under its final set is
    re-asked in 4 RNG redraws; its verdict is the majority's (held if more than half held), the reference run is
    the K = 1 run, and a plan the vote flips carries the vote in its note."""
    from bloonsim.decision.queries import Budget, Query, QuerySpec

    tq = _load("test_queries.py")
    ms = tq._b3(gd, "base")
    plans = tq._hold_plans(gd, ms, cash=cash)
    pol = tq._policy(gd)

    def run(k, rule):
        kw = dict(opp_cash=cash, tolerance=tol, sim_s=15.0, next_decision=ms.tick + tq.PERIOD,
                  period=tq.PERIOD, stamp_delay=0, strip_attacker=False, escalate=2.0, start_offsets="0", max_pairs=3)
        if rule != "strict":
            kw["vote_rule"] = rule
        return Query.run(ms, QuerySpec("THREAT", dict(me=tq.ME, plans=plans, policy=pol, **kw), Budget(40, 150000),
                                       rng_samples=k, query_id=f"THREAT@{ms.tick}"), gd=gd)

    one, five = run(1, "strict"), run(5, "majority")
    assert five.vote["rule"] == "majority" and five.vote["samples"] == 5
    ref = {v.plan.key: v for v in one.answer.vulns
           if (v.verdict == "held" and not v.inferred)
           or (v.verdict in ("broken", "dead") and not v.inferred.startswith(("broken:", "held:")))}
    assert ref, "the board has forked verdicts to vote"
    assert set(five.vote["plans"]) >= set(ref)
    by = {v.plan.key: v for v in five.answer.vulns}
    for key, v1 in ref.items():
        vr = five.vote["plans"][key]
        ss = vr["samples"]
        assert [s["sample"] for s in ss] == [0, 1, 2, 3, 4] and ss[0]["verdict"] == v1.verdict
        held_n = sum(1 for s in ss if s["verdict"] == "held")
        dead_n = sum(1 for s in ss if s["verdict"] == "dead")
        want = "held" if held_n >= 3 else ("dead" if dead_n >= 3 else "broken")
        assert vr["verdict"] == want and by[key].verdict == want, (key, vr)
        if key in five.vote["changed"]:
            assert "rng vote (majority)" in by[key].outcome.note
    assert [t for t in five.answer.trace if not t.get("rng_sample")] == one.answer.trace
    if tol == 0:  # tolerance 0: some plans break, and the vote re-asks the failing ones too
        assert any(v.verdict != "held" for v in ref.values()), [(v.plan.key, v.verdict, v.inferred)
                                                                 for v in one.answer.vulns]
    print("majority vote:", {k: v["verdict"] for k, v in five.vote["plans"].items()}, "changed:", five.vote["changed"])


# ------------------------------------------------------------------------------------------------------------------
# a planted pro-opening decision log: the share of decisions holding eco for a threat
# ------------------------------------------------------------------------------------------------------------------

#: the pros' median income at the round start (docs/decision/ECO_INCOME_TARGET_2026-11-01.md §2), rounds 3-18
PRO_INCOME = {3: 257, 4: 262, 5: 276, 6: 288, 7: 310, 8: 335, 9: 375, 10: 394, 11: 413, 12: 436, 13: 455, 14: 488,
              15: 531, 16: 574, 17: 641, 18: 689}


def _planted_rows():
    """Two decisions per round, rounds 3-18 (32 decisions) of a pro opening and early mid-game: the opponent at the
    pro median income with one income of cash in hand (exact: memory visibility), and the failing plans the
    diagnostic logs show at every such decision (``docs/strategy/results/pro_paired_2026-10-31.md``: Pink, Black /
    Zebra, Ceramic): a Pink group rush the cash pays now (first leak 5 s after its first spawn in the first decision
    of the round, 1 s in the second), a Black (to round 9) or Zebra (from 10) group rush and a Ceramic rush each just
    over the cash (one payout away). Every plan breaks the board and a Bloonchipper fixes them (the fix search's
    answer). Before round 15 the early defence rule of ``pro.json`` already skips the plans over the cash."""
    rows = []
    for rnd, inc in PRO_INCOME.items():
        for j, travel in enumerate((300, 60)):
            cash = float(inc)
            bw = "BlackGroup1" if rnd < 10 else "ZebraGroup1"
            plans = [("PinkGroup1", max(1, int(cash // 90)), travel),
                     (bw, int(cash // (150 if rnd < 10 else 220)) + 1, 400),
                     ("CeramicGroup1", int(cash // 450) + 1, 600)]
            rows.append({"round": rnd, "j": j, "cash": cash, "income": float(inc), "plans": plans})
    return rows


def _planted_decision(gd, row, classes: bool):
    """One planted decision through ``thinks.run_threat`` (the THREAT / FIX queries planted), the player's
    ``_finish_threat``, ``_apply_due`` and ``_spend``; returns (eco held for a threat, the class counts)."""
    from bloonsim.decision import thinks
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.search import DefenceCandidate, FixReport
    from bloonsim.decision.thinks import ThinkContext, ThinkInput, run_threat
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower

    sp = _spend_helpers()
    p, ms, obs = sp._setup(gd, row["round"], 1200.0, spec="default,behaviour=pro")
    if not classes:  # the pro behaviour as on main: no threat keys
        p.behaviour = p.behaviour.with_params({"threat.classes": False})
    p._cycle = CycleBudget(max_forks=None, max_ticks=None)
    t = int(obs.tick)
    vulns = []
    for i, (bs, n, travel) in enumerate(row["plans"]):
        d = gd.send(bs)
        plan = SimpleNamespace(key=f"{n}x{bs}|allout", cost=float(d.cost) * n, spacing="allout",
                               sends=tuple(SimpleNamespace(bloonset=bs) for _ in range(n)),
                               purchase_ticks=tuple(t + 6 + k for k in range(n)), tick0=t, first_spawn_tick=t + 12,
                               rbe=100)
        o = ForkOutcome(verdict="broken", set_key="none", lives_before=150, lives_lost=30, leak_tick=t + 12 + travel)
        vulns.append(RushVuln(plan=plan, base=o, verdict="broken"))
    rep = VulnReport(tick=t, me=0, tolerance=5, armed=(), vulns=vulns, plans_total=len(vulns))
    x0, y0 = side_spots(load_book(), "park", p.info.my_map_side)["Bloonchipper"][0]
    cand = DefenceCandidate(actions=(PlaceTower("Bloonchipper", x0, y0),), cost=p.knowledge.place_cost("Bloonchipper"),
                            label="new:Bloonchi")
    fix = FixReport(choice=cand, held_all=True, lives_lost=0, baseline_lost=0)

    def fake_query(ctx, kind, state, params, budget=None, **kw):
        if kind == "FIX":
            assert {v.plan.key for v in params["report"].failing} <= {v.plan.key for v in rep.failing}
        return SimpleNamespace(answer=rep if kind == "THREAT" else fix)

    pays = (t + 120, t + 480, t + 840)
    early = {"round_limit": 15, "round_": row["round"], "cash": row["cash"], "income": row["income"], "now": t,
             "payouts": pays}
    x = {"survive": False, "event": False, "allowance": 0, "early": early, "cands": [cand], "fix_forks": 14,
         "cycle": None, "vuln_fix_forks": 14, "me": 0, "policy": None, "fix_threats": 2, "plan_discount": 0.5,
         "common": {}, "race_ok": False, "race": {}}
    if classes:
        x["classes"] = TH.ThreatInputs(round_=row["round"], now=t, opp_cash=row["cash"], opp_income=row["income"],
                                       payouts=pays, latency_ticks=int(p.scfg.latency_ticks),
                                       margin_ticks=int(p.behaviour.get("threat.react_margin_ticks", 60)),
                                       react=bool(p.behaviour.get("threat.react", False)))
    inp = ThinkInput(kind="threat", tick=t, round=row["round"], state=None, qkind="THREAT", params={}, budget=None,
                     applies_at=t + 84, extra=x,
                     fin=dict(t0=time.perf_counter(), event=None, survive=False, tol=5, latency=84,
                              opp_cash=row["cash"], regime="eco", lives=150, rec=None, counter=None, base=None))
    orig = thinks.run_query
    thinks.run_query = fake_query
    try:
        out = run_threat(inp, None, ThinkContext(gd=gd, behaviour=p.behaviour, forks=None))
    finally:
        thinks.run_query = orig
    p._finish_threat(obs, inp, out, None)
    later = replace(obs, tick=t + 84)
    p._apply_due(later)
    p._spend(later, [], [])
    held = p.last_arbitration.eco_held in ("fix", "danger")
    cls = out.extra.get("classes")
    return held, (cls.counts() if cls is not None else {}), p


@pytest.mark.needs_game_data
def test_planted_pro_opening_hold_share(gd):
    """The planted log (``_planted_rows``): with the classes off (``pro.json`` as on main) every decision holds eco
    for a threat (the fix hold of the must-hold-everything rule); with them on, only the decisions with a must-now
    Pink rush that leaks inside the live latency (pre-empted) or a later plan whose hold the income until its
    deadline does not cover hold: the watch plans (outside the round's pro profile) and the react ones hold nothing."""
    rows = _planted_rows()
    before = [_planted_decision(gd, r, False) for r in rows]
    after = [_planted_decision(gd, r, True) for r in rows]
    share_b = sum(h for h, _, _ in before) / len(rows)
    share_a = sum(h for h, _, _ in after) / len(rows)
    counts: dict[str, int] = {}
    for _, c, _ in after:
        for k, n in c.items():
            counts[k] = counts.get(k, 0) + n
    early = [i for i, r in enumerate(rows) if r["round"] <= 14]
    share_a14 = sum(after[i][0] for i in early) / len(early)
    print(f"planted pro-opening log: {len(rows)} decisions; holding eco for a threat {share_b:.2f} -> {share_a:.2f} "
          f"(rounds 3-14, {len(early)} decisions: -> {share_a14:.2f}); classes {counts}")
    assert share_b == 1.0
    assert share_a < 0.6
    assert all(counts.get(k, 0) > 0 for k in ("watch", "react", "preempt", "hold_by")), counts
    # a react need waits for the send: no hold; the rush event makes it due
    react_rows = [(r, p) for r, (h, c, p) in zip(rows, after) if p._need is not None and p._need.state == "react"]
    assert react_rows
    _, p = react_rows[0]
    assert p.last_arbitration.eco_held != "fix"
    assert any("mode" in rec and rec.get("mode") == "class" for rec in p.vuln_trace)
