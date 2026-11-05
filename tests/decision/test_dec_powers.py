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


def _find_kill(ms, gd, plans, lat, **kw):
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.killfinder import KillBudget, defender_delay, find_kill

    cfg = SearchConfig()
    reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
    return find_kill(ms, 1, plans, KillBudget(max_forks=40, refine_forks=0), gd=gd, sim_s=cfg.kill_sim_s,
                     reactions=reactions, reaction_delay=defender_delay(None, 0.1)[0], places=True,
                     defender_forks=cfg.kill_defender_forks, expand=lat.siblings, robust_mode="single", **kw)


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


def test_match4_round18_pro_kill_moab_first_boost_and_human_gaps():
    """t18383 with the pro lattice (MOAB-class first, the pros' gaps, our boost): the kill finder's best is a robust
    kill whose first send is the MOAB, fired with ImprovedBoost just before it (``boost_twin``: kept because the
    unboosted twin kills later or not at all); its burst (``RushPlan.burst``) is [power, MOAB, Zebra, ...] with gaps
    that are not all equal; the same position with the rule before (Zebras first, all-out) dies later."""
    _need_trace()
    from bloonsim.decision.rushes import lattice_for_state

    ms, gd = _state(T_KILL)
    cash = float(ms.players[0].cash)
    lat = lattice_for_state(ms, 0, gd, cash=cash, income=float(ms.players[0].income), **PRO_LATTICE)
    plans = lat.plans(256)
    assert len(plans) <= 256
    res = _find_kill(ms, gd, plans, lat, variants=lat.variant_plans, variant_top=2, boost_twin=True)
    assert res.verdict == "kill" and res.best is not None, res.as_dict()
    v = res.best
    assert v.plan.sends[0].bloonset.startswith("MOAB") and v.plan.spacing == "human", v.plan.key
    burst = v.plan.burst("BloonPower_ImprovedBoost")
    if v.plan.boost == "exit":
        # [boost-exit] the MOAB send first, the boost after it, right before the MOAB comes out of his queue
        assert burst[0][1] == "send" and burst[0][2].startswith("MOAB"), burst
        pw = [b for b in burst if b[1] == "power"]
        assert len(pw) == 1 and pw[0][0] > burst[0][0], burst
    elif v.plan.boost != "none":
        assert burst[0][1:] == ("power", "BloonPower_ImprovedBoost") and burst[1][2].startswith("MOAB"), burst
        assert "boost kept" in v.note, v.note
    sends = [b for b in burst if b[1] == "send"]
    gaps = [b[0] - a[0] for a, b in zip(sends, sends[1:5])]
    assert all(g >= 1 for g in gaps) and len(set(gaps)) > 1, gaps
    old = lattice_for_state(ms, 0, gd, cash=cash, income=float(ms.players[0].income),
                            spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)
    r0 = _find_kill(ms, gd, old.plans(256), old)
    assert r0.verdict == "kill" and r0.best.plan.sends[0].bloonset.startswith("Zebra")
    assert v.death_tick is not None and r0.best.death_tick is not None and v.death_tick < r0.best.death_tick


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


# ------------------------------------------------------------------------------------------------------------------
# (a) camo / regrow
# ------------------------------------------------------------------------------------------------------------------
def _camo_blind_board(ms, gd):
    """Match 4's round-12 board with every camo-detecting tower of his replaced by camo-blind Tack and Bomb Towers
    (2/2, four per land spot; the water tower removed): a board that holds every plain rush our $900 buys."""
    from bloonsim.decision.player import tower_damage
    from bloonsim.engine import towers as etowers
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    sd = ms.sides[1]
    for t in list(sd.towers.values()):
        seq = tuple(t.upgrade_seq)
        d = tower_damage(gd, t.type_name, seq.count(0), seq.count(1)) if t.kind == "tower" else None
        if d is None or not d[1]:
            continue
        x, y, water = t.x, t.y, t.type_name in ("MonkeyBuccaneer", "MonkeySub")
        etowers.remove_tower(sd, ctx, t.id)
        if water:
            continue
        for i, typ in enumerate(("TackTower", "BombTower", "TackTower", "BombTower")):
            etowers.create_tower(sd, gd, ctx, typ, x + 14.0 * (i % 2), y + 14.0 * (i // 2), owner=1,
                                 price_paid=500.0, upgrade_seq=(0, 0, 1, 1))


def test_camo_kill_found_against_a_camo_blind_board():
    """t12602 with the planted camo-blind board and $900: no plain plan kills (at most a few lives), the near-kill
    step (``Lattice.variant_plans`` from the closest camo+regrow plans) finds a robust camo kill."""
    _need_trace()
    from bloonsim.decision.rushes import board_camo_detection, lattice_for_state

    ms, gd = _state(T_CAMO)
    _camo_blind_board(ms, gd)
    ms.players[0].cash = 900.0
    assert board_camo_detection(ms, 1, gd) == "none"
    lat = lattice_for_state(ms, 0, gd, cash=900.0, income=float(ms.players[0].income), **PRO_LATTICE)
    plans = lat.plans(256)
    plain = [p for p in plans if not any(s.camo for s in p.sends)]
    r0 = _find_kill(ms, gd, plain, lat)
    assert r0.verdict == "none" and max(v.lives_taken for v in r0.evaluated) < 20
    res = _find_kill(ms, gd, plans, lat, variants=lat.variant_plans, variant_top=2)
    assert res.verdict == "kill" and res.variants > 0, res.as_dict()
    assert all(s.camo for s in res.best.plan.sends) and res.best.robust


def test_camo_variants_pruned_against_a_camo_detecting_board_and_the_lattice_is_bounded():
    """``board_camo``: with his one camo-blind tower removed every popping tower sees camo (``all``): no plan of
    the lattice has a camo send (they cost more and change no target); without the key camo plans are there. The
    lattice stays within ``max_plans`` (256) with the human spacing and every boost mode, and a plan's variants are
    at most 8."""
    _need_trace()
    from bloonsim.decision.player import tower_damage
    from bloonsim.decision.rushes import board_camo_detection, lattice_for_state
    from bloonsim.engine import towers as etowers
    from bloonsim.engine.phases import StepContext

    ms, gd = _state(T_KILL)
    assert board_camo_detection(ms, 1, gd) == "some"  # his Buccaneer 2/1 sees no camo
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    for t in list(ms.sides[1].towers.values()):
        seq = tuple(t.upgrade_seq)
        d = tower_damage(gd, t.type_name, seq.count(0), seq.count(1)) if t.kind == "tower" else None
        if d is not None and d[0] and not d[1]:
            etowers.remove_tower(ms.sides[1], ctx, t.id)
    assert board_camo_detection(ms, 1, gd) == "all"
    kw = dict(PRO_LATTICE, board_camo=False)
    with_camo = lattice_for_state(ms, 0, gd, cash=float(ms.players[0].cash), **kw).plans(256)
    pruned = lattice_for_state(ms, 0, gd, cash=float(ms.players[0].cash), **PRO_LATTICE)
    plans = pruned.plans(256)
    assert [p for p in with_camo if any(s.camo for s in p.sends)]
    assert plans and not [p for p in plans if any(s.camo for s in p.sends)]
    assert len(plans) <= 256 and len(with_camo) <= 256
    assert all(len(pruned.variant_plans(p)) <= 8 for p in plans[:20])


# ------------------------------------------------------------------------------------------------------------------
# (c) the survival scan's free holds
# ------------------------------------------------------------------------------------------------------------------
def test_match4_scan_holds_with_monkey_glue_over_the_upgrades():
    """t12300 (round 12, 116 lives, Monkey Glue 2 uses left): the no-purchase forecast loses 4 lives; Monkey Glue
    near the exit holds without a loss and every upgrade that also holds (the Ace's $3,300 2/3 among them) costs
    cash: the scan chooses the glue (cost 0)."""
    _need_trace()
    from bloonsim.decision.reactions import track_point
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.decision.vulnfinder import scan_field, scan_fix
    from bloonsim.match.actions import ActivatePower
    from tests.decision.test_field_scan import _horizon, _upgrades

    ms, gd = _state(T_GLUE)
    glue = next(t for t in ms.players[0].powers if t.power == "TrackPower_MonkeyGlue")
    assert glue.max_uses - glue.uses == 2
    sd = ms.sides[0]
    pt = track_point(gd, sd.map_name, sd.map_side, "TrackPower_MonkeyGlue", 0.85)
    cands = [DefenceCandidate(actions=(ActivatePower("TrackPower_MonkeyGlue", x=pt[0], y=pt[1]),), cost=0.0,
                              label="power:MonkeyGlue", kind="power")] + _upgrades(ms, gd)
    hz = _horizon(ms)
    base = scan_field(ms, 0, gd, horizon=hz, max_loss=3)
    assert base.lost == 4 and not base.dead and base.failing
    res = scan_fix(ms, 0, gd, cands, horizon=hz, max_loss=3, cash=1e9, base=base, max_forks=40)
    rows = {lb: (c, lost, dead) for lb, c, lost, dead in res.table}
    assert res.choice is not None and res.choice.label == "power:MonkeyGlue" and res.choice_lost == 0, res.table
    held = sorted(c for lb, (c, lost, dead) in rows.items() if not dead and lost <= 3 and c > 0)
    assert held, rows  # upgrades hold too ($300 / $500 ...), and cost cash
    assert rows["up:Monkey#230.1->13"][0] == 3300.0  # the Ace's $3,300 tier: dearer still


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


def test_power_candidates_skip_a_power_on_cooldown_or_the_global_lock(gd):
    """``SearchPlayer._power_candidates`` (the scan's free holds): Red Hot Spikes ready -> offered (placed on our
    route); Tower Boost cooling down (``ready_in`` > 0) -> not offered; no use left -> not; the global power lock
    after our last power use -> nothing; Bloon Boost (not defensive) never."""
    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.step()
        p = d.p
        obs = d.obs()
        belief = m.state
        names = {c.label for c in p._power_candidates(obs, belief)}
        assert {"power:Boost", "power:RedHotSpikes"} <= names and "power:ImprovedBoost" not in names, names
        views = tuple(replace(v, ready_in=9.0) if v.power == "TowerPower_Boost" else v for v in obs.me.powers)
        cool = replace(obs, me=replace(obs.me, powers=views))
        names = {c.label for c in p._power_candidates(cool, belief)}
        assert "power:Boost" not in names and "power:RedHotSpikes" in names, names
        views = tuple(replace(v, uses_left=0) if v.power == "TrackPower_RedHotSpikes" else v for v in views)
        used = replace(obs, me=replace(obs.me, powers=views))
        assert not [c for c in p._power_candidates(used, belief) if c.kind == "power"]
        p._power_used_tick = int(obs.tick)
        assert p._power_lock_left(obs) > 0.0 or float(gd.rules.power_global_cooldown) == 0.0
        if float(gd.rules.power_global_cooldown) > 0.0:
            assert not [c for c in p._power_candidates(obs, belief) if c.kind == "power"]
    finally:
        d.close()


def test_a_scan_power_need_is_issued_as_a_power_use(gd):
    """A fix need whose candidate is a power use (the scan's choice) goes out as ActivatePower at once (cost 0); the
    rule before dropped it (``_action_cost`` prices only placements and upgrades)."""
    from bloonsim.decision.actions import FixNeed
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import ActivatePower

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.step()
        p = d.p
        now = int(m.state.tick)
        act = ActivatePower("TowerPower_Boost")
        cand = DefenceCandidate(actions=(act,), cost=0.0, label="power:Boost", kind="power")
        p._need = FixNeed(cand=cand, created=now, expires=now + 600, needed_by=now, source="scan", plans=("field",))
        acts = d.step()
        assert act in acts, acts
    finally:
        d.close()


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


def test_kill_order_burst_is_boost_then_sends_in_plan_order(gd, lead_timing):
    """``kill.burst`` "pro": the order's first decision issues [ActivatePower(boost), SendBloons(MOAB...), the next
    sends...] in that order, the MOAB first; each input carries its intended tick (``burst_out``: the boost at or
    before its send, the sends at the plan's drawn gaps, not all on one tick)."""
    from bloonsim.match.actions import ActivatePower, SendBloons

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        from bloonsim.decision.actions import Actuation, SendPlanAction
        from bloonsim.players.scripted import _Budget

        d.step()
        p = d.p
        p._pending = [q for q in p._pending if q.kind != "send"]  # the planted match never applies the eco sends
        p._decision_out = []
        p.burst_out = []
        obs = d.obs()
        plan = _boosted_mixed_plan(m, gd)
        k = p._order_from_plan(plan, int(obs.tick), obs=obs)
        assert k.burst == "pro" and k.power == "BloonPower_Boost" and k.schedule
        p._dec_period = 60  # the next decision 60 ticks on (live: about 50)
        acts = SendPlanAction.of(k).emit(obs, Actuation(p, _Budget(6000.0), []))
        kinds = [type(a).__name__ for a in acts if isinstance(a, (ActivatePower, SendBloons))]
        assert kinds[0] == "ActivatePower" and acts[0].power == "BloonPower_Boost", acts
        sends = [a for a in acts if isinstance(a, SendBloons)]
        assert sends and sends[0].bloonset == plan.sends[0].bloonset and sends[0].bloonset.startswith("MOAB")
        assert [s.bloonset for s in sends] == [s.bloonset for s in plan.sends[:len(sends)]]
        out = p.burst_out
        assert out[0][1] == "power" and out[1][1] == "send" and out[0][0] <= out[1][0]
        ticks = [t for t, k, _ in out if k == "send"]
        assert len(set(ticks)) > 1 and ticks == sorted(ticks), out
    finally:
        d.close()


def test_a_late_burst_keeps_its_gaps(gd, lead_timing):
    """A burst whose first input is held past its planned tick (the queue, the cash) starts when it can: the whole
    schedule moves by that delay, the boost's lead and the drawn gaps kept (not every input on the release tick)."""
    from bloonsim.decision.actions import Actuation, SendPlanAction
    from bloonsim.players.scripted import _Budget

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.step()
        p = d.p
        p._pending = [q for q in p._pending if q.kind != "send"]
        p._decision_out = []
        p.burst_out = []
        obs = d.obs()
        plan = _boosted_mixed_plan(m, gd)
        k = p._order_from_plan(plan, int(obs.tick) - 300, obs=obs)  # created 300 ticks ago, nothing issued
        k.expires = int(obs.tick) + 6000
        p._dec_period = 60
        SendPlanAction.of(k).emit(obs, Actuation(p, _Budget(6000.0), []))
        out = p.burst_out
        assert out and out[0][1] == "power" and k.delay == 300
        planned = [t for t, kind, _ in k.schedule]
        issued = [t for t, _, _ in out]
        assert issued == [t + 300 for t in planned[:len(issued)]], (issued, planned)
    finally:
        d.close()


def test_kill_order_burst_holds_whole_when_its_first_send_cannot_go_out(gd, lead_timing):
    """The order's emission (``SendPlanAction.emit``) when its first send cannot go out: refused by the game as
    locked (``EnactMemory``), or unaffordable: nothing of the order goes out, the boost neither (the rule before
    fired the boost first and skipped a send the menu showed locked); with the cash it goes out boost first."""
    from bloonsim.decision.actions import Actuation, SendPlanAction
    from bloonsim.match.actions import ActivatePower, SendBloons
    from bloonsim.players.scripted import _Budget

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.step()
        p = d.p
        plan = _boosted_mixed_plan(m, gd)
        first = plan.sends[0].bloonset

        def emit(cash: float) -> tuple[list, object]:
            obs = d.obs()
            k = p._order_from_plan(plan, int(obs.tick), obs=obs)
            p._dec_period = 600
            return SendPlanAction.of(k).emit(obs, Actuation(p, _Budget(cash), [])), k

        acts, k = emit(50.0)  # not even the first send
        assert acts == [] and not k.boosted and k.issued == 0
        d.lp.note_results([d.result(SendBloons(first), "refused",
                                    f"refused by the game rule: send_locked: the UI tree shows the send cell {first}"
                                    " disabled", {"rejected": "send_locked"})])
        d.step()
        assert first in p._locked_sets()
        acts, k = emit(6000.0)
        assert not [a for a in acts if isinstance(a, (ActivatePower, SendBloons))], acts
        assert not k.boosted and k.issued == 0
        p.enact.locked.clear()
        p._pending = [q for q in p._pending if q.kind != "send"]  # the planted match never applies the eco sends
        assert first not in p._locked_sets() and p._queue_capacity(d.obs()) > 0
        acts, k = emit(6000.0)
        assert isinstance(acts[0], ActivatePower) and isinstance(acts[1], SendBloons) and k.boosted
    finally:
        d.close()


def test_power_row_and_lines_reach_the_kill_scan_row(gd):
    """``powers.log``: every decision's kill scan row carries both sides' powers (name, uses left, seconds to
    ready) and our global lock; a ``powers:`` order line is written when a power's uses or readiness changes."""
    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.step()
        row = d.p._kill_scan_row
        assert row is not None and "powers" in row, row
        me = {r[0] for r in row["powers"]["me"]}
        assert {"TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"} <= me
        assert any(" powers: ours " in o for o in d.p.orders)
    finally:
        d.close()
