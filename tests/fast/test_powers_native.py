"""Wave 2 package 8: powers in the C++ engine (bloonsim/cpp/full/fs_powers.cpp).  [perf]

ActivatePower is applied natively for the powers ``bloonsim/fast/powers.py`` compiles (the Tower Boost family, the
placed Track powers: Red Hot Spikes, Bundles, Glue, Lots Of Glue, Acid; every Sabotage power; every Economy power;
the broadcast status tower powers; every Bloon power through pw_apply_at_spawn):
the tracker / lock / cooldown checks, the drop-point / picked-tower checks, the transient power tower, the power
weapon's task tree (TowerModifier tasks, power projectiles, sabotage profile tasks, the Economy tasks and their live
states), the power NetMessages, the POWER_ACTIVATED event and the action result. Every other power is refused with a
precise ``FallbackReason`` and its tick runs on Python. A ``Rollout(require_native=True)`` stays digest-equal to the
Python engine every tick.
"""

from __future__ import annotations

import pytest

from bloonsim.match.match import Match

#: the powers fs_powers.cpp applies (bloonsim/fast/powers.py compile_power_spec)
NATIVE_POWERS = frozenset({
    "TowerPower_Boost", "TowerPower_ImprovedBoost", "TowerPower_IntenseBoost", "TowerPower_LongBoost",
    "TowerPower_Empowered", "TowerPower_PopBoost", "TowerPower_RangeBoost",
    "TrackPower_RedHotSpikes", "TrackPower_BetterBundles", "TrackPower_EvenBetterBundles", "TrackPower_BestBundles",
    "TrackPower_MonkeyGlue", "TrackPower_LotsOfGlue", "TrackPower_MonkeyAcid",
    "SabotagePower_Cripple", "SabotagePower_DeactivatedAbilities", "SabotagePower_EcoChoke", "SabotagePower_EcoNerf",
    "SabotagePower_ExtraSlow", "SabotagePower_KnockOut", "SabotagePower_LongSlow", "SabotagePower_PowerLock",
    "SabotagePower_PriceGouge", "SabotagePower_SellFreeze", "SabotagePower_Slow", "SabotagePower_TeamTowerStun",
    "SabotagePower_TowerBlindness",
    "EconomyPower_BetterSoil", "EconomyPower_BudgetBloons", "EconomyPower_CashInjection", "EconomyPower_CopyEco",
    "EconomyPower_DualEcoBoost", "EconomyPower_EcoAmplifier", "EconomyPower_EcoBoost", "EconomyPower_FertileSoil",
    "EconomyPower_GeneticallyEnhancedCrops", "EconomyPower_ImprovedEcoBoost", "EconomyPower_RubberToGold",
    "EconomyPower_SaltedWounds", "EconomyPower_SuperEcoBoost",
    "TowerPower_BigBloonBeatdown", "TowerPower_BigBloonBuster", "TowerPower_BigBloonSlow", "TowerPower_CamoShred",
    "TowerPower_DamageBoost", "BloonPower_CamoRegrowEfficiency", "TowerPower_MegaBoost",
    # [B-144] [B-147]
    "TowerPower_Snipe", "TrackPower_ExplodingMegaPineapples", "TrackPower_GlueStorm", "TrackPower_Juggerlanche",
    "TrackPower_LightningBolts", "TrackPower_Shield", "TrackPower_SpikeStorm",
})
ZOOS = ["power_meta", "power_tower", "power_track", "power_sabotage", "power_sabotage2", "power_eco", "power_eco2",
        "power_status", "power_status2", "power_bloon", "power_bloon2", "power_mega", "power_instant", "power_live"]


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def nset(monkeypatch, gd):
    """Every tower type may run natively (the per-spec check still applies); strictness off by default."""
    from bloonsim import fast
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset(gd.towers))
    return bridge


def _pair(gd, ms, strict: bool = True):
    from bloonsim.fast import Rollout
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(ms, gd, require_native=strict)
    assert r.is_native, r.fallback_reason
    return m, r


def _submit(m, r, acts) -> None:
    for _, sa in acts:
        m.submit(sa.player, [sa.action], at_tick=sa.tick)
        r.submit(sa.player, sa.action, at_tick=sa.tick)


def _lockstep(m, r, ticks: int, every: int) -> None:
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick


def _zoo(gd, name: str, **override):
    from tests.fast.zoos import get_zoo, zoo_actions, zoo_state

    z = get_zoo(gd, name, **override)
    st = zoo_state(gd, z)
    return z, st, zoo_actions(z, st.tick, gd)


def _accepted_powers(ms) -> list[str]:
    return [r.action.power for r in ms.action_results if type(r.action).__name__ == "ActivatePower" and r.accepted]


@pytest.mark.parametrize("name", ZOOS)
def test_power_zoo(gd, cfull, nset, name):
    """The zoo's activations (both players) are applied natively; digest-equal every 10 ticks for 600 ticks."""
    z, st, acts = _zoo(gd, name)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 600, 10)
    assert r.python_ticks == 0
    got = _accepted_powers(m.state)
    want = {e.split("@")[0] for e in z.powers if int(e.split("@")[1]) < 600}
    assert set(got) == want and len(got) >= 2 * len(want) - 2, got


@pytest.mark.slow
@pytest.mark.parametrize("name", ZOOS)
def test_power_zoo_every_tick(gd, cfull, nset, name):
    """The whole zoo (boost expiries, rejected and accepted re-activations, projectiles used up), every tick."""
    z, st, acts = _zoo(gd, name)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, z.ticks, 1)
    assert r.python_ticks == 0


@pytest.mark.slow
@pytest.mark.parametrize("name,map_,rnd", [("power_meta", "mine", 28), ("power_track", "hydro_dam", 30),
                                           ("power_tower", "park", 25)])
def test_power_zoo_other_maps(gd, cfull, nset, name, map_, rnd):
    z, st, acts = _zoo(gd, name, map=map_, round=rnd)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 1800, 3)
    assert r.python_ticks == 0


def test_power_events_and_results(gd, cfull, nset):
    """POWER_ACTIVATED / POWER_EXPIRED events, the trackers, global lock and side.stats["power_towers"] match after
    the meta zoo's activations (the exported state is the digest's; this checks they happened)."""
    z, st, acts = _zoo(gd, "power_meta")
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 930, 30)
    rs = r.state
    kinds = [e.kind.value for e in rs.events.events]
    assert kinds.count("power_activated") == 8 and kinds.count("power_expired") == 2
    assert [len(s.stats["power_towers"]) for s in rs.sides] == [3, 3]
    # Red Hot Spikes piles: the weapon task reference and the camo detection of the pile (fix-rhs: no legacy context)
    piles = [p for s in rs.sides for p in s.tasks.values() if p.kind == "projectile" and p.task_ref[0][:1] == ("weapon",)]
    assert piles and all(p.can_hit_camo for p in piles)


def test_red_hot_spikes_pop_camo(gd, cfull, nset):
    """[fix-rhs] A Red Hot Spikes pile carries the weapon reference and the pile's camo detection: camo sent bloons
    crossing it on a tower-less field are hit (health or layers lost), natively and digest-equal every tick."""
    z, st, acts = _zoo(gd, "idle", powers=("TrackPower_RedHotSpikes@1@0.3", "TrackPower_RedHotSpikes@60@0.5"))
    for s in st.sides:
        for w in s.spawner.send_queue:
            w.camo = True
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    popped_camo = 0
    for _ in range(1200):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        for s in m.state.sides:
            b = s.bloons
            hit = (b.type_idx != b.spawned_type_idx) | (b.health < b.max_health)
            popped_camo = max(popped_camo, int((hit & b.camo & b.alive).sum()))
    assert r.python_ticks == 0
    assert popped_camo > 0


def test_compile_verdicts(gd, cfull):
    """Exactly :data:`NATIVE_POWERS` compile; every other power has a precise refusal."""
    from bloonsim.fast.powers import power_reason

    verdict = {name: power_reason(gd, name) for name in gd.powers}
    assert {n for n, v in verdict.items() if v is None} == NATIVE_POWERS
    # every power with a weapon is native (the cards without one are refused as such)
    for name, why in verdict.items():
        if gd.powers[name].category != "Bloon" and why is not None:
            assert why.endswith("no weapon"), (name, why)
    from bloonsim.fast.powers import bloon_power_reason

    for name, why in verdict.items():
        pd = gd.powers[name]
        if pd.category == "Bloon":
            # [package 8] Opponent Bloon powers: the bloon_boost message (fs_match.cpp), not a compiled spec; every
            # one is applied natively (Mega Boost's hard-coded modifier included)
            assert bloon_power_reason(gd, name) is None, (name, bloon_power_reason(gd, name))
            if pd.targeting_side != "Self":
                assert why and "not ported" in why, (name, why)


def test_sabotage_gates(gd, cfull, nset):
    """Player 0's sabotages lock player 1's UI natively: Sell Freeze (SellTower), Deactivated Abilities (UseAbility),
    Price Gouge (PlaceTower's UI price), Power Lock (ActivatePower); Knock Out picks one of the victim's towers
    (a bad id is POWER_INVALID_TARGET); strict, digest-equal every tick."""
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, UseAbility

    z, st, _ = _zoo(gd, "power_sabotage", powers=())
    from tests.fast.zoos import _ready_powers

    _ready_powers(gd, st, ("SabotagePower_SellFreeze", "SabotagePower_DeactivatedAbilities",
                           "SabotagePower_PriceGouge", "SabotagePower_PowerLock", "SabotagePower_KnockOut"))
    from bloonsim.engine.placement import can_place

    mine = sorted(st.sides[0].towers)
    theirs = sorted(st.sides[1].towers)
    spot = next((float(x), float(y)) for y in range(20, 300, 10) for x in range(20, 220, 10)
                if all(can_place(st.sides[p], gd, z.map, "DartMonkey", float(x), float(y)).ok for p in (0, 1)))
    for p in st.players:  # the plain price fits, Price Gouge's UI price does not
        p.cash = float(gd.towers["DartMonkey"].base_cost) * 1.05
    m, r = _pair(gd, st)
    t0 = m.tick
    plan = [(0, 0, ActivatePower("SabotagePower_KnockOut", target_tower_id=mine[0])),
            (1, 0, ActivatePower("SabotagePower_KnockOut", target_tower_id=theirs[0])),
            (40, 0, ActivatePower("SabotagePower_SellFreeze")),
            (80, 0, ActivatePower("SabotagePower_DeactivatedAbilities")),
            (120, 0, ActivatePower("SabotagePower_PriceGouge")),
            (160, 0, ActivatePower("SabotagePower_PowerLock")),
            (200, 1, SellTower(theirs[1])), (201, 1, UseAbility(theirs[0])),
            (202, 1, PlaceTower("DartMonkey", *spot)), (203, 1, ActivatePower("SabotagePower_SellFreeze")),
            (204, 0, PlaceTower("DartMonkey", *spot))]
    for dt, p, a in plan:
        m.submit(p, [a], at_tick=t0 + dt)
        r.submit(p, a, at_tick=t0 + dt)
    _lockstep(m, r, 260, 1)
    assert r.python_ticks == 0
    got = [(x.player, x.accepted, x.reason.value if x.reason else None) for x in m.state.action_results]
    assert got == [(0, False, "power_invalid_target")] + [(0, True, None)] * 5 + [
        (1, False, "sell_blocked"), (1, False, "abilities_blocked"), (1, False, "insufficient_cash"),
        (1, False, "power_locked"), (0, True, None)], got
    live = sorted(t.task_type for t in r.state.sides[1].tasks.values() if t.kind == "sabotage_profile")
    assert live == ["DisableUIFeature"] * 3 + ["UITowerCostMult"], live
    ko = [e.data for e in r.state.events.events if e.kind.value == "power_activated"][0]
    assert (ko["x"], ko["y"]) == (st.sides[1].towers[theirs[0]].x, st.sides[1].towers[theirs[0]].y)


def test_rejections_native(gd, cfull, nset):
    """Rejections in Python's order, natively: a drop point off the track or with no position
    (POWER_INVALID_TARGET), a fourth use (POWER_NO_USES), a power outside the trackers (NOT_IN_LOADOUT), a boost on
    cooldown (POWER_NOT_READY); a rejected placement uses nothing."""
    from bloonsim.match.actions import ActivatePower
    from tests.fast.zoos import power_point

    z, st, _ = _zoo(gd, "power_meta")
    m, r = _pair(gd, st)
    t0 = m.tick
    p0 = power_point(gd, z.map, 0, 0.35)
    plan = [(0, 0, ActivatePower("TrackPower_RedHotSpikes", 2.0, 2.0)),
            (0, 1, ActivatePower("TrackPower_RedHotSpikes")),
            (1, 0, ActivatePower("TrackPower_RedHotSpikes", *p0)), (2, 0, ActivatePower("TrackPower_RedHotSpikes", *p0)),
            (3, 0, ActivatePower("TrackPower_RedHotSpikes", *p0)), (4, 0, ActivatePower("TrackPower_RedHotSpikes", *p0)),
            (5, 1, ActivatePower("TowerPower_PopBoost")), (6, 1, ActivatePower("TowerPower_Boost")),
            (7, 1, ActivatePower("TowerPower_Boost"))]
    for dt, p, a in plan:
        m.submit(p, [a], at_tick=t0 + dt)
        r.submit(p, a, at_tick=t0 + dt)
    _lockstep(m, r, 60, 1)
    assert r.python_ticks == 0
    got = [(x.player, x.accepted, x.reason.value if x.reason else None) for x in m.state.action_results]
    assert got == [(0, False, "power_invalid_target"), (1, False, "power_invalid_target"), (0, True, None),
                   (0, True, None), (0, True, None), (0, False, "power_no_uses"), (1, False, "not_in_loadout"),
                   (1, True, None), (1, False, "power_not_ready")], got


def test_refused_power_falls_back(gd, cfull, nset):
    """A power fs_powers.cpp refuses runs its activation tick on Python with a precise reason (strict:
    NativeRequired); the two engines stay digest-equal. Every power with a weapon is native now, so the refusal is
    injected into the compile memo (bloonsim/fast/powers.py ensure_power_spec); the whole memo is restored after (its
    derived entries too)."""
    from bloonsim.fast.powers import _memo, power_spec_key

    memo = _memo(gd)
    saved = dict(memo)
    for name in ("TowerPower_Snipe", "TrackPower_LightningBolts"):
        memo[power_spec_key(name)] = f"{name}: refused for the test"
    try:
        _refused_body(gd)
    finally:
        memo.clear()
        memo.update(saved)


def _refused_body(gd):
    from bloonsim.fast import NativeRequired, Rollout
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.snapshot import clone_state
    from tests.fast.zoos import _ready_powers, power_point

    z, st, _ = _zoo(gd, "power_meta")
    _ready_powers(gd, st, ("TowerPower_Snipe", "TrackPower_LightningBolts"))
    strict = Rollout(clone_state(st), gd, require_native=True)
    strict.submit(0, ActivatePower("TowerPower_Snipe"))
    with pytest.raises(NativeRequired) as ei:
        strict.step(3)
    assert ei.value.reason.kind == "action" and "TowerPower_Snipe" in ei.value.reason
    assert "refused for the test" in ei.value.reason
    m, r = _pair(gd, st, strict=False)
    for p, a in [(0, ActivatePower("TowerPower_Snipe")),
                 (1, ActivatePower("TrackPower_LightningBolts", *power_point(gd, z.map, 1, 0.4)))]:
        m.submit(p, [a], at_tick=m.tick + 2)
        r.submit(p, a, at_tick=m.tick + 2)
    _lockstep(m, r, 120, 1)
    assert r.python_ticks >= 1
    reasons = {w.kind for w in r.fallback_counts}
    assert "action" in reasons, r.fallback_counts


def test_mega_boost_pass(gd, cfull, nset, monkeypatch):
    """[B-145] Tower Mega Boost's free upgrade pass runs natively when every upgrade of the pass has a native spec
    (TOWER_UPGRADED events with "mega_boost", the seed's unknown report); a pass that reaches a refused spec
    (a synthetic Cobra 2/1 / 1/2 refusal: [C8-4] the Engineer 4/0 and [sim-cobra] every Cobra tier are native now) or a
    tower action of the caster in the same tick runs that tick on Python with the precise reason, and the engines stay
    digest-equal."""
    from bloonsim.fast import NativeRequired, Rollout
    from bloonsim.match.actions import ActivatePower, SetTargeting
    from bloonsim.match.snapshot import clone_state

    from .helpers import private_gd, refuse_tiers

    z, st, acts = _zoo(gd, "power_mega")
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 30, 1)
    assert r.python_ticks == 0
    ups = [e for e in m.state.events.events if e.kind.value == "tower_upgraded" and e.data.get("mega_boost")]
    assert {e.player for e in ups} == {0, 1} and len(ups) >= 12, ups
    # a pass reaching a refused spec: Cobra 1/1's next tier (2/1 or 1/2, refused synthetically since sim-cobra ported
    # BoostReducer / BloonAdjustment / PlayerDamage) ([C8-4] the Engineer 4/0 used here before compiles now)
    refuse_tiers(monkeypatch, "CobraMonkey", min_tier=2)
    pgd = private_gd()  # (the C++ pass would use a Cobra 2/1 spec an earlier test compiled)
    z2, st2, acts2 = _zoo(pgd, "power_mega", towers=("DartMonkey@2/2", "SuperMonkey@3/0", "CobraMonkey@1/1",
                                                     "DartMonkey@1/0", "SuperMonkey@2/1", "CobraMonkey@1/1"))
    strict = Rollout(clone_state(st2), pgd, require_native=True)
    for _, sa in acts2[:2]:
        strict.submit(sa.player, sa.action, at_tick=sa.tick)
    with pytest.raises(NativeRequired) as ei:
        strict.step(2)
    assert "TowerPower_MegaBoost" in ei.value.reason and "CobraMonkey" in ei.value.reason, ei.value.reason
    m2, r2 = _pair(pgd, st2, strict=False)
    _submit(m2, r2, acts2[:2])
    _lockstep(m2, r2, 60, 1)
    assert r2.python_ticks >= 1
    # a tower action of the caster in the activation tick
    m3, r3 = _pair(gd, clone_state(st), strict=False)
    tid = sorted(st.sides[0].towers)[0]
    for a in (SetTargeting(tid, "Last"), ActivatePower("TowerPower_MegaBoost")):
        m3.submit(0, [a], at_tick=m3.tick + 1)
        r3.submit(0, a, at_tick=m3.tick + 1)
    _lockstep(m3, r3, 30, 1)
    assert r3.python_ticks == 1
    assert any("same tick" in w for w in r3.fallback_counts), r3.fallback_counts


def test_power_projectile_round_trip(gd, cfull, nset):
    """Power projectiles (("weapon", folder, file) references: Red Hot Spikes and the Bundles / Glue / Acid piles)
    survive a C++ import / export unchanged, and a Rollout started with them in flight stays digest-equal."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    for name in ("power_meta", "power_track"):
        z, st, acts = _zoo(gd, name)
        m = Match.from_state(st, gd)
        for _, sa in acts:
            m.submit(sa.player, [sa.action], at_tick=sa.tick)
        m.step(130)
        ms = m.state
        refs = {p.task_ref[0][:1] for s in ms.sides for p in s.tasks.values() if p.kind == "projectile"}
        assert ("weapon",) in refs, refs
        sim = bridge.to_sim(ms, gd)
        out = bridge.template_like(ms)
        bridge.export_into(sim, out)
        assert state_digest(out) == state_digest(ms)
        m2, r2 = _pair(gd, clone_state(ms))
        _lockstep(m2, r2, 300, 5)
        assert r2.python_ticks == 0


@pytest.mark.parametrize("name,at,kinds", [
    ("power_live", 34, {"fireovertime", "screenwipe", "chain"}),
    ("power_instant", 95, {"aoe", "timerfire", "effect"})])
def test_live_track_round_trip(gd, cfull, nset, name, at, kinds):
    """[B-144] [B-147] The live track states (FireOverTimeState / ScreenWipeState with their counted power tower,
    the ("weapon", ...) AoE / TimerFire / chain tasks) and Bloon Snipe's Effect task (no reference: the TaskSpec
    embedded) survive a C++ import / export unchanged; a Rollout started from them stays digest-equal and native."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    z, st, acts = _zoo(gd, name)
    m = Match.from_state(st, gd)
    for _, sa in acts:
        m.submit(sa.player, [sa.action], at_tick=sa.tick)
    m.step(at)
    ms = m.state
    live = {t.kind for s in ms.sides for t in s.tasks.values()}
    assert kinds <= live, live
    if name == "power_instant":
        assert any(t.kind == "effect" and t.spec is not None and t.task_ref == ((), ())
                   for s in ms.sides for t in s.tasks.values())
    for s in ms.sides:
        for t in s.tasks.values():
            assert bridge._task_reason(gd, t) is None, (t.kind, bridge._task_reason(gd, t))
    sim = bridge.to_sim(ms, gd)
    out = bridge.template_like(ms)
    bridge.export_into(sim, out)
    assert state_digest(out) == state_digest(ms)
    m2, r2 = _pair(gd, clone_state(ms))
    _lockstep(m2, r2, 300, 1)
    assert r2.python_ticks == 0


def test_snipe_strongest(gd, cfull, nset):
    """[B-144] Bloon Snipe's target is GetStrongestBloon's (the highest RBE, then the closest to the exit) and its
    Effect kills it after 0.3 s; both engines agree every tick."""
    from bloonsim.engine.targeting import bloon_static

    z, st, acts = _zoo(gd, "power_instant")
    bs = bloon_static(gd)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 91, 1)
    effects = [t for s in m.state.sides for t in s.tasks.values() if t.kind == "effect" and t.spec is not None]
    assert len(effects) == 2, effects
    for s, e in zip(m.state.sides, sorted(effects, key=lambda t: t.owner_player)):
        b = s.bloons
        alive = [i for i in range(len(b.id)) if b.alive[i] and not b.popped[i]]
        rbe = {i: int(bs.rbe[b.type_idx[i]]) for i in alive}
        top = max(rbe.values())
        assert e.hit_bloon is not None and rbe[next(i for i in alive if b.id[i] == e.hit_bloon)] == top
    _lockstep(m, r, 60, 1)
    assert r.python_ticks == 0


@pytest.mark.parametrize("name", ["power_eco", "power_eco2"])
def test_economy_effects(gd, cfull, nset, name):
    """The Economy zoos exercise every live effect natively (strict, digest-equal every 3 ticks): Cash Injection /
    Rubber to Gold cash, the Eco Amplifier / Rubber to Gold / Salted Wounds live tasks and their observers, the
    round-duration farm modifiers, Genetically Enhanced Crops' burst, Salted Wounds' leak reports and income, Budget
    Bloons' spawn modifier."""
    z, st, acts = _zoo(gd, name)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    seen = set()
    for _ in range(z.ticks // 3):
        m.step(3)
        r.step(3)
        ms = m.state
        for s in ms.sides:
            seen |= {t.kind for t in s.tasks.values() if t.kind != "projectile"}
            seen |= {k for k in ("pop_observers", "leak_observers") if k in s.stats}
            seen |= {"spawn:" + sm.source for sm in s.spawn_modifiers}
        seen |= {x.kind for x in ms.network}
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    stats = [p.stats for p in m.state.players]
    sources = {e.data.get("source") for e in m.state.events.events if e.kind.value == "income_changed"}
    if name == "power_eco":
        assert {"income_over_time", "cash_per_pop", "tower_modifier_round_duration", "pop_observers"} <= seen, seen
        assert all(s.get("cash_power", 0) > 0 and s.get("cash_pop", 0) > 0 for s in stats), stats
        assert "copy_eco" in sources, sources
    else:
        assert {"cash_for_leaks", "leak_observers", "opponent_bloon_leaks",
                "spawn:EconomyPower_BudgetBloons", "tower_modifier_round_duration"} <= seen, seen
        assert "per_leak" in sources, sources


@pytest.mark.parametrize("name,bits", [("power_status", ("DamageMultiplier", "MultiLayerDamage")),
                                       ("power_status2", ("DamageMultiplier", "MOABSlow"))])
def test_broadcast_statuses(gd, cfull, nset, name, bits):
    """The broadcast tower powers (TargetAll now, ApplyOnSpawn for the window) put their statuses on bloons on field
    and on bloons spawned later (status_on_spawn live task), natively and digest-equal every 3 ticks."""
    from bloonsim.constants import STATUS_FLAGS

    z, st, acts = _zoo(gd, name)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    seen, kinds = set(), set()
    for _ in range(z.ticks // 3):
        m.step(3)
        r.step(3)
        for s in m.state.sides:
            kinds |= {t.kind for t in s.tasks.values()}
            for sts in s.bloons.statuses.values():
                seen |= set(sts)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    assert "status_on_spawn" in kinds
    want = {STATUS_FLAGS[n] for n in bits}
    assert want <= seen, (want, seen)


@pytest.mark.parametrize("name", ["power_bloon", "power_bloon2"])
def test_bloon_power_effects(gd, cfull, nset, name):
    """[package 8] The Bloon power zoos exercise pw_apply_at_spawn natively (strict, digest-equal every 3 ticks):
    filtered speed statuses, the MOAB trail status (1<<35), modifiers used up (persists 0), Mega Boost's natural
    modifier, interval modifiers on queued sent waves, rank-ups that empty a regrow history."""
    from bloonsim.constants import STATUS_FLAGS

    z, st, acts = _zoo(gd, name)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    seen = set()
    for i in range(1500):
        m.step(1)
        r.step(1)
        for s in m.state.sides:
            seen |= {"persists0" for sm in s.spawn_modifiers if sm.persists == 0}  # dropped by the next upkeep
            if i % 3:
                continue
            for sts in s.bloons.statuses.values():
                for bit, x in sts.items():
                    seen.add(bit)
                    if "TargetingFilter" in x.params:
                        seen.add("filter")
            seen |= {"natural" for sm in s.spawn_modifiers if sm.affects & 2}
            seen |= {"interval" for w in s.spawner.send_queue for wm in w.modifiers if wm.interval_multiplier != 1.0}
            seen |= {"empty_hist" for h in s.bloons.regrow_history.values() if not h}
        if i % 3 == 2:
            assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    want = {STATUS_FLAGS["BloonSpeedBoost"], STATUS_FLAGS["BloonSpeedBoostEffect"], "natural", "interval"}
    if name == "power_bloon":
        # (power_bloon2 shows no filtered status at the sampled ticks since the rank-up runs the tick after the spawn,
        # engine.bloons.BloonTable.upgrade_to)
        want |= {STATUS_FLAGS["MOABSpeedBoostEffect"], "persists0", "empty_hist", "filter"}
    assert want <= seen, want - seen


def test_budget_bloons_send_price(gd, cfull, nset):
    """Budget Bloons halves the caster's send price and eco loss natively (match.sends.quote's spawn-modifier
    factors in fs_match.cpp do_send); the other player pays full price."""
    from bloonsim.match.actions import ActivatePower, SendBloons

    z, st, _ = _zoo(gd, "power_eco2", powers=())
    from tests.fast.zoos import _ready_powers

    _ready_powers(gd, st, ("EconomyPower_BudgetBloons",))
    for p in st.players:
        p.cash = 1e6
    for s in st.sides:  # the zoo's full send queues would refuse the sends (QUEUE_FULL)
        s.spawner.send_queue = []
    m, r = _pair(gd, st)
    t0 = m.tick
    plan = [(0, 0, ActivatePower("EconomyPower_BudgetBloons")), (5, 0, SendBloons("RedGroup1", camo=True)),
            (5, 1, SendBloons("RedGroup1", camo=True))]
    for dt, p, a in plan:
        m.submit(p, [a], at_tick=t0 + dt)
        r.submit(p, a, at_tick=t0 + dt)
    _lockstep(m, r, 30, 1)
    assert r.python_ticks == 0
    spent = [m.state.players[i].stats.get("spent", 0) for i in (0, 1)]
    got = [(x.player, x.accepted, x.reason.value if x.reason else None) for x in m.state.action_results]
    assert 0 < spent[0] < spent[1], (spent, got)


@pytest.mark.parametrize("name,nets,kinds", [
    ("power_sabotage", {"sabotage_power"}, {"sabotage_profile"}),
    ("power_eco", set(), {"income_over_time", "cash_per_pop", "tower_modifier_round_duration"}),
    ("power_eco2", {"power_effect", "opponent_bloon_leaks"}, {"cash_for_leaks"}),
    ("power_status", set(), {"status_on_spawn"}),
    ("power_bloon", {"bloon_boost"}, set())])
def test_power_state_round_trip(gd, cfull, nset, name, nets, kinds):
    """In-flight power messages and live power tasks survive a C++ import / export unchanged; a Rollout started from
    each state with a new kind in it stays digest-equal."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    z, st, acts = _zoo(gd, name)
    m = Match.from_state(st, gd)
    for _, sa in acts:
        m.submit(sa.player, [sa.action], at_tick=sa.tick)
    seen = set()
    for _ in range(600):
        m.step(1)
        ms = m.state
        new = ({x.kind for x in ms.network} & nets | {t.kind for s in ms.sides for t in s.tasks.values()} & kinds) - seen
        if not new:
            continue
        seen |= new
        sim = bridge.to_sim(ms, gd)
        out = bridge.template_like(ms)
        bridge.export_into(sim, out)
        assert state_digest(out) == state_digest(ms), new
        m2, r2 = _pair(gd, clone_state(ms))
        _lockstep(m2, r2, 200, 1)
        assert r2.python_ticks == 0
    assert seen == nets | kinds, seen


def _stream(gd, seed: int, ticks: int, map_name: str = "park"):
    """A seeded random stream on both fields: every native power (random drop points, some off the track; Knock Out
    on a random opponent tower), sells and abilities of the starting towers (under Sell Freeze / Deactivated
    Abilities), sends, and Dart / Tack placements (late towers missed by a running boost)."""
    import random

    from bloonsim.engine.placement import can_place
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SendBloons, StampedAction, UseAbility
    from tests.fast.zoos import _ready_powers, power_point

    z, st, _ = _zoo(gd, "power_meta", map=map_name)
    names = sorted(NATIVE_POWERS | {n for n, pd in gd.powers.items() if pd.category == "Bloon"})  # [package 8]
    _ready_powers(gd, st, tuple(names))
    for p in st.players:
        p.cash = 1e6
    rng = random.Random(seed)
    acts = []
    for dt in range(1, ticks, 7):
        p = rng.randrange(2)
        roll = rng.random()
        if roll < 0.45:
            n = rng.choice(names)
            x = y = None
            if gd.powers[n].placement_mode == "Tower":
                x, y = (power_point(gd, z.map, p, rng.random()) if rng.random() < 0.8
                        else (rng.uniform(0, 240), rng.uniform(0, 320)))
            tt = None
            if gd.powers[n].placement_mode == "TargetTower":  # Knock Out: an opponent tower, or a bad id
                tt = rng.choice(sorted(st.sides[1 - p].towers) + [10 ** 6])
            a = ActivatePower(n, x, y, tt)
        elif roll < 0.65:
            ids = sorted(st.sides[p].towers)
            a = SellTower(rng.choice(ids)) if rng.random() < 0.5 else UseAbility(rng.choice(ids))
        elif roll < 0.75:
            for _ in range(30):
                x, y = float(rng.randrange(10, 230)), float(rng.randrange(10, 310))
                if can_place(st.sides[p], gd, z.map, "DartMonkey", x, y).ok:
                    break
            a = PlaceTower(rng.choice(["DartMonkey", "TackTower"]), x, y)
        else:
            a = SendBloons(rng.choice(["RedGroup1", "BlueGroup1", "GreenGroup1", "CeramicGroup1"]))
        acts.append((st.tick + dt, StampedAction(tick=st.tick + dt, player=p, seq=-1, action=a)))
    return st, acts


def test_random_power_stream_short(gd, cfull, nset):
    st, acts = _stream(gd, 5, 600)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 600, 2)
    assert r.python_ticks == 0
    assert len(set(_accepted_powers(m.state))) >= 6


@pytest.mark.slow
@pytest.mark.parametrize("seed,map_", [(3, "park"), (11, "mine")])
def test_random_power_stream(gd, cfull, nset, seed, map_):
    """3000 ticks of the random stream, strict, digest-equal every tick."""
    st, acts = _stream(gd, seed, 3000, map_)
    m, r = _pair(gd, st)
    _submit(m, r, acts)
    _lockstep(m, r, 3000, 1)
    assert r.python_ticks == 0
    acc = set(_accepted_powers(m.state))  # [package 8] the pool holds every Bloon power too
    assert len(acc) >= 10 and {n.split("_")[0] for n in acc} >= {"TowerPower", "TrackPower", "BloonPower"}, acc


@pytest.mark.slow
@pytest.mark.parametrize("map_", ["park", "mine"])
def test_power_sweep(gd, cfull, nset, map_):
    """Every power in the data, on the meta loadout zoo: activated by player 0 at +0, player 1 at +45, both at +400;
    900 ticks, digests every 5. A native power never leaves C++; a refused one runs its ticks on Python, digest-equal."""
    from bloonsim.match.actions import ActivatePower, StampedAction
    from tests.fast.zoos import _ready_powers, power_point

    bad = []
    for name in sorted(gd.powers):
        z, st, _ = _zoo(gd, "power_meta", map=map_, powers=())
        _ready_powers(gd, st, (name,))
        for pl in st.players:  # one Bloon power per loadout (the sweep tests each power alone)
            if gd.powers[name].category == "Bloon":
                pl.powers = [t for t in pl.powers if gd.powers[t.power].category != "Bloon" or t.power == name]
        pd = gd.powers[name]
        acts = []
        for dt, ps in ((0, (0,)), (45, (1,)), (400, (0, 1))):
            for p in ps:
                x = y = None
                if pd.placement_mode == "Tower":
                    x, y = power_point(gd, z.map, p, 0.2 + dt / 1000.0)
                acts.append((st.tick + dt, StampedAction(tick=st.tick + dt, player=p, seq=-1,
                                                         action=ActivatePower(name, x, y))))
        m, r = _pair(gd, st, strict=False)
        _submit(m, r, acts)
        try:
            _lockstep(m, r, 900, 5)
        except AssertionError as e:
            bad.append((name, str(e)))
            continue
        if name in NATIVE_POWERS and r.python_ticks:
            bad.append((name, dict(r.fallback_counts)))
    assert not bad, bad
