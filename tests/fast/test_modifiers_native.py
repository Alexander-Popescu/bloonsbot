"""Package 4: the modifier stack on the full-tick C++ engine (``bloonsim/cpp/full/fs_modifiers.cpp``) against the
Python reference (``engine.modifiers``): strict Rollouts (a Python tick raises), state digests compared tick by
tick.  [C2]

Covered: Village auras over native towers (combine / recombine, per-stat first aura, range through the source's own
stack, CanTargetCamo / CanPopAllBloons flags, PoppingPower on fire-time snapshots), Call To Arms and Fan Club timed
modifiers (fired natively from a begun ability, ReplacesPriorityLevel, ApplyToUserTower, tower filters), Tower Boost
(the live power task cast on Python, then expiring natively with its POWER_EXPIRED event), Buccaneer Crow's Nest,
sabotage modifiers (Knock Out on an aura source: the IsFunctionallyEnabled gate, aura disable / re-enable; Team Tower
Stun, Slow, Price Gouge), RoundDuration power modifiers (Fertile Soil) and the import / export round trip.
"""

from __future__ import annotations

import pytest

from bloonsim.match.match import Match

from .zoos import get_zoo, zoo_state

ZOOS = ["village", "village_mix", "village_cta", "tower_boost", "village_boost", "bucc_aura", "dart_fanclub",
        "ability_fire", "village_farm"]


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def all_native(monkeypatch, gd):
    """Every tower type may run natively (the per-spec support check still applies)."""
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset(gd.towers))
    return bridge


def _lockstep(gd, ms, ticks: int, every: int):
    """Python Match and a strict Rollout from ``ms``; digests compared every ``every`` ticks."""
    from bloonsim.fast import Rollout
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(ms, gd, require_native=True)
    assert r.is_native, r.fallback_reason
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    return m, r


def _mod_count(ms) -> int:
    return sum(len(t.modifiers) for s in ms.sides for t in s.towers.values())


@pytest.mark.parametrize("name", ZOOS)
def test_modifier_zoo(gd, cfull, all_native, name):
    ms = zoo_state(gd, get_zoo(gd, name))
    m, _ = _lockstep(gd, ms, 600, 10)
    kinds = {t.kind for s in m.state.sides for t in s.tasks.values()}
    assert "tower_modifier" in kinds or _mod_count(ms) or name == "tower_boost"


@pytest.mark.slow
@pytest.mark.parametrize("name", ZOOS)
def test_modifier_zoo_long(gd, cfull, all_native, name):
    """Digest-equal every tick for 3600 ticks (Tower Boost / Call To Arms / Fan Club expire, round ends and starts)."""
    _lockstep(gd, zoo_state(gd, get_zoo(gd, name)), 3600, 1)


def test_tower_boost_live_task_and_expiry(gd, cfull, all_native):
    """The boost cast on Python (prelude tick) is a live power TowerModifierTask on every tower; it ends natively
    after 12 s (721 ticks) with POWER_EXPIRED, and the boosted cooldowns are back to normal."""
    ms = zoo_state(gd, get_zoo(gd, "tower_boost"))
    tasks = [t for s in ms.sides for t in s.tasks.values() if t.kind == "tower_modifier"]
    assert len(tasks) == 2 and all(t.power == "TowerPower_Boost" and t.source_tower is None for t in tasks)
    assert all(len(t.modifiers) == 1 for s in ms.sides for t in s.towers.values())
    m, r = _lockstep(gd, ms, 760, 20)
    st = r.state
    assert not [t for s in st.sides for t in s.tasks.values() if t.kind == "tower_modifier"]
    assert _mod_count(st) == 0
    assert sum(1 for e in st.events.events if e.kind.value == "power_expired") == 2


def _cooldown_exit(gd, m, side: int, tid: int, slot: int, limit: int, r=None) -> tuple[int, float, float]:
    """Step ``m`` (and the Rollout ``r`` in lockstep, digests compared every tick) until weapon ``slot`` of tower
    ``tid`` leaves COOLDOWN; (exit tick, the timer before the exit tick, the effective cooldown before it)."""
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.engine.weapons import effective_cooldown

    t0 = m.state.sides[side].towers[tid]
    w = gd.resolved(t0.type_name, tuple(t0.upgrade_seq)).weapons[slot]
    for _ in range(limit):
        t = m.state.sides[side].towers[tid]
        ws = t.weapons[slot]
        timer, cd = ws.timer, effective_cooldown(t, w, ws)
        m.step(1)
        if r is not None:
            r.step(1)
            assert r.digest() == m.digest(), m.tick
        ws = m.state.sides[side].towers[tid].weapons[slot]
        if ws.phase != WeaponPhase.COOLDOWN or ws.timer < timer:
            return m.tick, timer, cd
    raise AssertionError(f"weapon {tid}/{slot} still in COOLDOWN after {limit} ticks")


def test_tower_boost_shortens_running_cooldown(gd, cfull, all_native):
    """[C10-5] Tower Boost cast while a weapon is mid-COOLDOWN shortens that running cooldown at once: the weapon leaves
    COOLDOWN at the first tick whose timer reaches the boosted cooldown, earlier than without the boost, on both engines
    (digest-equal every tick, every tick native). Pins the per-tick re-evaluation of effective_cooldown through the
    tower's stack (fs_weapons.cpp): a cooldown cached across the modifier change would leave at the unboosted tick."""
    from bloonsim.constants import DT
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.engine.weapons import effective_cooldown
    from bloonsim.f32 import f32
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.snapshot import clone_state

    from .zoos import TOWER_BOOST

    ms = zoo_state(gd, get_zoo(gd, "power_meta", powers=(f"{TOWER_BOOST}@0",)))  # ready Tower Boost trackers
    m = Match.from_state(clone_state(ms), gd)
    pick = None
    for _ in range(600):  # a weapon early in a cooldown of at least 0.5 s, no modifier yet
        m.step(1)
        for si, side in enumerate(m.state.sides):
            for t in side.towers.values():
                rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
                for slot, ws in enumerate(t.weapons):
                    w = rt.weapons[slot] if slot < len(rt.weapons) else None
                    if ws is None or w is None or t.modifiers or ws.phase != WeaponPhase.COOLDOWN:
                        continue
                    cd = effective_cooldown(t, w, ws)
                    if cd >= 0.5 and 0.1 * cd <= ws.timer <= 0.3 * cd:
                        pick = (si, t.id, slot, cd)
                        break
                if pick:
                    break
            if pick:
                break
        if pick:
            break
    assert pick, "no weapon early in a cooldown"
    side, tid, slot, cd0 = pick
    base = clone_state(m.state)

    control = Match.from_state(clone_state(base), gd)  # no boost
    exit_ctl, _, cd_ctl = _cooldown_exit(gd, control, side, tid, slot, 600)
    assert cd_ctl == cd0

    mb = Match.from_state(clone_state(base), gd)
    r = Rollout(clone_state(base), gd, require_native=True)
    assert r.is_native, r.fallback_reason
    mb.submit(side, [ActivatePower(TOWER_BOOST)], at_tick=mb.tick)
    r.submit(side, ActivatePower(TOWER_BOOST), at_tick=mb.tick)
    exit_b, timer_b, cd_b = _cooldown_exit(gd, mb, side, tid, slot, 600, r)
    assert r.python_ticks == 0
    res = [a for a in mb.state.action_results if isinstance(a.action, ActivatePower)]
    assert res and all(a.accepted for a in res), [(a.accepted, a.reason) for a in res]
    assert mb.state.sides[side].towers[tid].modifiers, "the boost did not land on the tower"
    assert cd_b < cd0, (cd_b, cd0)
    assert exit_b < exit_ctl, (exit_b, exit_ctl)
    # the exit tick is the first whose float32 timer reaches the boosted cooldown (the timer before it did not)
    assert f32(cd_b - timer_b) > 0.0 and f32(cd_b - f32(timer_b + DT)) <= 0.0, (cd_b, timer_b)
    nat = r.state.sides[side].towers[tid].weapons[slot]
    ref = mb.state.sides[side].towers[tid].weapons[slot]
    assert (nat.phase, nat.timer) == (ref.phase, ref.timer)


def _inject_sabotage(ms) -> None:
    """Sabotage arrivals (network kind ``sabotage_power``) delivered in the next tick: Knock Out on field 0's first
    Village (an aura source), Team Tower Stun + Slow on field 1."""
    from bloonsim.engine.tasks.powers_sabotage import SABOTAGE_KIND
    from bloonsim.match.state import NetMessage

    s0 = ms.sides[0]
    vil = next(t for t in s0.towers.values() if t.type_name == "MonkeyVillage")

    def msg(seq, sender, power, x=None, y=None, tid=None):
        return NetMessage(deliver_at=0.0, seq=seq, sender=sender, kind=SABOTAGE_KIND, posted_tick=-1,
                          payload={"power": power, "caster": sender, "target": 1 - sender, "x": x, "y": y,
                                   "target_tower_id": tid})

    ms.network[:0] = [msg(-4, 1, "SabotagePower_KnockOut", vil.x, vil.y, vil.id),
                      msg(-3, 0, "SabotagePower_TeamTowerStun"), msg(-2, 0, "SabotagePower_Slow")]
    # (Price Gouge also fires a UITowerCostMult profile task, live kind "sabotage_profile": not native)


@pytest.mark.parametrize("ticks,every", [(900, 3), pytest.param(3600, 1, marks=pytest.mark.slow)])
def test_sabotage_modifiers(gd, cfull, all_native, ticks, every):
    """Knock Out disables an aura source (its aura stops, the towers are re-combined; IsFunctionallyEnabled also gates
    its weapons) and re-enables it 8 s later, natively; Team Tower Stun (a moving power modifier) / Slow are timed
    power modifiers on the other field."""
    ms = zoo_state(gd, get_zoo(gd, "village_mix"))
    _inject_sabotage(ms)
    m = Match.from_state(ms, gd)
    m.step(1)  # the arrival tick (a sabotage message is applied by the Python engine)
    powers = {t.power for s in m.state.sides for t in s.tasks.values() if getattr(t, "power", None)}
    assert powers == {"SabotagePower_KnockOut", "SabotagePower_Slow", "SabotagePower_TeamTowerStun"}
    _lockstep(gd, m.state, ticks, every)


def test_round_duration_power_modifier(gd, cfull, all_native):
    """Fertile Soil (TowerModifier with RoundDuration 2, ModifyNewlySpawnedTowers, Stackable false): the power task and
    its ``tower_modifier_round_duration`` companion run natively until round + 2 starts."""
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.powers import _fire_power_tasks

    ms = zoo_state(gd, get_zoo(gd, "village_farm"))  # farms: the CollectableMoney x1.4 modifier is collected natively
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    _fire_power_tasks(ms, gd, ctx, 0, 0, gd.powers["EconomyPower_FertileSoil"])
    kinds = [t.kind for t in ms.sides[0].tasks.values()]
    assert "tower_modifier_round_duration" in kinds
    r0 = ms.round.current
    m, r = _lockstep(gd, ms, 3000, 10)
    if r.round >= r0 + 2:
        assert not [t for t in r.state.sides[0].tasks.values() if t.kind.startswith("tower_modifier_round")]


def test_modifier_import_export_roundtrip(gd, cfull, all_native):
    """Towers' stacks, projectiles' snapshots and the modifier live tasks survive to_sim + export_into unchanged."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    m = Match.from_state(zoo_state(gd, get_zoo(gd, "village_boost")), gd)
    m.step(90)
    snaps = [p for s in m.state.sides for p in s.tasks.values() if p.kind == "projectile" and p.modifier_snapshot]
    assert snaps and _mod_count(m.state)
    ms = clone_state(m.state)
    sim = bridge.to_sim(ms, gd)
    bridge.export_into(sim, ms)
    assert state_digest(ms) == state_digest(m.state)


def test_village_over_farms(gd, cfull, all_native):
    """Package 5 x 4: Banana Farms in a Village aura fire RandomFires carrying the farm's stack (modifier_snapshot,
    exported natively), the farmer's CollectCollectables range goes through the snapshot; digest-equal throughout."""
    from bloonsim.fast import Rollout
    from bloonsim.match.snapshot import clone_state

    ms = zoo_state(gd, get_zoo(gd, "village_farm"))
    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(ms, gd, require_native=True)
    seen_snap = False
    for _ in range(240):
        m.step(5)
        r.step(5)
        assert r.digest() == m.digest(), m.tick
        seen_snap = seen_snap or any(t.kind == "randomfire" and t.modifier_snapshot
                                     for s in m.state.sides for t in s.tasks.values())
    assert r.python_ticks == 0 and seen_snap


def test_village_in_the_default_native_set(gd, cfull, monkeypatch):
    """Monkey Village is in ``bridge.NATIVE_TOWER_TYPES``: a Village field with Darts and Tacks runs strictly native
    with the default set."""
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    assert "MonkeyVillage" in bridge.NATIVE_TOWER_TYPES
    _lockstep(gd, zoo_state(gd, get_zoo(gd, "village")), 300, 10)


def test_village_sequences_compile(gd):
    """Every Village sequence compiles except the 4/x ChainTasks (Energy Beacon); Bomb Tower's ability TowerModifier
    compiles (with package 1's statuses only its x/4 TimerFire is refused)."""
    import itertools

    from bloonsim.fast import static

    def refusals(tower):
        out = {}
        for a, b in gd.towers[tower].legal_combos:
            for pos in itertools.combinations(range(a + b), b):
                seq = tuple(1 if i in pos else 0 for i in range(a + b))
                try:
                    static.compile_spec(gd, tower, seq)
                except static.SpecUnsupported as e:
                    out[str(e)] = out.get(str(e), 0) + 1
        return out

    # [package 3] ChainTasks (Energy Beacon) and TimerFire (MOAB Assassin) compile now (with package 2's Target)
    assert refusals("MonkeyVillage") == {}
    assert refusals("BombTower") == {}
    assert refusals("DartMonkey") == {}


def test_upgrade_set_target_mode_with_tower_modifiers(gd, cfull, all_native):
    """[package 3] B-10 native: an upgrade whose TowerUpgrade sets TargetingMode on a tower with TowerModifier tasks
    (Sub and Village tier-4 upgrades) fires the previous PlacementFiringSequence with the new weapons, and the
    TerminateOnUserUpgrade TowerModifier tasks that shot created end at once (fs_modifiers.cpp
    end_upgrade_shot_modifiers); digest-equal every tick, no Python tick."""
    from types import SimpleNamespace

    from bloonsim.engine.towers import _upgrade_sets_target_mode
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import UpgradeTower
    from bloonsim.match.snapshot import clone_state

    from .helpers import zoo_state as zoo3

    ms = zoo3(gd, "py", ("MonkeySub", "MonkeyVillage", "DartMonkey"), tiers=4)
    for p in ms.players:
        p.cash = 10.0 ** 6
    ups = []
    for side in (0, 1):
        for t in ms.sides[side].towers.values():
            if t.type_name not in ("MonkeySub", "MonkeyVillage"):
                continue
            for path in (0, 1):
                nseq = tuple(t.upgrade_seq) + (path,)
                if _upgrade_sets_target_mode(gd, SimpleNamespace(type_name=t.type_name, upgrade_seq=nseq), path):
                    ups.append((side, t.id, path, t.type_name))
                    break
    assert {u[3] for u in ups} == {"MonkeySub", "MonkeyVillage"}, ups
    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(ms, gd, require_native=True)
    assert r.is_native, r.fallback_reason
    m.step(5)
    r.step(5)
    n0 = len(m.state.action_results)
    for side, tid, path, _ in ups:
        m.submit(side, [UpgradeTower(tid, path)], at_tick=m.tick)
        r.submit(side, UpgradeTower(tid, path), at_tick=m.tick)
    for _ in range(240):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
    res = m.state.action_results[n0:]
    assert len(res) == len(ups) and all(a.accepted for a in res), [(a.accepted, a.reason) for a in res]
    assert r.python_ticks == 0, r.fallback_counts
