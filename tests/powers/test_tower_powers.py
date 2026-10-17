"""Tower powers (category Tower): activation, TowerModifier boosts, broadcast statuses, Bloon Snipe, Mega Boost.
[pw-tower] Semantics and evidence: docs/simulator/powers/tower.md, engine.tasks.powers_tower.

Every expected value is read from GameData (the .power / .weapon files), never typed in."""

from __future__ import annotations

import math

import pytest

from bloonsim.constants import DT, MODIFIER_INT_STATS, STATUS_FLAGS
from bloonsim.engine import modifiers
from bloonsim.engine.phases import StepContext
from bloonsim.f32 import f32
from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.events import EventKind
from bloonsim.match.match import Match
from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
from bloonsim.unknowns import UnknownsConfig

pytestmark = pytest.mark.needs_game_data

LOADOUT_TOWERS = ("DartMonkey", "BombTower", "SuperMonkey")
DMG_MULT = STATUS_FLAGS["DamageMultiplier"]
MLD = STATUS_FLAGS["MultiLayerDamage"]
MOAB_SLOW = STATUS_FLAGS["MOABSlow"]
HOLD = STATUS_FLAGS["HoldBloon"]


@pytest.fixture(scope="module")
def gdd(game_data_root):
    """GameData for the ``Default`` ruleset: free power choice (Mega Boost banned)."""
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, ruleset="Default")


@pytest.fixture(scope="module")
def gdm(game_data_root):
    """GameData for the ``MegaBoosts`` ruleset (TowerPower_MegaBoost forced)."""
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, ruleset="MegaBoosts")


def tower_powers(gd) -> list[str]:  # noqa: ANN001
    return sorted(n for n, p in gd.powers.items() if p.category == "Tower")


def weapon(gd, power):  # noqa: ANN001
    return mp.power_weapon(gd, gd.powers[power])


def root(gd, power, type_name):  # noqa: ANN001
    return [t for t in weapon(gd, power).tasks if t.type == type_name]


def make(gd, power, *, towers=(), bloons=(), ruleset="Default", unknowns=None):  # noqa: ANN001
    """A round-10 match without natural waves; ``power`` charged for player 0."""
    rs_mega = power == "TowerPower_MegaBoost"
    lo = Loadout(LOADOUT_TOWERS, () if rs_mega else (power,))
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=1, ruleset=ruleset,
                      unknowns=unknowns or UnknownsConfig())
    sc = Scenario(config=cfg, round=10, time_into_round=0.0,
                  players=(PlayerSpec(cash=50000, income=250, lives=150, towers=tuple(towers),
                                      power_elapsed={power: 1000.0}),
                           PlayerSpec(cash=50000, income=250, lives=150)),
                  bloons=(tuple(bloons), ()), natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    return Match.from_state(ms, gd)


def cast(m, power, player=0):  # noqa: ANN001
    m.submit(player, [ActivatePower(power)])
    m.step(1)
    res = [r for r in m.state.action_results if r.action.power == power][-1]
    assert res.accepted, res
    return res


def ticks_until(threshold: float) -> int:
    """float32 count-up ticks until ``t >= threshold`` (CApplyTowerModifierTask::Process)."""
    t, n = f32(0.0), 0
    while not t >= f32(threshold):
        t, n = f32(t + DT), n + 1
    return n


def countdown_steps(start: float) -> int:
    """float32 count-down steps until ``0 >= t``."""
    t, n = f32(start), 0
    while not 0.0 >= t:
        t, n = f32(t - f32(DT)), n + 1
    return n


def expected_stat(stat: str, base: float, pair) -> float:  # noqa: ANN001
    a, b = pair
    v = f32(f32(base * float(a)) + float(b))
    return float(int(math.trunc(v))) if stat in MODIFIER_INT_STATS else float(v)


def ctx_of(m) -> StepContext:  # noqa: ANN001
    return StepContext(ms=m.state, gd=m.gd, tick=m.state.tick)


def row(side, bid):  # noqa: ANN001
    return side.bloons.row_of(bid)


def bloon_ids(side, gd, type_name=None):  # noqa: ANN001
    b = side.bloons
    return [int(b.id[r]) for r in range(b.n) if b.alive[r]
            and (type_name is None or gd.bloon_order[int(b.type_idx[r])] == type_name)]


def status_tasks(side):  # noqa: ANN001
    return [t for t in side.tasks.values() if t.kind == "status_on_spawn"]


# ------------------------------------------------------------------------------------------------------------------
# All tower powers: uses, cooldown, activation bookkeeping
# ------------------------------------------------------------------------------------------------------------------


def test_every_tower_power_has_a_weapon(gdd):
    names = tower_powers(gdd)
    assert len(names) == 14 and "TowerPower_MegaBoost" in names and "TowerPower_Snipe" in names
    for n in names:
        assert weapon(gdd, n) is not None, n


@pytest.mark.parametrize("power", ["TowerPower_Boost", "TowerPower_RangeBoost", "TowerPower_CamoShred",
                                   "TowerPower_PopBoost", "TowerPower_DamageBoost", "TowerPower_ImprovedBoost",
                                   "TowerPower_LongBoost", "TowerPower_IntenseBoost", "TowerPower_Empowered",
                                   "TowerPower_BigBloonBeatdown", "TowerPower_BigBloonBuster",
                                   "TowerPower_BigBloonSlow", "TowerPower_Snipe"])
def test_uses_and_cooldown_from_power_file(gdd, power):
    pd = gdd.powers[power]
    m = make(gdd, power, bloons=(BloonSpec("Red", 0, 40.0),))
    t = mp.tracker(m.state, 0, power)
    assert t.max_uses == int(pd.count)
    assert mp.cooldown_of(m.state, gdd, 0, power) == f32(max(float(pd.max_cooldown), float(pd.min_cooldown)))
    cast(m, power)
    assert t.uses == 1 and t.elapsed < mp.cooldown_of(m.state, gdd, 0, power)
    m.submit(0, [ActivatePower(power)])
    m.step(1)
    assert not m.state.action_results[-1].accepted  # global lock / cooldown


# ------------------------------------------------------------------------------------------------------------------
# TowerModifier boosts (every power with a TowerModifier)
# ------------------------------------------------------------------------------------------------------------------

MODIFIER_POWERS = ["TowerPower_Boost", "TowerPower_RangeBoost", "TowerPower_CamoShred", "TowerPower_PopBoost",
                   "TowerPower_DamageBoost", "TowerPower_ImprovedBoost", "TowerPower_LongBoost",
                   "TowerPower_IntenseBoost", "TowerPower_Empowered", "TowerPower_BigBloonBeatdown",
                   "TowerPower_BigBloonBuster", "TowerPower_BigBloonSlow"]

#: base values used to evaluate each modified stat
BASES = {"Cooldown": 0.75, "FireDelay": 0.2, "TargetRange": 80.0, "ProjectileLifetime": 0.5,
         "ProjectileCutOff": 120.0, "PoppingPower": 3, "Damage": 1}


@pytest.mark.parametrize("power", MODIFIER_POWERS)
def test_tower_modifier_values_duration_and_late_towers(gdd, power):
    (tm,) = root(gdd, power, "TowerModifier")
    pairs = modifiers.parse_modifier_values(tm.params.get("Modifier"))
    m = make(gdd, power, towers=(TowerSpec("DartMonkey", 60, 200),))
    side = m.state.sides[0]
    dart = next(iter(side.towers.values()))
    cast(m, power)
    task = [t for t in side.tasks.values() if t.kind == "tower_modifier"][-1]
    assert task.level == int(tm.params["PriorityLevel"]) and task.power == power
    assert task.duration == f32(float(tm.params["Duration"]))
    assert len(dart.modifiers) == 1 and dart.modifiers[0].level == int(tm.params["PriorityLevel"])
    for stat, pair in pairs.items():
        if modifiers.is_flag_pair(pair):
            assert modifiers.has_flag(dart, stat, False) is True
        else:
            assert modifiers.effective_value(dart, stat, BASES[stat]) == expected_stat(stat, BASES[stat], pair), stat
    # towers placed after the cast get nothing (ModifyNewlySpawnedTowers false)
    from bloonsim.engine import towers as towers_mod

    late = towers_mod.create_tower(side, gdd, ctx_of(m), "DartMonkey", 90.0, 200.0, owner=0, price_paid=0.0)
    m.step(1)
    assert late.modifiers == []
    # the window: the task dies on the tick its float32 elapsed reaches Duration (cast tick included)
    n = ticks_until(float(tm.params["Duration"]))
    m.step(n - 3)
    assert task.alive and dart.modifiers
    m.step(1)
    assert not task.alive and dart.modifiers == []
    exp = [e for e in m.state.events.events if e.kind is EventKind.POWER_EXPIRED and e.data["power"] == power]
    assert len(exp) == 1


def test_range_boost_scales_weapon_range(gdd):
    from bloonsim.engine import towers as towers_mod
    from bloonsim.engine.weapons import weapon_range

    power = "TowerPower_RangeBoost"
    (tm,) = root(gdd, power, "TowerModifier")
    a, b = tm.params["Modifier"]["TargetRange"]
    m = make(gdd, power, towers=(TowerSpec("DartMonkey", 60, 200),))
    dart = next(iter(m.state.sides[0].towers.values()))
    w = towers_mod.spec(gdd, dart).weapons[0]
    before = weapon_range(dart, w)
    cast(m, power)
    assert weapon_range(dart, w) == f32(f32(before * float(a)) + float(b))


def test_pop_and_damage_boost_on_snapshot(gdd):
    """PoppingPower x2 (Pop Boost) and Damage [1, 1] (Damage Boost) are read through the fire-time snapshot."""
    for power, stat, base in (("TowerPower_PopBoost", "PoppingPower", 1), ("TowerPower_DamageBoost", "Damage", 1)):
        (tm,) = root(gdd, power, "TowerModifier")
        pair = tuple(tm.params["Modifier"][stat])
        m = make(gdd, power, towers=(TowerSpec("DartMonkey", 60, 200),))
        dart = next(iter(m.state.sides[0].towers.values()))
        cast(m, power)
        snap = modifiers.snapshot(dart)
        assert modifiers.value_from_snapshot(snap, stat, base) == expected_stat(stat, base, pair)


# ------------------------------------------------------------------------------------------------------------------
# Broadcast statuses (TargetAll + ApplyOnSpawn + ApplyForDuration)
# ------------------------------------------------------------------------------------------------------------------


def _status_task(gd, power, status):  # noqa: ANN001
    return next(t for t in root(gd, power, "StatusEffect") if t.params["Status"] == status)


def test_camo_shred(gdd):
    power = "TowerPower_CamoShred"
    dm = _status_task(gdd, power, "DamageMultiplier")
    m = make(gdd, power, towers=(TowerSpec("DartMonkey", 60, 200),),
             bloons=(BloonSpec("Ceramic", 0, 40.0, camo=True), BloonSpec("Ceramic", 0, 60.0)))
    side = m.state.sides[0]
    camo_c, plain_c = bloon_ids(side, gdd, "Ceramic")
    dart = next(iter(side.towers.values()))
    assert not modifiers.has_flag(dart, "CanTargetCamo", False)
    cast(m, power)
    assert modifiers.has_flag(dart, "CanTargetCamo", False)
    sts = side.bloons.statuses[camo_c]
    assert set(sts) == {DMG_MULT, MLD}
    assert plain_c not in side.bloons.statuses or not side.bloons.statuses[plain_c]
    # DamageMultiplier: d * DamageRate + Amount (CBloon::ApplyDamage)
    from bloonsim.engine.damage import apply_damage

    r = row(side, camo_c)
    h0 = float(side.bloons.health[r])
    apply_damage(side, gdd, ctx_of(m), r, 1, "Sharp")
    assert float(side.bloons.health[r]) == f32(h0 - f32(f32(1.0 * float(dm.params["DamageRate"]))
                                                       + float(dm.params["Amount"])))
    # the MultiLayerDamage is a timed (live) effect with the Kill flag
    mld = sts[MLD]
    assert mld.remaining > 0.0 and not mld.permanent and mld.params["flag_0x74"] is True
    assert mld.params["RemoveOnPop"] is False


def test_spawned_bloons_get_the_remaining_window(gdd):
    from bloonsim.engine.bloons import add_bloon

    power = "TowerPower_CamoShred"
    dm = _status_task(gdd, power, "DamageMultiplier")
    m = make(gdd, power)
    side = m.state.sides[0]
    cast(m, power)
    (task_dm, task_mld) = status_tasks(side)
    m.step(59)
    ctx = ctx_of(m)
    natural = add_bloon(side, gdd, ctx, "Red", sent=False, camo=True, regrow=False)
    sent = add_bloon(side, gdd, ctx, "Red", sent=True, camo=True, regrow=False)
    plain = add_bloon(side, gdd, ctx, "Red", sent=True, camo=False, regrow=False)
    for bid in (natural, sent):
        st = side.bloons.statuses[bid]
        assert st[DMG_MULT].remaining == task_dm.remaining and st[DMG_MULT].remaining < f32(dm.params["Duration"])
        assert st[MLD].remaining == task_mld.remaining
    assert not side.bloons.statuses.get(plain)
    # the task ends one Process after its countdown reaches 0; later spawns get nothing
    n = countdown_steps(float(dm.params["Duration"]))
    m.step(n - 60)
    assert task_dm.alive
    m.step(1)
    assert not task_dm.alive and not task_mld.alive
    late = add_bloon(side, gdd, ctx_of(m), "Red", sent=True, camo=True, regrow=False)
    assert not side.bloons.statuses.get(late)


def test_camo_shred_children_inherit_both_statuses(gdd):
    """Pop copies: DamageMultiplier (empty filter, remaining kept) and the live timed MultiLayerDamage
    (GetCopy keeps the remaining time, RemoveOnPop false)."""
    from bloonsim.engine.damage import apply_damage

    power = "TowerPower_CamoShred"
    m = make(gdd, power, bloons=(BloonSpec("Ceramic", 0, 40.0, camo=True),))
    side = m.state.sides[0]
    (cer,) = bloon_ids(side, gdd, "Ceramic")
    cast(m, power)
    r = row(side, cer)
    apply_damage(side, gdd, ctx_of(m), r, int(side.bloons.health[r]), "Sharp")
    m.step(1)
    kids = [bid for bid in bloon_ids(side, gdd) if bid != cer]
    assert kids
    for k in kids:
        st = side.bloons.statuses[k]
        assert st[DMG_MULT].remaining > 0.0
        assert MLD in st and st[MLD].remaining > 0.0 and not st[MLD].permanent


def test_damage_boost_multilayer_skips_moab_class(gdd):
    power = "TowerPower_DamageBoost"
    mld_t = _status_task(gdd, power, "MultiLayerDamage")
    excluded = set(mld_t.params["TargetingFilter"]["Exclude"]["BloonType"])
    m = make(gdd, power, bloons=(BloonSpec("Ceramic", 0, 40.0), BloonSpec("MOAB", 0, 20.0)))
    side = m.state.sides[0]
    cast(m, power)
    for bid in bloon_ids(side, gdd):
        name = gdd.bloon_order[int(side.bloons.type_idx[row(side, bid)])]
        has = MLD in (side.bloons.statuses.get(bid) or {})
        assert has == (name not in excluded), name


@pytest.mark.parametrize("power", ["TowerPower_BigBloonBeatdown", "TowerPower_BigBloonBuster"])
def test_big_bloon_damage_multiplier(gdd, power):
    from bloonsim.engine.bloons import add_bloon
    from bloonsim.engine.damage import apply_damage

    dm = _status_task(gdd, power, "DamageMultiplier")
    rate = f32(float(dm.params["DamageRate"]))
    m = make(gdd, power, bloons=(BloonSpec("MOAB", 0, 30.0), BloonSpec("Ceramic", 0, 50.0)))
    side = m.state.sides[0]
    (moab,), (cer,) = bloon_ids(side, gdd, "MOAB"), bloon_ids(side, gdd, "Ceramic")
    cast(m, power)
    assert side.bloons.statuses[moab][DMG_MULT].params["Multiplier"] == rate
    assert not side.bloons.statuses.get(cer)
    r = row(side, moab)
    h0 = float(side.bloons.health[r])
    apply_damage(side, gdd, ctx_of(m), r, 10, "Sharp")
    assert float(side.bloons.health[r]) == f32(h0 - f32(f32(10.0 * rate) + 0.0))
    rc = row(side, cer)
    hc = float(side.bloons.health[rc])
    apply_damage(side, gdd, ctx_of(m), rc, 1, "Sharp")
    assert float(side.bloons.health[rc]) == f32(hc - 1.0)
    # a BFB sent later in the window is covered for the rest of it
    m.step(30)
    (task,) = status_tasks(side)
    bfb = add_bloon(side, gdd, ctx_of(m), "BFB", sent=True, camo=False, regrow=False)
    assert side.bloons.statuses[bfb][DMG_MULT].remaining == task.remaining


def test_big_bloon_children_inherit_the_multiplier(gdd):
    """CDamageMultiplierStatusEffect has an empty filter: a popped MOAB's Ceramics keep x DamageRate."""
    from bloonsim.engine.damage import apply_damage

    power = "TowerPower_BigBloonBeatdown"
    m = make(gdd, power, bloons=(BloonSpec("MOAB", 0, 30.0),))
    side = m.state.sides[0]
    (moab,) = bloon_ids(side, gdd, "MOAB")
    cast(m, power)
    r = row(side, moab)
    apply_damage(side, gdd, ctx_of(m), r, int(side.bloons.health[r]), "Sharp")
    m.step(1)
    cers = bloon_ids(side, gdd, "Ceramic")
    assert cers
    for c in cers:
        assert side.bloons.statuses[c][DMG_MULT].remaining > 0.0


def test_big_bloon_slow(gdd):
    from bloonsim.engine.status import tick_statuses

    power = "TowerPower_BigBloonSlow"
    sl = _status_task(gdd, power, "MOABSlow")
    m = make(gdd, power, bloons=(BloonSpec("MOAB", 0, 30.0), BloonSpec("Ceramic", 0, 50.0)))
    side = m.state.sides[0]
    (moab,), (cer,) = bloon_ids(side, gdd, "MOAB"), bloon_ids(side, gdd, "Ceramic")
    cast(m, power)
    st = side.bloons.statuses[moab][MOAB_SLOW]
    assert st.speed_scale == f32(float(sl.params["SpeedScale"]))
    assert not side.bloons.statuses.get(cer)
    tick = tick_statuses(side, gdd, ctx_of(m), row(side, moab))
    assert tick.speed_factor == f32(float(sl.params["SpeedScale"]))


# ------------------------------------------------------------------------------------------------------------------
# Bloon Snipe
# ------------------------------------------------------------------------------------------------------------------


def test_snipe_kills_the_strongest_bloon(gdd):
    power = "TowerPower_Snipe"
    (eff,) = root(gdd, power, "Effect")
    m = make(gdd, power, bloons=(BloonSpec("Red", 0, 200.0), BloonSpec("Ceramic", 0, 150.0),
                                 BloonSpec("ZOMG", 0, 10.0), BloonSpec("MOAB", 0, 60.0)))
    side = m.state.sides[0]
    (zomg,) = bloon_ids(side, gdd, "ZOMG")
    n_before = len(bloon_ids(side, gdd))
    cast(m, power)
    # HoldBloon at once (inactive, no movement), the kill when the 0.3 s effect ends
    assert HOLD in side.bloons.statuses[zomg]
    n = countdown_steps(float(eff.params["Duration"]))
    m.step(n - 2)
    assert float(side.bloons.health[row(side, zomg)]) > 0.0
    m.step(1)
    assert float(side.bloons.health[row(side, zomg)]) <= 0.0
    m.step(1)
    assert zomg not in bloon_ids(side, gdd) and len(bloon_ids(side, gdd)) == n_before - 1  # no children


def test_snipe_tie_break_is_distance_to_end(gdd):
    power = "TowerPower_Snipe"
    m = make(gdd, power, bloons=(BloonSpec("Ceramic", 0, 40.0), BloonSpec("Ceramic", 0, 400.0)))
    side = m.state.sides[0]
    near, far = bloon_ids(side, gdd, "Ceramic")
    cast(m, power)
    assert HOLD in side.bloons.statuses.get(far, {}) and HOLD not in side.bloons.statuses.get(near, {})


def test_snipe_without_bloons_is_spent(gdd):
    power = "TowerPower_Snipe"
    m = make(gdd, power)
    cast(m, power)
    assert mp.tracker(m.state, 0, power).uses == 1
    m.step(30)
    assert not m.state.sides[0].tasks or all(t.kind != "status_on_spawn" for t in m.state.sides[0].tasks.values())


# ------------------------------------------------------------------------------------------------------------------
# Tower Mega Boost
# ------------------------------------------------------------------------------------------------------------------


def test_mega_boost_upgrades_every_tower_one_tier_free(gdm):
    from bloonsim.engine.tasks.powers_tower import mega_path

    power = "TowerPower_MegaBoost"
    rule = int(gdm.rules.raw["Rules"]["TowerBoostUpgradePath"])
    assert rule == -2 and gdm.rules.raw["Rules"]["TowerBoostIgnoreDefaultBehaviour"] is True
    towers = (TowerSpec("DartMonkey", 60, 200), TowerSpec("BombTower", 90, 200, (1, 1, 0)),
              TowerSpec("DartMonkey", 120, 200, (0, 0, 0, 1, 1)))
    m = make(gdm, power, towers=towers, ruleset="MegaBoosts", unknowns=UnknownsConfig(mega_boost_seed=12345))
    side = m.state.sides[0]
    before = {t.id: (t.upgrade_seq, t.total_spent) for t in side.towers.values()}
    cast(m, power)
    d0, bomb, d3 = side.towers.values()
    assert len(d0.upgrade_seq) == 1  # 0/0: the coin flip
    assert bomb.upgrade_seq == before[bomb.id][0] + (1,)  # 1/2 -> the higher path (rule -2)
    assert d3.upgrade_seq == before[d3.id][0] + (0,)  # 3/2 -> path 1 (special case), to 4/2
    for t in side.towers.values():
        assert t.total_spent == before[t.id][1]  # UpgradeTower(.., addSpent = 0): free, sell value unchanged
    assert mega_path(d3, rule, 0) == -1  # 4/2: path 2 to tier 3 is blocked by the tier-4 path
    ups = [e for e in m.state.events.events if e.kind is EventKind.TOWER_UPGRADED]
    assert len(ups) == 3 and all(e.data["cost"] == 0.0 for e in ups)


def test_mega_boost_coin_flip_follows_the_seed(gdm):
    from bloonsim.rng import minstd_next

    power = "TowerPower_MegaBoost"
    towers = tuple(TowerSpec("DartMonkey", 40 + 20 * i, 200) for i in range(6))
    for seed in (1, 777, 2**31 + 5):
        m = make(gdm, power, towers=towers, ruleset="MegaBoosts", unknowns=UnknownsConfig(mega_boost_seed=seed))
        cast(m, power)
        state = seed % (2**31 - 1) or 1
        for t in m.state.sides[0].towers.values():
            state = minstd_next(state)
            assert t.upgrade_seq == (state & 1,)


def test_mega_boost_temple_choice(gdm):
    power = "TowerPower_MegaBoost"
    towers = (TowerSpec("SuperMonkey", 60, 200, (0, 0, 0)), TowerSpec("DartMonkey", 160, 300))
    m = make(gdm, power, towers=towers, ruleset="MegaBoosts", unknowns=UnknownsConfig(mega_boost_seed=3))
    cast(m, power)
    sm, dart = m.state.sides[0].towers.values()
    assert sm.upgrade_seq == (0, 0, 0) and len(dart.upgrade_seq) == 1
