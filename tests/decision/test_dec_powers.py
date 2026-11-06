"""[dec-powers] Powers and modifiers in the kill scan and the survival scan (owner, 2026-11-04: "rushes / defences
include using powers right? it should always know current powers and have a decision on when to use them. rushes
should also include camo / regrow modifiers"; "monkey glue worked but ... no bloon boosts activated"; "moab was first
right"; "dont send everything on the same tick remember somewhat human behavior").

E10 match 4 (``game_data/live_sessions/e10_match4``): our loadout's Bloon Boost was BloonPower_ImprovedBoost (x1.4,
12 s, 3 uses) and every layer named BloonPower_Boost: ``rushes.PowerAvail.from_state`` found no tracker, so the lattice
had no boosted plan in 140 kill thinks and no kill order carried a boost; the act log has ActivatePower three times,
all Monkey Glue. The kill order 8xZebraSpaced1+1xMOABSpaced1 sent its Zebras before the MOAB (the composition order,
the better RBE per $ first), while 83 of 92 mixed pro rushes start with the MOAB-class send. The positions here are
the trace's own states (the importer's fork base), some with a planted board (named in each test).
"""

from __future__ import annotations

import gzip
import json
from dataclasses import replace

import pytest

from tests.conftest import game_data_path

pytestmark = pytest.mark.needs_game_data

M4 = game_data_path("live_sessions/e10_match4")
M4_TRACE = M4 / "traces" / "validation" / "btdb_20261104_163025_supermonkey_Arena_m1.btrace"
#: the positions read from the trace (one importer pass): round 12 (Monkey Glue holds the field), round 12 (the
#: planted camo-blind board), round 18 (the first kill)
T_GLUE, T_CAMO, T_KILL = 12300, 12602, 18383
PRO_LATTICE = dict(spacing_options="human,spaced:2", order="pro", board_camo=True, boost_variants=True, horizon_s=2.0,
                   max_pairs=8)
_CACHE: dict = {}


def _need_trace() -> None:
    if not M4_TRACE.is_file():
        pytest.skip(f"{M4_TRACE} not present (live session data is git-ignored)")


def _states() -> tuple[dict, object]:
    """{tick: fork base} at the three positions and the match's game data."""
    if "states" not in _CACHE:
        from bloonsim.live.importer import Importer, LiveContext, snapshots_of
        from bloonsim.live.state import fork_base
        from bloonsim.trace import dataset as DS

        tc = DS.open_context(str(M4_TRACE))
        imp = Importer(LiveContext.from_trace_context(tc))
        want, out = sorted({T_GLUE, T_CAMO, T_KILL}), {}
        for s in snapshots_of(tc.trace.frames()):
            imp.update(s)
            if s.tick >= want[0]:
                out[want.pop(0)] = fork_base(imp)
                if not want:
                    break
        _CACHE["states"] = (out, imp.gd)
    return _CACHE["states"]


def _state(tick: int):
    from bloonsim.match.snapshot import clone_state

    states, gd = _states()
    return clone_state(states[tick], drop_events=True), gd


# ------------------------------------------------------------------------------------------------------------------
# (b) our Bloon Boost: why it never fired, and the fix
# ------------------------------------------------------------------------------------------------------------------
def test_match4_improved_boost_was_invisible_to_the_lattice():
    """At t18383 (round 18, ImprovedBoost 3 uses, ready): the rule before (BloonPower_Boost only) sees no boost, so
    the lattice has no boosted plan; ``boost_variants`` finds BloonPower_ImprovedBoost, the lattice offers the boost
    modes, and the kill fork fires that power (``KillFinder.boost_power``)."""
    _need_trace()
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.rushes import PowerAvail, lattice_for_state

    ms, gd = _state(T_KILL)
    assert {t.power for t in ms.players[0].powers} == {"TrackPower_MonkeyGlue", "EconomyPower_EcoBoost",
                                                       "BloonPower_ImprovedBoost"}
    assert PowerAvail.from_state(ms, 0, gd).bloon_boost_ready_in is None
    before = lattice_for_state(ms, 0, gd, cash=float(ms.players[0].cash), spacing_options="allout,spaced:2")
    assert before.modes == ["none"] and not [p for p in before.plans(256) if p.boost != "none"]
    pw = PowerAvail.from_state(ms, 0, gd, variants=True)
    assert pw.power == "BloonPower_ImprovedBoost" and pw.bloon_boost_ready_in == 0.0
    after = lattice_for_state(ms, 0, gd, cash=float(ms.players[0].cash), **PRO_LATTICE)
    assert after.modes == ["none", "first", "mid"] and [p for p in after.plans(256) if p.boost == "first"]
    kf = KillFinder(ms, 1, gd)
    try:
        assert kf.boost_power == "BloonPower_ImprovedBoost"
    finally:
        kf.close()


@pytest.mark.skipif(not (M4 / "dec.jsonl.gz").exists(), reason="E10 match 4 session logs not present (git-ignored)")
def test_match4_logs_no_kill_order_had_a_boost_and_none_fired():
    """The live logs: every kill order's params say ``boost: false``, no kill think answer names a boost, and the
    act log's ActivatePower rows are Monkey Glue only."""
    recs = [json.loads(x) for x in gzip.open(M4 / "dec.jsonl.gz", "rt") if x.strip()]
    starts = [o for r in recs if r.get("type") == "decision" for o in r.get("options") or []
              if o.get("kind") == "send_plan" and o.get("event") == "start"]
    assert starts and all("boost" not in o["key"] for o in starts)
    assert all(not (o.get("params") or {}).get("boost") for o in starts)
    answers = [str(t.get("answer", "")) for r in recs if r.get("type") == "decision" for t in r.get("thinks") or []
               if t.get("kind") == "kill"]
    assert answers and not [a for a in answers if "boost" in a]
    acts = [json.loads(x) for x in (M4 / "act.jsonl").read_text().splitlines() if x.strip()]
    powers = [a["action"] for a in acts if a["kind"] == "ActivatePower"]
    assert powers and all("TrackPower_MonkeyGlue" in a for a in powers)


@pytest.fixture
def lead_timing():
    """The lead boost timing (``powers.boost_timing`` "first"): pro.json's "exit" times every human boost after its
    anchor send ([boost-exit], a boost after the last send included), so the lead-timing tests force it."""
    from bloonsim.decision import burst

    burst.set_boost_timing("first")
    yield
    burst.set_boost_timing(None)


def test_match4_round18_boost_sits_right_before_the_moab_send(lead_timing):
    """[dec-boost-timing] t18383, the human spacing, boost ``first``: the boost is ``burst.boost_lead`` ticks before
    the plan's first MOAB-class send (the pros' p10 under the cover cap), after every send before it (the lattice
    order: Zebras first), and right before the first send of a no-blimp plan."""
    _need_trace()
    from bloonsim.decision import burst
    from bloonsim.decision.rushes import lattice_for_state

    ms, gd = _state(T_KILL)
    seen = {"moab_first": 0, "moab_later": 0, "no_blimp": 0}
    for order in ("pro", "lattice"):
        lat = lattice_for_state(ms, 0, gd, cash=float(ms.players[0].cash), **dict(PRO_LATTICE, order=order))
        for p in lat.plans(256):
            if p.boost != "first" or p.spacing != "human":
                continue
            moab = [i for i, s in enumerate(p.sends) if s.bloonset.startswith(("MOAB", "BFB", "ZOMG", "DDT"))]
            a = moab[0] if moab else 0
            lead = p.purchase_ticks[a] - p.boost_tick
            assert lead == max(1, round(burst.MOAB_LEAD_Q[0][1] if moab else burst.FIRST_LEAD_Q[0][1])), p.key
            assert all(t < p.boost_tick for t in p.purchase_ticks[:a]), p.key
            seen["no_blimp" if not moab else "moab_later" if a else "moab_first"] += 1
    assert all(seen.values()), seen


def test_burst_gaps_are_drawn_from_the_pro_distribution():
    """``decision.burst``: a 9-send burst of one set has 8 gaps, each within the pros' same-set distribution
    (``rush_burst.json``: p0 .. p100), not all equal, at least one tick; a set change draws from the set-change
    distribution; the draw is a pure function of the plan (the same schedule in every think)."""
    from bloonsim.decision import burst

    t = burst.table()
    same, change = t["gaps"]["same"], t["gaps"]["change"]
    assert same["n"] > 1000 and same["p50"] <= 20 and change["p50"] > same["p50"]  # ticks: 0.2 s vs ~0.9 s
    assert t["order"]["moab_first_share"] > 0.5
    gaps, lead = burst.gaps_for(["ZebraSpaced1"] * 9, "9xZebraSpaced1")
    assert len(gaps) == 8 and len(set(gaps)) > 1
    assert all(max(1, same["grid"][0]) <= g <= same["grid"][-1] for g in gaps), gaps
    assert sorted(gaps)[len(gaps) // 2] <= same["p90"]
    assert 1 <= lead <= t["boost"]["lead"]["p50"]
    # [dec-boost-timing] the boost lead before the anchor send: within the pros' p10 .. p50, at the p10 under the
    # cover cap (a MOAB-class crossing exceeds the 12 s window)
    for key in ("1xBFBSpaced1", "1xMOABSpaced1+8xZebraSpaced1", "9xZebraSpaced1"):
        for blimp, q in ((True, burst.MOAB_LEAD_Q), (False, burst.FIRST_LEAD_Q)):
            free = burst.boost_lead(key, blimp, cover_cap_ticks=None)
            assert round(q[0][1]) <= free <= round(q[-1][1]) + 1, (key, free)
            assert burst.boost_lead(key, blimp) == max(1, round(q[0][1]))
    assert burst.gaps_for(["ZebraSpaced1"] * 9, "9xZebraSpaced1") == (gaps, lead)
    g2, _ = burst.gaps_for(["MOABSpaced1", "ZebraSpaced1"], "1xMOABSpaced1+1xZebraSpaced1")
    assert change["grid"][0] <= g2[0] <= change["grid"][-1]


def _planted(gd, *, rnd=19, cash=6000.0, elapsed=30.0):
    """A planted match (Boosts Only powers: Tower Boost, Bloon Boost, Red Hot Spikes) with every power ready."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from tests.decision.test_enact_reactions import MATCH3, OPP

    cfg = MatchConfig(map_name="concrete_alley", loadouts=(Loadout(MATCH3), Loadout(OPP)), seed=1,
                      lottery_tower=True)
    ps = PlayerSpec(cash=cash, income=250.0, lives=150,
                    power_elapsed={p: elapsed for p in ("TowerPower_Boost", "BloonPower_Boost",
                                                        "TrackPower_RedHotSpikes")})
    sc = Scenario(config=cfg, round=rnd, time_into_round=1.0,
                  players=(ps, PlayerSpec(cash=650.0, income=250.0, lives=150)))
    return Match.from_state(build_state(sc, gd), gd)


def _pro_driver(gd, m):
    from tests.decision.test_enact_reactions import Driver

    d = Driver(gd, m)
    d.p.behaviour = d.p.behaviour.with_params({"kill.burst": "pro", "powers.boost_variants": True,
                                               "powers.log": True, "scan.powers": True, "kill.scan": True,
                                               "sends.burst": 4})
    return d


# ------------------------------------------------------------------------------------------------------------------
# the kill order as one burst
# ------------------------------------------------------------------------------------------------------------------
def _boosted_mixed_plan(m, gd):
    from bloonsim.decision.rushes import lattice_for_state

    lat = lattice_for_state(m.state, 0, gd, cash=6000.0, **PRO_LATTICE)
    plans = [p for p in lat.plans(256) if p.boost == "first" and p.spacing == "human"
             and any(s.bloonset.startswith("MOAB") for s in p.sends) and len(p.sends) >= 4]
    assert plans
    return min(plans, key=lambda p: (len(p.sends), p.key))
