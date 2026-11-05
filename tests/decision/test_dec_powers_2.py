"""[dec-powers-2] The survival scan's power reserve and the eco policy's Eco Boost, from the pro table
(``bloonsim/decision/power_use.json``, ``python -m bloonsim.decision.power_use build``: 285 pro matches).

The E10 match-4 dry-chain replay with ``scan.powers`` (branch dec-powers) spent all three Monkey Glue uses in rounds
1-3 (t1461, t2223, t3009) and never fired its Eco Boost. The positions are the match-4 trace's own states (the
importer's fork base); the round-18 rush is planted (10 x ZebraSpaced1 queued onto our side at t18686, the tick of
the real match's second Glue).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.decision.test_dec_powers import M4_TRACE, _need_trace, _planted, _pro_driver

pytestmark = pytest.mark.needs_game_data

#: the scan searches' fork points of the replay's three Glue uses (rounds 1, 2, 3) and the real match's second Glue
T_R1, T_R2, T_R3, T_R18 = 1401, 2163, 2949, 18686
GLUE = "TrackPower_MonkeyGlue"
_CACHE: dict = {}


def _states():
    if "states" not in _CACHE:
        from bloonsim.live.importer import Importer, LiveContext, snapshots_of
        from bloonsim.live.state import fork_base
        from bloonsim.trace import dataset as DS

        tc = DS.open_context(str(M4_TRACE))
        imp = Importer(LiveContext.from_trace_context(tc))
        want, out = sorted({T_R1, T_R2, T_R3, T_R18}), {}
        for s in snapshots_of(tc.trace.frames()):
            imp.update(s)
            if s.tick >= want[0]:
                out[want.pop(0)] = fork_base(imp)
                if not want:
                    break
        _CACHE["states"] = (out, imp.gd)
    return _CACHE["states"]


def _driver(tick, rush=None):
    """The pro live player (reserve on) on the match-4 state at ``tick`` (a planted rush queued onto our side)."""
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    states, gd = _states()
    m = Match.from_state(clone_state(states[tick], drop_events=True), gd)
    if rush is not None:
        m.state.players[1].cash = 1e6
        m.submit(1, [SendBloons(rush[0])] * rush[1])
        m.step(2)
    d = _pro_driver(gd, m)
    d.p.behaviour = d.p.behaviour.with_params({"scan.power_reserve": True})
    return d, m, gd


def _with_uses(obs, power, uses_left):
    views = tuple(replace(v, uses_left=uses_left) if v.power == power else v for v in obs.me.powers)
    return replace(obs, me=replace(obs.me, powers=views))


def _scan(d, m, gd, obs, *, power_over="player"):
    from bloonsim.decision.vulnfinder import scan_field, scan_fix
    from tests.decision.test_field_scan import _horizon

    p = d.p
    cash = float(obs.me.cash)
    cands = p._power_candidates(obs, m.state) + list(p._defence_candidates(obs, m.state, cap=cash, limit=24))
    hz = _horizon(m.state)
    base = scan_field(m.state, 0, gd, horizon=hz, max_loss=10)
    po = p._power_over(obs) if power_over == "player" else power_over
    return base, scan_fix(m.state, 0, gd, cands, horizon=hz, max_loss=10, cash=cash, base=base, max_forks=40,
                          power_over=po)


# ------------------------------------------------------------------------------------------------------------------
# the table and its rules
# ------------------------------------------------------------------------------------------------------------------
def test_power_use_table_rules():
    """The measured table's rules: Monkey Glue (no pro holds it) speaks through the Track pool (uses 1 / 2 / 3 from
    rounds 1 / 3 / 4, the pros' p10; the last kept to round 8, their median); Red Hot Spikes has its own row (440
    uses); the purchase threshold is the pros' cash on hand at a rush-answering power use (p75 by round bucket); the
    Eco Boost rounds are the pros' p50 per use (4 / 7 / 10); 37% of pro rushes were answered with a power."""
    from bloonsim.decision import power_use as PU

    t = PU.table()
    assert t["meta"]["matches"] == 285 and "TrackPower_MonkeyGlue" not in t["defensive"]["powers"]
    assert [PU.schedule_round(GLUE, "Track", n) for n in (1, 2, 3)] == [1, 3, 4]
    assert PU.reserve_round(GLUE, "Track") == 8
    assert PU.reserve_round("TrackPower_RedHotSpikes", "Track") == 7
    assert PU.reserve_round("TowerPower_Boost", "Tower") == 16
    assert [PU.purchase_threshold(r) for r in (2, 8, 12, 18, 25)] == [688.75, 901.175, 1596.95, 2188.7, 14218.8]
    assert PU.purchase_threshold(2, "p50") == 467.25
    assert [PU.eco_boost_round(n) for n in (1, 2, 3)] == [4, 7, 10]
    r = t["rushes"]
    assert r["answered_with_power"] == pytest.approx(0.3707)
    assert r["by_family"]["Rainbow"]["answered"] == pytest.approx(0.6726)
    assert r["by_family"]["Lead"]["answered"] == pytest.approx(0.5233)


# ------------------------------------------------------------------------------------------------------------------
# rounds 1-3: a cheap tower instead of Glue, the later uses kept
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("tick", [T_R2, T_R3])
def test_match4_rounds_2_3_a_cheap_tower_instead_of_glue(tick):
    """t2163 (round 2) / t2949 (round 3): the field forecast loses 42 / 23 lives; Glue holds (cost 0) and so does a
    $500 Ninja Monkey. The rule before (no threshold) uses the Glue; with the reserve the Ninja ($500 <= $688.75,
    the round 1-5 threshold) is bought and the Glue kept."""
    _need_trace()
    d, m, gd = _driver(tick)
    try:
        d.p._power_used_tick = None
        obs = d.obs()
        assert int(obs.round) in (2, 3)
        base, before = _scan(d, m, gd, obs, power_over=None)
        assert base.failing and before.choice.label == "power:MonkeyGlue", before.table
        _base, after = _scan(d, m, gd, obs)
        assert after.choice is not None and after.choice.kind != "power", after.table
        assert after.choice.label == "new:NinjaMon" and after.choice.cost == 500.0 and after.choice_lost <= 10
    finally:
        d.close()


def test_match4_reserve_keeps_the_second_and_last_glue_in_rounds_1_3():
    """The schedule and the last use: Glue's 2nd use not before round 3 and its 3rd not before round 4 (the Track
    pool's p10), its last use kept until round 8 (the median); in round 1 the first use is offered (t1401: cash $360,
    no purchase holds, Glue does); every use is offered below 60 lives."""
    _need_trace()
    d, m, gd = _driver(T_R1)
    try:
        p = d.p
        obs = d.obs()
        assert int(obs.round) == 1 and int(gd.powers[GLUE].count) == 3

        def offered(o):
            return "power:MonkeyGlue" in {c.label for c in p._power_candidates(o, m.state)}

        assert offered(obs)
        base, res = _scan(d, m, gd, obs)
        assert base.failing and res.choice.label == "power:MonkeyGlue", res.table  # no purchase holds at $360
        assert not offered(_with_uses(obs, GLUE, 2))  # the 2nd use in round 1 (the pros: round 3 at the earliest)
        assert not offered(_with_uses(replace(obs, round=3), GLUE, 1))  # the 3rd in round 3 (the pros: round 4)
        assert not offered(_with_uses(replace(obs, round=6), GLUE, 1))  # the last before round 8
        assert offered(_with_uses(replace(obs, round=8), GLUE, 1))
        low = replace(obs, me=replace(obs.me, lives=59))
        assert offered(_with_uses(low, GLUE, 2)) and p._power_over(low) is None
        assert any("power reserve: MonkeyGlue kept (use 2 of 3 before round 3" in o for o in p.orders), p.orders
    finally:
        d.close()


# ------------------------------------------------------------------------------------------------------------------
# round 18: the rush that needs the Glue
# ------------------------------------------------------------------------------------------------------------------
def test_match4_round18_rush_uses_glue():
    """t18686 (round 18, 116 lives, Glue 2 uses left) with 10 x ZebraSpaced1 queued onto our side: the forecast
    loses 78 lives, no purchase within the $2,188.70 threshold (round 16-20) holds (the cheapest upgrades still lose
    30-80), Glue holds without a loss: the scan uses the Glue; its last use is offered too (round 18 >= 8)."""
    _need_trace()
    d, m, gd = _driver(T_R18, rush=("ZebraSpaced1", 10))
    try:
        obs = d.obs()
        assert int(obs.round) == 18 and d.p._power_over(obs) == 2188.7
        base, res = _scan(d, m, gd, obs)
        assert base.failing and base.lost > 10
        assert res.choice is not None and res.choice.label == "power:MonkeyGlue" and res.choice_lost == 0, res.table
        assert "power:MonkeyGlue" in {c.label for c in d.p._power_candidates(_with_uses(obs, GLUE, 1), m.state)}
    finally:
        d.close()


def test_a_free_scan_need_holds_no_send(gd):
    """[the loop_reactions fix] A scan need that costs no cash (a power use) holds neither the line nor eco: the
    hold keeps cash for a purchase (``_scan_hold_reason``); a purchase need still holds."""
    from bloonsim.decision.actions import FixNeed
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import ActivatePower, PlaceTower

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.step()
        p = d.p
        p._scan_on = lambda: True  # the driver's player has no bound match (the scan's own gate)

        class _Failing:
            failing = True

        p._scan = _Failing()
        now = int(m.state.tick)
        free = DefenceCandidate(actions=(ActivatePower("TowerPower_Boost"),), cost=0.0, label="power:Boost",
                                kind="power")
        p._need = FixNeed(cand=free, created=now, expires=now + 600, needed_by=now, source="scan", plans=("field",))
        assert p._scan_hold_reason() == ""
        buy = DefenceCandidate(actions=(PlaceTower("DartMonkey", 100.0, 100.0),), cost=200.0, label="new:Dart")
        p._need = FixNeed(cand=buy, created=now, expires=now + 600, needed_by=now, source="scan", plans=("field",))
        assert p._scan_hold_reason() == "buy"
    finally:
        d.close()


# ------------------------------------------------------------------------------------------------------------------
# Eco Boost
# ------------------------------------------------------------------------------------------------------------------
def _eco_obs(obs, rnd, uses_left=3, ready_in=0.0):
    from bloonsim.match.observation import PowerView

    views = tuple(v for v in obs.me.powers if not v.power.startswith("EconomyPower")) + (
        PowerView("EconomyPower_EcoBoost", uses_left, ready_in),)
    return replace(obs, round=rnd, me=replace(obs.me, powers=views))


def test_eco_boost_fires_at_the_pro_rounds_when_not_in_danger(gd):
    """``SearchPlayer._eco_boost``: the 1st use from round 4, the 2nd from 7, the 3rd from 10 (the pros' p50);
    never cooling down, with no use left, under the global lock, with a failing scan, a fix need or a reaction;
    the key off: never."""
    from bloonsim.decision.actions import FixNeed
    from bloonsim.decision.search import DefenceCandidate

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.p.behaviour = d.p.behaviour.with_params({"scan.on": False})
        d.step()
        p = d.p
        p._power_used_tick = None
        p._pending = [x for x in p._pending if x.kind != "power"]
        p._need = None
        p._scan = None
        obs = d.obs()
        assert p._eco_boost(_eco_obs(obs, 4)) is None  # the key off
        p.behaviour = p.behaviour.with_params({"eco.boost": True})
        assert p._eco_boost(_eco_obs(obs, 3)) is None
        assert p._eco_boost(_eco_obs(obs, 4)) == "EconomyPower_EcoBoost"
        assert any("eco boost: EcoBoost use 1 of 3 (the pros' p50 round 4): income +$16" in o for o in p.orders)
        assert p._eco_boost(_eco_obs(obs, 6, uses_left=2)) is None
        assert p._eco_boost(_eco_obs(obs, 7, uses_left=2)) == "EconomyPower_EcoBoost"
        assert p._eco_boost(_eco_obs(obs, 9, uses_left=1)) is None
        assert p._eco_boost(_eco_obs(obs, 10, uses_left=1)) == "EconomyPower_EcoBoost"
        assert p._eco_boost(_eco_obs(obs, 12, uses_left=0)) is None
        assert p._eco_boost(_eco_obs(obs, 12, ready_in=5.0)) is None
        assert p._eco_boost(_eco_obs(obs, 12), react=["x"]) is None

        class _Failing:
            failing = True

        p._scan = _Failing()
        assert p._eco_boost(_eco_obs(obs, 12)) is None
        p._scan = None
        now = int(m.state.tick)
        cand = DefenceCandidate(actions=(), cost=100.0, label="x")
        p._need = FixNeed(cand=cand, created=now, expires=now + 600, needed_by=now, source="threat", plans=("p",))
        assert p._eco_boost(_eco_obs(obs, 12)) is None
        p._need = None
        p._power_used_tick = int(obs.tick)
        if float(gd.rules.power_global_cooldown) > 0.0:
            assert p._eco_boost(_eco_obs(obs, 12)) is None
    finally:
        d.close()


def test_eco_boost_is_issued_as_activate_power(gd):
    """End to end through the spend decision: with ``eco.boost`` on and the Observation showing a ready Eco Boost
    in round 19 (the planted match; scan off, no need), the decision's actions carry ActivatePower(EcoBoost)."""
    from bloonsim.match.actions import ActivatePower

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        d.p.behaviour = d.p.behaviour.with_params({"scan.on": False, "eco.boost": True, "kill.scan": False})
        real = d.obs
        d.obs = lambda since=None: _eco_obs(real(since), 19)
        acts = []
        for _ in range(4):
            acts += d.step()
            if ActivatePower("EconomyPower_EcoBoost") in acts:
                break
        assert ActivatePower("EconomyPower_EcoBoost") in acts, acts
    finally:
        d.close()
