"""Bloon powers (category Bloon): every power's concrete effect, from the data.  [pw-bloon]

Semantics: ``bloonsim/engine/tasks/powers_bloon.py`` (binary addresses there) and docs/simulator/powers/bloon.md.
The scenarios run on the plain ``FreePowerups`` ruleset (no forced powers) so any Bloon power can be equipped."""

from __future__ import annotations

import pytest

from bloonsim.constants import DT, STATUS_FLAGS
from bloonsim.f32 import f32

pytestmark = pytest.mark.needs_game_data

RULESET = "FreePowerups"
TOWERS = ("DartMonkey", "BananaFarm", "MonkeyVillage")
BOOST = STATUS_FLAGS["BloonSpeedBoost"]
BLOON_POWERS = ("BloonPower_Boost", "BloonPower_CrowdedBloons", "BloonPower_JamPacked", "BloonPower_UpgradeBloons",
                "BloonPower_CamoRegrowEfficiency", "BloonPower_ImprovedBoost", "BloonPower_QuickShot",
                "BloonPower_LongBoost", "BloonPower_SuperBoost", "BloonPower_MoabBoost", "BloonPower_BeefyMoabs",
                "BloonPower_TurboMoabs", "BloonPower_EmpoweredMoabs", "BloonPower_MegaBoost")
OPPONENT_POWERS = tuple(p for p in BLOON_POWERS if p not in ("BloonPower_CamoRegrowEfficiency",
                                                              "BloonPower_MegaBoost"))


@pytest.fixture(scope="module")
def gdf(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, ruleset=RULESET)


def _spec(gd, power):
    """The power's ApplyBloonSpawnModifier parameters (data)."""
    from bloonsim.match.powers import power_weapon

    w = power_weapon(gd, gd.powers[power])
    (t,) = [t for t in w.tasks if t.type == "ApplyBloonSpawnModifier"]
    return t.params


def _match(gd, power, core=None, latency=None):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.unknowns import UnknownsConfig

    lo = Loadout(TOWERS, (power,))
    unk = UnknownsConfig() if latency is None else UnknownsConfig(network_latency_s=latency)
    kw = {} if core is None else {"core": core}
    m = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), ruleset=RULESET, unknowns=unk, **kw), gd)
    for t in m.state.players[0].powers:
        t.elapsed = 1000.0
    return m


def _activate(m, power):
    from bloonsim.match.actions import ActivatePower

    m.submit(0, [ActivatePower(power)])
    m.step()
    assert m.state.action_results[-1].accepted, m.state.action_results[-1]


def _ctx(m, gd, slot=1):
    from bloonsim.engine.phases import StepContext

    return StepContext(ms=m.state, gd=gd, tick=m.state.tick, slot=slot)


def _spawn(m, gd, kind, *, sent=True, camo=False, regrow=False, slot=1):
    from bloonsim.engine.bloons import add_bloon

    side = m.state.sides[slot]
    bid = add_bloon(side, gd, _ctx(m, gd, slot), kind, sent=sent, camo=camo, regrow=regrow)
    return bid, side.bloons.row_of(bid)


def _type(m, gd, row, slot=1):
    from bloonsim.engine.bloons import tables

    return tables(gd).order[int(m.state.sides[slot].bloons.type_idx[row])]


def _armed(gd, power, latency=None):
    """A match whose player 0 cast ``power``; for opponent powers the modifier has arrived on field 1."""
    m = _match(gd, power, latency=latency)
    _activate(m, power)
    if gd.powers[power].targeting_side != "Self":
        for _ in range(600):
            if m.state.sides[1].spawn_modifiers:
                break
            m.step()
    return m


# ------------------------------------------------------------------------------------------------------------------
# data: uses, cooldowns, arrival
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("power", BLOON_POWERS)
def test_uses_and_cooldown_from_data(gdf, power):
    from bloonsim.match.powers import cooldown_of, init_trackers

    pd = gdf.powers[power]
    (t,) = init_trackers(gdf, (power,))
    assert t.max_uses == pd.count
    m = _match(gdf, "BloonPower_Boost")
    assert cooldown_of(m.state, gdf, 0, power) == f32(max(pd.max_cooldown, pd.min_cooldown))
    if power == "BloonPower_JamPacked":
        assert t.max_uses == 2


@pytest.mark.parametrize("power", OPPONENT_POWERS)
def test_arrives_on_opponent_field_one_latency_later(gdf, power):
    p = _spec(gdf, power)
    m = _match(gdf, power, latency=0.25)
    _activate(m, power)
    assert not m.state.sides[0].spawn_modifiers and not m.state.sides[1].spawn_modifiers
    (msg,) = [x for x in m.state.network if x.kind == "bloon_boost"]
    assert msg.payload["power"] == power and msg.payload["target"] == 1
    for _ in range(int(0.25 / DT) + 2):
        m.step()
        if m.state.sides[1].spawn_modifiers:
            break
    assert not m.state.sides[0].spawn_modifiers
    (sm,) = m.state.sides[1].spawn_modifiers
    assert sm.source == power and sm.owner_player == 0 and sm.affects == 4
    assert sm.speed_multiplier == float(p.get("SpeedMultiplier", 1.0))
    assert sm.interval_multiplier == float(p.get("IntervalMultiplier", 1.0))
    assert sm.health_multiplier == float(p.get("HealthMultiplier", 1.0))
    assert sm.persists == int(p.get("Persists", -1))
    assert sm.params.get("TargetingFilter") == p.get("TargetingFilter")
    assert f32(float(p["Duration"])) - sm.remaining <= 2 * DT + 1e-6  # the window starts on arrival


def test_spectator_applies_the_boost_in_the_cast_tick(gdf):
    """[spectator] one message carries the cast (HandleActivatedBloonBoost @0x1004db6aa -> ActivateBloonBoost fires the
    tasks on the target mirror at once): the window starts before the cast tick's BLOONS upkeep. A normal match still
    delivers the bloon_boost message one tick later (match.network)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    lo = Loadout(TOWERS, ("BloonPower_Boost",))
    m = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), ruleset=RULESET, spectator=True), gdf)
    for t in m.state.players[0].powers:
        t.elapsed = 1000.0
    _activate(m, "BloonPower_Boost")
    (sm,) = m.state.sides[1].spawn_modifiers
    assert sm.remaining == f32(f32(12.0) - DT)
    assert not [x for x in m.state.network if x.kind == "bloon_boost"]
    n = _match(gdf, "BloonPower_Boost")
    _activate(n, "BloonPower_Boost")
    assert not n.state.sides[1].spawn_modifiers
    n.step()
    assert n.state.sides[1].spawn_modifiers[0].remaining == f32(f32(12.0) - DT)


@pytest.mark.parametrize("power", OPPONENT_POWERS)
def test_no_unimplemented_events(gdf, power):
    from bloonsim.match.events import EventKind

    m = _armed(gdf, power)
    for kind in ("Red", "MOAB", "Rainbow"):
        _spawn(m, gdf, kind)
    m.step(30)
    assert not [e for e in m.state.events.events if e.kind is EventKind.UNIMPLEMENTED]


# ------------------------------------------------------------------------------------------------------------------
# speed
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("power", ("BloonPower_Boost", "BloonPower_ImprovedBoost", "BloonPower_LongBoost",
                                   "BloonPower_SuperBoost", "BloonPower_JamPacked"))
def test_speed_boost_on_sent_bloons_only(gdf, power):
    p = _spec(gdf, power)
    m = _armed(gdf, power)
    (sm,) = m.state.sides[1].spawn_modifiers
    sid, _ = _spawn(m, gdf, "Red")
    nid, _ = _spawn(m, gdf, "Red", sent=False)
    st = m.state.sides[1].bloons.statuses[sid][BOOST]
    assert st.speed_scale == f32(float(p["SpeedMultiplier"])) and st.remaining == sm.remaining
    assert st.layers_left == -1 and "TargetingFilter" not in st.params
    assert nid not in m.state.sides[1].bloons.statuses
    assert not m.state.sides[0].spawn_modifiers  # the caster's own sends are never boosted


def test_sent_bloon_after_window_unaffected(gdf):
    power = "BloonPower_SuperBoost"
    m = _armed(gdf, power)
    m.step(int(float(_spec(gdf, power)["Duration"]) / DT) + 2)
    assert not m.state.sides[1].spawn_modifiers
    sid, _ = _spawn(m, gdf, "Red")
    assert sid not in m.state.sides[1].bloons.statuses


def test_oldest_speed_modifier_wins(gdf):
    """AddStatusEffect(refresh=0) discards a second BloonSpeedBoost: the first modifier's status stays."""
    from bloonsim.engine.state import SpawnModifierInstance

    m = _armed(gdf, "BloonPower_Boost")
    side = m.state.sides[1]
    side.spawn_modifiers.append(SpawnModifierInstance(id=-5, source="BloonPower_SuperBoost", owner_player=0,
                                                      remaining=f32(10.0), affects=4, speed_multiplier=1.5))
    sid, _ = _spawn(m, gdf, "Red")
    st = side.bloons.statuses[sid][BOOST]
    assert st.speed_scale == f32(float(_spec(gdf, "BloonPower_Boost")["SpeedMultiplier"]))
    assert st.params["source"] == "BloonPower_Boost"


# ------------------------------------------------------------------------------------------------------------------
# spawn interval
# ------------------------------------------------------------------------------------------------------------------

def _spawn_ticks(gd, mult, interval, count):
    """Pure recurrence of CBloonWave::Process for a head wave with one live IntervalMult copy."""
    t = f32(-interval)
    out = []
    tick = 0
    while len(out) < count:
        tick += 1
        t = f32(t + DT)
        thr = f32(interval * f32(mult))
        if t >= thr:
            t = f32(t - thr)
            out.append(tick)
    return out


@pytest.mark.parametrize("power", ("BloonPower_CrowdedBloons", "BloonPower_JamPacked"))
def test_interval_multiplier_on_sent_waves(gdf, power):
    from bloonsim.engine import spawning

    mult = float(_spec(gdf, power)["IntervalMultiplier"])
    m = _armed(gdf, power)
    side = m.state.sides[1]
    ctx = _ctx(m, gdf)
    send = "RedGroup1"
    sd = gdf.send(send)
    assert spawning.enqueue_sent_wave(side, gdf, ctx, send, camo=False, regrow=False, sender=0)
    w = side.spawner.send_queue[0]
    (wm,) = w.modifiers
    assert wm.interval_multiplier == mult
    before = side.stats.get("spawned", 0)
    ticks = []
    for k in range(1, 400):
        m.step()
        n = side.stats.get("spawned", 0)
        if n > before:
            ticks.extend([k] * (n - before))
            before = n
        if not side.spawner.send_queue:
            break
    q = int(sd.quantity)  # round 0: no natural spawns, every spawn counted is the send's
    expected = _spawn_ticks(gdf, mult, f32(sd.interval), q)
    assert [x - ticks[0] for x in ticks[:q]] == [x - expected[0] for x in expected]
    plain = _spawn_ticks(gdf, 1.0, f32(sd.interval), q)
    assert expected[-1] - expected[0] < plain[-1] - plain[0]


def test_interval_copies_removed_with_the_modifier(gdf):
    """CRoundManager::RemoveModifier: a queued wave behind the head loses the copy when the modifier expires."""
    from bloonsim.engine import spawning

    power = "BloonPower_CrowdedBloons"
    m = _match(gdf, power)
    side = m.state.sides[1]
    ctx = _ctx(m, gdf)
    for _ in range(3):  # 3 x MOABSpaced1 (one MOAB, Interval 5.0) outlast the 15 s window even at x0.66667
        assert spawning.enqueue_sent_wave(side, gdf, ctx, "MOABSpaced1", camo=False, regrow=False, sender=0)
    _activate(m, power)
    while not side.spawn_modifiers:
        m.step()
    (sm,) = side.spawn_modifiers
    assert all(any(x.modifier_id == sm.id for x in w.modifiers) for w in side.spawner.send_queue)
    while side.spawn_modifiers:
        m.step()
    assert side.spawner.send_queue  # a wave is still waiting / spawning
    assert all(not any(x.modifier_id == sm.id for x in w.modifiers) for w in side.spawner.send_queue)


# ------------------------------------------------------------------------------------------------------------------
# Upgrade Bloons
# ------------------------------------------------------------------------------------------------------------------

def test_upgrade_bloons_next_n_eligible_spawns(gdf):
    power = "BloonPower_UpgradeBloons"
    p = _spec(gdf, power)
    n = int(p["Persists"])
    m = _armed(gdf, power)
    (sm,) = m.state.sides[1].spawn_modifiers
    # ineligible types (filter) never use up Persists and are not upgraded
    for kind in ("Rainbow", "Ceramic", "MOAB"):
        _, row = _spawn(m, gdf, kind)
        assert _type(m, gdf, row) == kind
    assert sm.persists == n
    _, row = _spawn(m, gdf, "Red", sent=False)  # natural: Affects PlayerSent only
    assert _type(m, gdf, row) == "Red"
    got = [_type(m, gdf, _spawn(m, gdf, "Red")[1]) for _ in range(n + 3)]
    assert got == ["Blue"] * n + ["Red"] * 3
    assert sm.persists == 0
    m.step()  # CBloonManager::Process drops a modifier whose Persists reached 0 at once
    assert sm not in m.state.sides[1].spawn_modifiers


@pytest.mark.parametrize("kind,expected", [("Red", "Blue"), ("Pink", "Black"), ("Black", "Zebra"),
                                           ("White", "Zebra"), ("Lead", "Rainbow"), ("Zebra", "Rainbow")])
def test_upgrade_bloons_rank_table(gdf, kind, expected):
    m = _armed(gdf, "BloonPower_UpgradeBloons")
    bid, row = _spawn(m, gdf, kind)
    b = m.state.sides[1].bloons
    assert _type(m, gdf, row) == expected
    assert float(b.health[row]) == float(b.max_health[row])  # health is never recomputed by a rank-up


def test_rank_increase_function():
    from bloonsim.engine.tasks.powers_bloon import rank_increase

    assert rank_increase("Red", 1, "Rainbow") == "Blue"
    assert rank_increase("Red", 3, "Rainbow") == "Yellow"
    assert rank_increase("Zebra", 2, "Rainbow") == "Rainbow"  # min(type, max)
    assert rank_increase("Rainbow", 1, "Rainbow") == "Rainbow"  # flag >= max: unchanged
    assert rank_increase("Rainbow", 1, None) == "Ceramic"  # default max ZOMG
    assert rank_increase("BFB", 1, None) == "ZOMG"
    assert rank_increase("ZOMG", 1, None) == "ZOMG"


def test_upgraded_regrow_bloon_loses_its_history(gdf):
    m = _armed(gdf, "BloonPower_UpgradeBloons")
    bid, row = _spawn(m, gdf, "Red", regrow=True)
    b = m.state.sides[1].bloons
    assert _type(m, gdf, row) == "Blue" and bool(b.regrow[row]) and b.regrow_history[bid] == ()


# ------------------------------------------------------------------------------------------------------------------
# Camo Regrow Efficiency
# ------------------------------------------------------------------------------------------------------------------

def test_camo_regrow_efficiency_fires_on_own_field_at_once(gdf):
    power = "BloonPower_CamoRegrowEfficiency"
    m = _match(gdf, power)
    _activate(m, power)
    assert not [x for x in m.state.network if x.kind == "bloon_boost"]
    (sm,) = m.state.sides[0].spawn_modifiers
    assert sm.source == power and not m.state.sides[1].spawn_modifiers


def test_camo_regrow_efficiency_send_prices(gdf):
    from bloonsim.match.sends import quote

    power = "BloonPower_CamoRegrowEfficiency"
    p = _spec(gdf, power)
    r = gdf.rules
    m = _match(gdf, power)
    base = {(c, g): quote(m.state, gdf, 0, "RedGroup1", c, g).cost for c in (False, True) for g in (False, True)}
    moab = quote(m.state, gdf, 0, "MOABGroup1", False, False).cost
    _activate(m, power)
    cost = f32(gdf.send("RedGroup1").cost)
    cm = f32(f32(r.camo_cost_mod) * f32(float(p["CamoCostMultiplier"])))
    rm = f32(f32(r.regen_cost_mod) * f32(float(p["RegrowCostMultiplier"])))
    assert quote(m.state, gdf, 0, "RedGroup1", False, False).cost == base[(False, False)] == cost
    assert quote(m.state, gdf, 0, "RedGroup1", True, False).cost == f32(cm * cost) < base[(True, False)]
    assert quote(m.state, gdf, 0, "RedGroup1", False, True).cost == f32(rm * cost) < base[(False, True)]
    assert quote(m.state, gdf, 0, "RedGroup1", True, True).cost == f32(f32(cm * rm) * cost)
    assert quote(m.state, gdf, 0, "MOABGroup1", False, False).cost == moab
    assert quote(m.state, gdf, 1, "RedGroup1", True, False).cost == base[(True, False)]  # opponent: unchanged
    while m.state.sides[0].spawn_modifiers:
        m.step()
    assert quote(m.state, gdf, 0, "RedGroup1", True, True).cost == base[(True, True)]


# ------------------------------------------------------------------------------------------------------------------
# Quick Shot
# ------------------------------------------------------------------------------------------------------------------

def test_quick_shot_next_n_non_moab_sends(gdf):
    power = "BloonPower_QuickShot"
    p = _spec(gdf, power)
    n = int(p["Persists"])
    m = _armed(gdf, power)
    side = m.state.sides[1]
    mid, _ = _spawn(m, gdf, "MOAB")
    assert mid not in side.bloons.statuses  # filter: MOAB-class excluded, Persists untouched
    ids = [_spawn(m, gdf, "Red")[0] for _ in range(n + 2)]
    boosted = [bid in side.bloons.statuses for bid in ids]
    assert boosted == [True] * n + [False] * 2
    assert side.bloons.statuses[ids[0]][BOOST].speed_scale == f32(float(p["SpeedMultiplier"]))


# ------------------------------------------------------------------------------------------------------------------
# MOAB powers
# ------------------------------------------------------------------------------------------------------------------

def _pop_children(m, gd, parent, kinds):
    from bloonsim.engine import status

    side = m.state.sides[1]
    kids = [_spawn(m, gd, k, sent=False)[0] for k in kinds]  # natural: no spawn modifiers apply
    status.on_pop(side, parent, kids, gd=gd, ctx=_ctx(m, gd))
    return [k in side.bloons.statuses and BOOST in side.bloons.statuses[k] for k in kids]


def test_moab_boost_filter_and_children(gdf):
    power = "BloonPower_MoabBoost"
    p = _spec(gdf, power)
    m = _armed(gdf, power)
    side = m.state.sides[1]
    rid, _ = _spawn(m, gdf, "Ceramic")
    assert rid not in side.bloons.statuses
    bfb, _ = _spawn(m, gdf, "BFB")
    st = side.bloons.statuses[bfb][BOOST]
    assert st.speed_scale == f32(float(p["SpeedMultiplier"])) and st.params["TargetingFilter"] == p["TargetingFilter"]
    assert _pop_children(m, gdf, bfb, ["MOAB", "MOAB"]) == [True, True]  # MOAB children pass the filter
    moab, _ = _spawn(m, gdf, "MOAB")
    assert _pop_children(m, gdf, moab, ["Ceramic", "Ceramic"]) == [False, False]  # Ceramics do not


def test_beefy_moabs_health(gdf):
    from bloonsim.engine.bloons import initial_health

    power = "BloonPower_BeefyMoabs"
    p = _spec(gdf, power)
    m = _armed(gdf, power)
    side = m.state.sides[1]
    rnd = side.round.round
    bid, row = _spawn(m, gdf, "MOAB")
    h = f32(initial_health(gdf, "MOAB", rnd, sent=True, freeplay=False) * f32(float(p["HealthMultiplier"])))
    assert float(side.bloons.health[row]) == h == float(side.bloons.max_health[row])
    assert bid not in side.bloons.statuses  # SpeedMultiplier 1.0: no speed status
    _, row = _spawn(m, gdf, "Ceramic")
    assert float(side.bloons.health[row]) == initial_health(gdf, "Ceramic", rnd, sent=True, freeplay=False)


def test_turbo_moabs_next_two(gdf):
    power = "BloonPower_TurboMoabs"
    p = _spec(gdf, power)
    m = _armed(gdf, power)
    side = m.state.sides[1]
    _spawn(m, gdf, "Red")  # filtered out: Persists untouched
    ids = [_spawn(m, gdf, "MOAB")[0] for _ in range(int(p["Persists"]) + 1)]
    assert [i in side.bloons.statuses for i in ids] == [True] * int(p["Persists"]) + [False]
    st = side.bloons.statuses[ids[0]][BOOST]
    assert st.speed_scale == f32(float(p["SpeedMultiplier"])) and st.layers_left == -1


def test_empowered_moabs_health_and_speed(gdf):
    from bloonsim.engine.bloons import initial_health

    power = "BloonPower_EmpoweredMoabs"
    p = _spec(gdf, power)
    m = _armed(gdf, power)
    side = m.state.sides[1]
    bid, row = _spawn(m, gdf, "ZOMG")
    h = f32(initial_health(gdf, "ZOMG", side.round.round, sent=True, freeplay=False)
            * f32(float(p["HealthMultiplier"])))
    assert float(side.bloons.health[row]) == h
    assert side.bloons.statuses[bid][BOOST].speed_scale == f32(float(p["SpeedMultiplier"]))


def test_moab_speed_status_slows_down_track_time(gdf):
    """End to end: a boosted sent MOAB covers more distance in the same ticks than an unboosted one."""
    dist = []
    for m in (_match(gdf, "BloonPower_MoabBoost"), _armed(gdf, "BloonPower_MoabBoost")):
        bid, _ = _spawn(m, gdf, "MOAB")
        m.step(60)
        b = m.state.sides[1].bloons
        dist.append(float(b.distance[b.row_of(bid)]))
    assert dist[1] > dist[0] * 1.3


# ------------------------------------------------------------------------------------------------------------------
# visual statuses (CBloonManager::Add step 7) [fix-sends]
# ------------------------------------------------------------------------------------------------------------------

FX = STATUS_FLAGS["BloonSpeedBoostEffect"]
MOAB_FX = STATUS_FLAGS["MOABSpeedBoostEffect"]
HEALTH_FX = STATUS_FLAGS["MOABHealthBoostEffect"]


def test_particle_effect_status_rides_with_the_boost(gdf):
    m = _armed(gdf, "BloonPower_Boost")
    side = m.state.sides[1]
    bid, _ = _spawn(m, gdf, "Blue")
    sts = side.bloons.statuses[bid]
    assert list(sts) == [BOOST, FX]  # step 6 then step 7a
    fx, sp = sts[FX], sts[BOOST]
    assert (fx.remaining, fx.duration, fx.layers_left, fx.speed_scale) == (sp.remaining, sp.duration, -1, 1.0)


def test_particle_effect_expires_strictly_below_zero(gdf):
    """CParticleEffectStatusEffect::Process: expired at 0 > remaining; CModifySpeedStatusEffect at 0 >= remaining."""
    from bloonsim.engine import status

    m = _armed(gdf, "BloonPower_Boost")
    side = m.state.sides[1]
    bid, row = _spawn(m, gdf, "Red")
    for st in side.bloons.statuses[bid].values():
        st.remaining = DT  # exactly one tick left
    status.tick_statuses(side, gdf, _ctx(m, gdf), row)
    assert list(side.bloons.statuses[bid]) == [FX]  # remaining 0: the speed status is gone, the visual one stays
    status.tick_statuses(side, gdf, _ctx(m, gdf), row)
    assert bid not in side.bloons.statuses


def test_particle_effect_child_copy_keeps_the_remaining_time(gdf):
    from bloonsim.engine import status

    m = _armed(gdf, "BloonPower_Boost")
    side = m.state.sides[1]
    parent, _ = _spawn(m, gdf, "Blue")
    for st in side.bloons.statuses[parent].values():
        st.remaining = f32(3.25)
    kid = _spawn(m, gdf, "Red", sent=False)[0]
    status.on_pop(side, parent, [kid], gd=gdf, ctx=_ctx(m, gdf))
    sts = side.bloons.statuses[kid]
    assert sts[BOOST].remaining == sts[BOOST].duration != f32(3.25)  # GetCopy: the full duration back
    assert sts[FX].remaining == sts[FX].duration == f32(3.25)  # GetCopy: duration = the parent's remaining


def test_compound_effect_on_moab_class_only(gdf):
    """MOAB Boost's CompoundEffect "{type}_trail.json" exists for moab/bfb/zomg only: MOABSpeedBoostEffect, one layer
    (dropped on pop), expired at remaining <= 0."""
    from bloonsim.engine import status

    m = _armed(gdf, "BloonPower_MoabBoost")
    side = m.state.sides[1]
    bfb, row = _spawn(m, gdf, "BFB")
    sts = side.bloons.statuses[bfb]
    assert set(sts) == {BOOST, FX, MOAB_FX} and sts[MOAB_FX].layers_left == 1
    kids = [_spawn(m, gdf, "MOAB", sent=False)[0] for _ in range(2)]
    status.on_pop(side, bfb, kids, gd=gdf, ctx=_ctx(m, gdf))
    assert all(MOAB_FX not in side.bloons.statuses[k] and BOOST in side.bloons.statuses[k] for k in kids)
    zomg, zrow = _spawn(m, gdf, "ZOMG")
    side.bloons.statuses[zomg][MOAB_FX].remaining = DT
    status.tick_statuses(side, gdf, _ctx(m, gdf), zrow)
    assert MOAB_FX not in side.bloons.statuses[zomg]


def test_bonus_health_effect_not_emitted(gdf):
    """BonusHealthEffect's lifetime follows the armour animation: not emitted (docs/simulator/powers/bloon.md)."""
    m = _armed(gdf, "BloonPower_EmpoweredMoabs")
    bid, _ = _spawn(m, gdf, "ZOMG")
    assert HEALTH_FX not in m.state.sides[1].bloons.statuses[bid]


# ------------------------------------------------------------------------------------------------------------------
# Mega Boost (banned in normal lobbies)
# ------------------------------------------------------------------------------------------------------------------

def test_mega_boost_upgrades_natural_and_sent_for_ten_seconds(gdf):
    from bloonsim.engine.tasks import powers_bloon as pb
    from bloonsim.match import powers as mp
    from bloonsim.match.state import NetMessage

    assert "BloonPower_MegaBoost" in gdf.rules.banned_powers
    m = _match(gdf, "BloonPower_Boost")
    msg = NetMessage(deliver_at=0.0, seq=0, sender=0, kind="bloon_boost",
                     payload={"power": pb.MEGA_BOOST_POWER, "source": pb.MEGA_BOOST_POWER, "caster": 0, "target": 1})
    mp.on_message(m.state, gdf, _ctx(m, gdf, None), msg)
    (sm,) = m.state.sides[1].spawn_modifiers
    assert sm.remaining == f32(pb.MEGA_BOOST_DURATION) and sm.affects == 6 and sm.params == {"UpgradeBloon": 1}
    for sent in (True, False):
        _, row = _spawn(m, gdf, "Red", sent=sent)
        assert _type(m, gdf, row) == "Blue"
    _, row = _spawn(m, gdf, "Rainbow")
    b = m.state.sides[1].bloons
    assert _type(m, gdf, row) == "Ceramic" and float(b.health[row]) == 1.0  # max ZOMG; health kept
    m.step(int(pb.MEGA_BOOST_DURATION / DT) + 2)
    assert not m.state.sides[1].spawn_modifiers


# ------------------------------------------------------------------------------------------------------------------
# C++ full engine routing
# ------------------------------------------------------------------------------------------------------------------

def test_every_bloon_power_is_native(gdf):
    """[package 8] fs_powers.cpp pw_apply_at_spawn (and Mega Boost's hard-coded modifier in fs_match.cpp) apply every
    Bloon power exactly."""
    from bloonsim.fast.powers import bloon_power_reason

    assert {p: bloon_power_reason(gdf, p) for p in BLOON_POWERS} == {p: None for p in BLOON_POWERS}


@pytest.mark.parametrize("power", BLOON_POWERS[1:])
def test_bridge_routes_bloon_powers_natively(gdf, power):
    from bloonsim.fast import bridge
    from bloonsim.match.actions import ActivatePower, StampedAction

    sa = StampedAction(tick=0, player=0, seq=0, action=ActivatePower(power))
    assert bridge.pending_pack(sa, gdf)[4] == 2
    if power == "BloonPower_MegaBoost":
        return  # banned in FreePowerups (the zoos power_bloon / power_bloon2 run it natively)
    m = _armed(gdf, power)
    assert bridge.check_supported(m.state, gdf) is None
    if power == "BloonPower_CamoRegrowEfficiency":
        # its live spawn modifier scales the caster's camo / regrow send price (fs_powers.cpp pw_send_cost_mult)
        _assert_sends_native(m, gdf)


def _assert_sends_native(m, gdf):
    """Camo / regrow sends by both players from ``m``'s state: a strict C++ Rollout stays digest-equal."""
    from bloonsim import fast
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, state_digest

    if not fast.available():
        return
    st = clone_state(m.state)
    for p in st.players:
        p.cash = 1e6
    for s in st.sides:
        s.spawner.send_queue = []
        s.round.round = 30  # the sends and their camo / regrow toggles are unlocked
    py = Match.from_state(clone_state(st), gdf)
    r = fast.Rollout(st, gdf, require_native=True)
    for i, (camo, regrow) in enumerate(((True, False), (False, True), (True, True))):
        for p in (0, 1):
            a = SendBloons("RedGroup1", camo=camo, regrow=regrow)
            py.submit(p, [a], at_tick=py.tick + 1 + i)
            r.submit(p, a, at_tick=py.tick + 1 + i)
    for _ in range(60):
        py.step(1)
        r.step(1)
        assert r.digest() == state_digest(py.state), py.tick
    assert r.python_ticks == 0
    spent = [p.stats.get("spent", 0) for p in py.state.players]
    got = [(x.player, x.accepted, x.reason.value if x.reason else None) for x in py.state.action_results]
    assert spent[0] != spent[1], (spent, got, st.sides[0].round.round)  # the caster's sends: the modifier's price


def test_bridge_empty_regrow_history_and_overlap_native(gdf):
    """[package 8] An upgraded bloon's empty Regen history (fs_bloons.cpp pop_one pushes the child type) and two
    overlapping speed modifiers (the first status wins) run natively, digest-equal; an unreadable TargetingFilter is
    refused."""
    from bloonsim import fast
    from bloonsim.engine.state import SpawnModifierInstance
    from bloonsim.fast import bridge
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, state_digest

    m = _armed(gdf, "BloonPower_UpgradeBloons")
    bid, _ = _spawn(m, gdf, "Red", regrow=True)
    assert m.state.sides[1].bloons.regrow_history[bid] == ()
    assert bridge.check_supported(m.state, gdf) is None
    m2 = _armed(gdf, "BloonPower_Boost")
    m2.state.sides[1].spawn_modifiers.append(SpawnModifierInstance(
        id=-7, source="BloonPower_SuperBoost", owner_player=0, remaining=f32(5.0), affects=4, speed_multiplier=1.5,
        params=dict(m2.state.sides[1].spawn_modifiers[0].params)))
    assert bridge.check_supported(m2.state, gdf) is None
    if fast.available():
        for st in (m.state, m2.state):
            py = Match.from_state(clone_state(st), gdf)
            r = fast.Rollout(clone_state(st), gdf, require_native=True)
            for _ in range(240):
                py.step(1)
                r.step(1)
                assert r.digest() == state_digest(py.state), py.tick
            assert r.python_ticks == 0
    m2.state.sides[1].spawn_modifiers[-1].params["TargetingFilter"] = {"Include": {"BloonType": "Red"}}
    assert bridge.check_supported(m2.state, gdf) == "spawn modifier BloonPower_SuperBoost: TargetingFilter shape"


@pytest.mark.parametrize("power", ("BloonPower_CrowdedBloons", "BloonPower_UpgradeBloons", "BloonPower_SuperBoost"))
def test_cpp_full_core_matches_python(gdf, power):
    """core="cpp_full" (C++ whole ticks where supported, Python otherwise) ends in the same state as core="py"."""
    from bloonsim import fast
    from bloonsim.match.actions import ActivatePower, SendBloons
    from bloonsim.match.snapshot import state_digest

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built")
    digests = []
    for core in ("py", "cpp_full"):
        m = _match(gdf, power, core=core)
        m.run_until(round_start=2, max_ticks=40000)  # RedGroup1 unlocks at round 2
        m.state.players[0].cash = m.state.players[1].cash = 5000.0
        for t in m.state.players[0].powers:
            t.elapsed = 1000.0
        m.submit(0, [ActivatePower(power), SendBloons("RedGroup1")])
        m.step(5)
        m.submit(0, [SendBloons("RedGroup1")])
        m.step(900)
        digests.append(state_digest(m.state))
    assert digests[0] == digests[1]
