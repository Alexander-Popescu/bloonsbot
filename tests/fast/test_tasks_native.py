"""[wave 2, package 3] The remaining task types on the C++ engine (``bloonsim/cpp/full/fs_tasks.cpp``): digest-equal to the
Python reference, every tick, with the Rollout never falling back (``require_native``).

Two kinds of runs:

* **real towers** whose every task now compiles: Dartling Gun 4/x (RayIntersect) and x/4 (Rocket Storm:
  EnableWeaponSlot / RestoreAmmo / AcquireTarget rockets with ammo), Tack Tower x/4 (Blade Maelstrom: MultiFire
  ShotDelay timers). Abilities are UseAbility actions, applied by the Python engine for their tick (C3); the live
  tasks they create then run natively.
* **synthetic towers**: the real towers using TimerFire / ChainTasks / RandomFire / AreaOfEffect Duration / Effect
  with sub-tasks also need other wave-2 packages (statuses, movements, collectables, sub-towers), so each of these
  task types is grafted, with the real data's parameters, onto a Dart Monkey 0/0 weapon of a private GameData
  (``gd._resolved`` patched). Both engines read the same patched ResolvedTower.
"""

from __future__ import annotations

import collections
import dataclasses

import pytest

from bloonsim.data.towers import TaskSpec

T = TaskSpec
BLOON_BOOST = "BloonPower_Boost"
_FWD = {"Type": "Forward", "Speed": 503.125, "CutOffDistance": 100.625}


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if fast.lib is None:
        pytest.skip(fast.LOAD_ERROR)
    return fast.lib


@pytest.fixture
def native_all(monkeypatch):
    from bloonsim.fast import bridge

    monkeypatch.setenv(bridge.NATIVE_TOWERS_ENV, "all")
    return bridge


def _proj(children: tuple, persists: int = 2, **kw) -> TaskSpec:
    p = {"NumPersists": persists, "TerminateOnZeroPersists": True, "CollisionType": "Once", "Movement": dict(_FWD)}
    p.update(kw)
    return T("Projectile", p, tuple(children))


def _dmg(amount: int = 1, dtype: str = "Plasma") -> TaskSpec:
    return T("Damage", {"DamageType": dtype, "Amount": amount})


def _aoe(rng: float, mx: int = -1, children: tuple = (), **kw) -> TaskSpec:
    p = {"Range": rng, "MaxTargets": mx}
    p.update(kw)
    return T("AreaOfEffect", p, tuple(children) or (_dmg(),))


def _real(gd, tower: str, seq: tuple, slot: int, path: tuple) -> TaskSpec:
    node = gd.resolved(tower, seq).weapons[slot].tasks[path[0]]
    for i in path[1:]:
        node = node.children[i]
    return node


def _scenarios(gd) -> dict[str, tuple[str, int, tuple, dict]]:
    """name -> (map, round, root tasks of the Dart Monkey 0/0 weapon, weapon param overrides)."""
    chain = _real(gd, "MonkeyApprentice", (0, 0, 0, 0), 1, (0,))  # ChainLightning: NumPersists 4, NumJumps 3
    beacon = _real(gd, "MonkeyVillage", (0, 0, 0, 0), 1, (0,))  # EnergyBeacon: NumPersists 1, NumJumps 0
    beacon = dataclasses.replace(beacon, children=tuple(c for c in beacon.children if c.type == "Damage"))
    mortar = _real(gd, "MortarTower", (1, 1), 0, (0,))  # RandomFire Range 37.5, TargetIsWeaponTaskOrigin
    mortar = dataclasses.replace(mortar, children=(_aoe(18.75, 8),))
    farm = _real(gd, "BananaFarm", (0, 0, 0, 0), 0, (0,))  # RandomFire Range 75, FireFullRange, wait 0-2 s
    farm = dataclasses.replace(farm, children=(_proj((_dmg(),), 3),))
    supply = _real(gd, "SupplyDropPlane", (0, 0, 0, 0), 0, (0,))  # RandomFire wait 1.5-2.5 s, not full range
    supply = dataclasses.replace(supply, children=(_aoe(30.0, 6),))
    spikes = _real(gd, "SpikeFactory", (1, 1), 0, (0,))  # RandomFire path search, FireFullRange, UseRangeModifier
    spikes = dataclasses.replace(spikes, children=(_proj((_dmg(),), 4),))  # (Forward instead of the MotionCurve pile)
    trap = _real(gd, "MonkeyEngineer", (0, 0, 0, 0), 3, (0,))  # path search, x mod int(maxR), TargetIsWeaponTaskOrigin
    trap = dataclasses.replace(trap, children=(_aoe(15.0, 3),))
    strike = _real(gd, "MonkeySub", (0, 0, 1, 1, 1, 1), 3, (0, 0))  # DamageSpread 6000, Range 93.75 (First Strike)
    rbe = _real(gd, "MonkeyEngineer", (0, 0, 0, 0), 3, (0, 0, 0))  # Bloon Trap: [MultiLayerDamage Kill, TrapBloon]
    trap_hit = tuple(c for c in rbe.children[:2])
    assassin = _real(gd, "BombTower", (0, 0, 1, 1, 1, 1), 1, (0, 1))  # TimerFire 0.1 s (MOAB Assassin)
    supavac = _real(gd, "Bloonchipper", (0, 0, 1, 1, 1, 1), 2, (1,))  # TimerFire 0.2 s, InitialTime 0, 40 loops
    supavac = dataclasses.replace(supavac, params={**supavac.params, "NumLoops": 6}, children=(_aoe(25.0, 4),))
    return {
        "timerfire_on_hit": ("park", 25, (_proj((_dmg(), dataclasses.replace(assassin, children=(_aoe(30.0, 5),)))),),
                             {}),
        "timerfire_loops": ("mine", 28, (supavac, _proj((_dmg(),))), {}),
        "aoe_duration": ("park", 25, (_proj((_dmg(), _aoe(25.0, 10, Duration=0.5)), 1),), {}),
        "chain_root": ("mine", 28, (chain,), {"TargetRange": 75.0}),
        "chain_on_hit": ("interchange", 30, (_proj((_dmg(), beacon, chain), 2),), {}),
        "randomfire_mortar": ("park", 25, (mortar,), {}),
        "randomfire_wait": ("mine", 28, (farm, supply, _proj((_dmg(),))), {"CooldownTime": 0.4}),
        "randomfire_path": ("mine", 28, (spikes, trap), {"CooldownTime": 0.3}),
        "damage_spread": ("park", 25, (_proj((strike,), 1),), {"CooldownTime": 1.5}),
        "trap_bloon": ("park", 25, (_proj(trap_hit, 1, TargetingFilter=rbe.params["TargetingFilter"]),),
                       {"CooldownTime": 0.6}),
        "randomfire_path_park": ("park", 25, (spikes, trap, _proj((_dmg(),))), {"CooldownTime": 0.5}),
        "shotdelay_native": ("park", 25, (T("MultiFire", {"FireCount": 5, "ShotDelay": 0.05, "AngleIncrement": 10.0,
                                                         "InitialOffset": -20.0}, (_proj((_dmg(),)),)),
                                         _proj((_dmg(), T("MultiFire", {"FireCount": 3, "ShotDelay": 0.1,
                                                                       "AngleIncrement": 120.0, "AimAtTarget": False},
                                                         (_proj((_dmg(),), 1),))), 1)), {}),
        "effect_sub": ("park", 25, (_proj((_dmg(), T("Effect", {"SpriteFile": "engineer_foam_puddle_spawn.json"},
                                                    (_aoe(20.0, 4),)),
                                           T("Effect", {"Duration": 0.25, "UseDirection": True},
                                             (_proj((_dmg(),), 1),))), 1),), {}),
    }


def _synthetic_gd(tasks: tuple, wparams: dict):
    """A private GameData (never the memoized ``load_game_data`` one: its caches stay clean) whose Dart Monkey 0/0
    weapon (slot 0) runs ``tasks``."""
    from bloonsim.data.gamedata import build_game_data
    from bloonsim.data.locate import find_game_data_root
    from bloonsim.data.upgrades import ResolutionPolicy

    gd = build_game_data(find_game_data_root(None))
    rt = gd.resolved("DartMonkey", ())
    w = rt.weapons[0]
    weapons = (dataclasses.replace(w, tasks=tuple(tasks), params={**w.params, **wparams}),) + tuple(rt.weapons[1:])
    gd._resolved[(("DartMonkey", ()), ResolutionPolicy())] = dataclasses.replace(rt, weapons=weapons)
    return gd


def synthetic_inputs(name: str, gd=None):
    """(GameData, start state) of a synthetic scenario: four Dart Monkeys 0/0 per field running the grafted tree."""
    from bloonsim.data.gamedata import load_game_data

    from .zoos import Zoo, zoo_state

    base = gd if gd is not None else load_game_data()
    mp, rnd, tasks, wparams = _scenarios(base)[name]
    sgd = _synthetic_gd(tasks, wparams)
    z = Zoo(("DartMonkey",), tiers=0, round=rnd, map=mp, loadout=("DartMonkey", "TackTower", "SuperMonkey"))
    return sgd, zoo_state(sgd, z)


def _lockstep(gd, ms, ticks: int, actions=(), python_ticks: int = 0, every: int = 1):
    """Python Match and a Rollout side by side; digests equal every ``every`` ticks and the Rollout runs every tick
    natively but ``python_ticks`` (the ticks of actions applied by Python). Returns (live-task kinds seen on the
    Python side, the Python Match)."""
    from bloonsim.fast import Rollout
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(clone_state(ms), gd, require_native=not python_ticks)
    assert r.is_native, r.fallback_reason
    t0 = m.tick
    for at, p, a in actions:
        m.submit(p, [a], at_tick=t0 + at)
        r.submit(p, a, at_tick=t0 + at)
    kinds: set[str] = set()
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        for s in m.state.sides:
            kinds.update(t.kind for t in s.tasks.values())
        assert r.digest() == m.digest(), m.tick
    if python_ticks >= 0:  # (-1: any number of Python ticks)
        assert r.python_ticks == python_ticks
    return kinds, m


#: the live kinds each synthetic scenario must create (else the scenario tests nothing)
_EXPECT = {"timerfire_on_hit": {"timerfire"}, "timerfire_loops": {"timerfire"}, "aoe_duration": {"aoe"},
           "chain_root": {"chain"}, "chain_on_hit": {"chain"}, "randomfire_mortar": set(),
           "randomfire_wait": {"randomfire"}, "randomfire_path": set(), "randomfire_path_park": set(),
           "damage_spread": set(), "trap_bloon": set(),
           "shotdelay_native": {"timer"}, "effect_sub": {"effect"}}


@pytest.mark.parametrize("name", sorted(_EXPECT))
def test_synthetic_task_zoo(gd, cfull, native_all, name):
    sgd, ms = synthetic_inputs(name, gd)
    kinds, m = _lockstep(sgd, ms, 600)
    assert _EXPECT[name] <= kinds, kinds
    assert any(s.stats.get("damage_by_tower") or s.stats.get("pops_by_tower") for s in m.state.sides)
    if name.startswith("randomfire_path"):  # the path search found the track (TowerState.flags["prev_target_pos"])
        assert any(t.flags.get("prev_target_pos") for s in m.state.sides for t in s.towers.values())


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted(_EXPECT))
def test_synthetic_task_zoo_long(gd, cfull, native_all, name):
    """3600 ticks (round ends / starts included) with Bloon Boost."""
    from bloonsim.match.actions import ActivatePower

    sgd, ms = synthetic_inputs(name, gd)
    for p in ms.players:
        for tr in p.powers:
            if tr.power == BLOON_BOOST:
                tr.elapsed = 1000.0
    kinds, _ = _lockstep(sgd, ms, 3600,
                         actions=[(1, 0, ActivatePower(BLOON_BOOST)), (1, 1, ActivatePower(BLOON_BOOST))])
    assert _EXPECT[name] <= kinds, kinds


def _tower_zoo(gd, tower: str, tiers: int, map_name: str, rnd: int):
    from .zoos import get_zoo, zoo_state

    return zoo_state(gd, get_zoo(gd, f"tower:{tower}", tiers=tiers, map=map_name, round=rnd))


def _ability_actions(gd, ms, period: int, ticks: int) -> tuple[list, int]:
    """UseAbility for every ability slot every ``period`` ticks from tick 30; (actions, number of ticks they put on
    Python). [0b] UseAbility is a native action (BeginFiring): 0; the abilities' timers / weapon control now also fire
    natively."""
    from bloonsim.engine.abilities import tower_ability_slots
    from bloonsim.match.actions import UseAbility

    out = []
    for k in range(30, ticks, period):
        for side in ms.sides:
            for t in side.towers.values():
                for slot in tower_ability_slots(gd, t):
                    out.append((k, t.owner, UseAbility(t.id, slot)))
    return out, 0


@pytest.mark.parametrize("map_name,rnd", [("park", 25), ("mine", 28)])
def test_dartling_ray_and_rocket_storm(gd, cfull, native_all, map_name, rnd):
    """Dartling 4/1 (Ray of Doom) and 1/4 (Rocket Storm: the rockets fire natively with their ammo)."""
    ms = _tower_zoo(gd, "DartlingGun", 5, map_name, rnd)
    ray = {t.id for s in ms.sides for t in s.towers.values() if tuple(t.upgrade_seq) == (0, 0, 0, 0, 1)}
    assert ray and any(tuple(t.upgrade_seq) == (1, 1, 1, 1, 0) for s in ms.sides for t in s.towers.values())
    _, m = _lockstep(gd, ms, 900)
    hit = set().union(*(set(s.stats.get("damage_by_tower") or {}) for s in m.state.sides))
    assert ray & hit  # the rays hit something


@pytest.mark.parametrize("map_name,rnd", [("mine", 28), ("park", 25)])
def test_village_beacon_and_mortar_with_auras(gd, cfull, native_all, map_name, rnd):
    """Village 4/1 (Energy Beacon ChainTasks + MultiLayerDamage, its auras over the others) and 1/4, Mortar 4/1 and
    1/4 (RandomFire), Dart: everything native and digest-equal every tick."""
    from .helpers import zoo_state

    ms = zoo_state(gd, "py", ("MonkeyVillage", "MortarTower", "DartMonkey"), tiers=5, round_index=rnd,
                   map_name=map_name)
    kinds, _ = _lockstep(gd, ms, 1200)
    assert "chain" in kinds


def test_sold_farm_pending_randomfire_native(gd, cfull, native_all):
    """[tv2-farm] Farms sold while their RandomFires wait keep firing from the removed tower (RandomFireState.user_tower,
    shared by the farm's pending tasks; its RNG feeds the crates): native (package 0b's SellTower + package 3's
    user_tower), digest-equal, never on Python."""
    from bloonsim.match.actions import SellTower
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    ms = _tower_zoo(gd, "BananaFarm", 2, "park", 6)  # farms fire at the next round start
    probe = Match.from_state(clone_state(ms), gd)
    owners: list[tuple[int, int]] = []
    for _ in range(7200):
        probe.step(1)
        pend = {(s.index, k.owner_tower) for s in probe.state.sides for k in s.tasks.values()
                if k.kind == "randomfire" and k.alive}
        if pend:
            owners = sorted(pend)
            break
    assert owners, "no pending RandomFire"
    at = probe.tick - ms.tick + 1
    acts = [(at, side, SellTower(tid)) for side, tid in owners]
    for side, tid in owners:
        probe.submit(side, [SellTower(tid)], at_tick=ms.tick + at)
    probe.step(2)
    assert not any(t.id == tid for side, tid in owners for t in probe.state.sides[side].towers.values())
    assert any(getattr(k, "user_tower", None) is not None for s in probe.state.sides for k in s.tasks.values())
    kinds, m = _lockstep(gd, ms, at + 300, actions=acts)
    assert "randomfire" in kinds
    assert not any(t.id == tid for side, tid in owners for t in m.state.sides[side].towers.values())


def _temple_state(gd, map_name: str, rnd: int, victims: tuple):
    """Both fields: a Super Monkey 3/0 by the track with ``victims`` ((type, seq) at offsets) around it, cash for the
    Temple upgrade."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    types = tuple(dict.fromkeys(("SuperMonkey",) + tuple(v[0] for v in victims)))
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(types[:3]),) * 2, seed=5, core="py")
    offs = ((24.0, 0.0), (-24.0, 0.0), (0.0, 26.0), (0.0, -26.0), (18.0, 18.0), (-18.0, -18.0))
    specs = []
    for side in cfg.map_sides:
        r = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
        r = r[min(r)]
        j = int(0.35 * (len(r.xs) - 1))
        x = min(max(float(r.xs[j]) + 30.0, 30.0), 210.0)
        y = min(max(float(r.ys[j]), 30.0), 290.0)
        out = [TowerSpec("SuperMonkey", x, y, (0, 0, 0))]
        for k, (vt, seq) in enumerate(victims):
            dx, dy = offs[k % len(offs)]
            out.append(TowerSpec(vt, x + dx, y + dy, seq))
        specs.append(tuple(out))
    sends = ("CeramicGroup1", "MOABSpaced1", "ZebraGroup1")
    return build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
        PlayerSpec(cash=100000.0, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
        incoming_sends=(sends, sends), trust_positions=True), gd)


_VICTIMS_STATUS = (("BombTower", (0, 0, 1, 1)), ("MortarTower", (0, 0, 0)), ("SuperMonkey", (0, 1)),
                   ("MortarTower", (1, 1)), ("SuperMonkey", (0, 0)), ("BombTower", (0, 0, 0)))
_VICTIMS_PLAIN = (("DartMonkey", (0, 0)), ("TackTower", (0, 1)), ("SuperMonkey", (0, 1)),
                  ("DartMonkey", (1, 1)), ("SuperMonkey", (0, 0)), ("TackTower", (0, 0)))


@pytest.mark.parametrize("victims,native", [(_VICTIMS_PLAIN, True), (_VICTIMS_STATUS, False)])
@pytest.mark.parametrize("map_name,rnd", [("park", 22), ("mine", 26)])
def test_temple_sacrifice_native(gd, cfull, native_all, map_name, rnd, victims, native):
    """Super 3/0 -> 4/0 (native UpgradeTower): the Sacrifice task flags the towers in range (Bomb / Mortar: category 0,
    Super Monkeys: 3), they are removed after their Process, the live "sacrifice" enables the bonus slots after the
    animation, slot 7 fires with its per-fire Damage modifier, the unused slots are removed. Digest-equal every tick.
    Victims without statuses: never on Python. Status-applying victims (Bomb stun, Mortar): the upgrade tick runs on
    Python (fs_actions.cpp sacrifice_unsafe: their GoneTower would be read), then their in-flight projectiles do."""
    from bloonsim.match.actions import UpgradeTower

    ms = _temple_state(gd, map_name, rnd, victims)
    supers = [(s.index, t.id) for s in ms.sides for t in s.towers.values()
              if t.type_name == "SuperMonkey" and tuple(t.upgrade_seq) == (0, 0, 0)]
    acts = [(5, side, UpgradeTower(tid, 0)) for side, tid in supers]
    kinds, m = _lockstep(gd, ms, 900, actions=acts, python_ticks=0 if native else -1)
    assert "sacrifice" in kinds
    for side, tid in supers:
        s = m.state.sides[side]
        t = s.towers[tid]
        assert tuple(t.upgrade_seq) == (0, 0, 0, 0) and t.flags.get("removed_slots")
        assert len(s.towers) < len(victims) + 1  # the victims in range are gone
        assert t.weapons[7] is not None and t.weapons[7].private.get("fire_modifiers")


def test_dartling_rocket_storm_ability(gd, cfull, native_all):
    ms = _tower_zoo(gd, "DartlingGun", 5, "interchange", 25)
    acts, n = _ability_actions(gd, ms, 700, 1500)
    _lockstep(gd, ms, 1500, actions=acts, python_ticks=n)


def test_tack_blade_maelstrom_timers(gd, cfull, native_all):
    """Tack 0/4: the ability's MultiFire ShotDelay schedules 59 live timers per burst (fired on Python, run natively)."""
    ms = _tower_zoo(gd, "TackTower", 5, "park", 25)
    acts, n = _ability_actions(gd, ms, 1300, 300)
    kinds, _ = _lockstep(gd, ms, 300, actions=acts, python_ticks=n)
    assert "timer" in kinds


PKG3_ZOOS = ("tasks_timers", "tasks_chain", "tasks_weapons", "tasks_spawn")


@pytest.mark.parametrize("name", PKG3_ZOOS)
def test_package3_zoo(gd, cfull, native_all, name):
    """The package-3 zoos of tests/fast/zoos.py (each task type on real towers, abilities begun): digests every 5."""
    from bloonsim.match.actions import ActivatePower

    from .zoos import get_zoo, zoo_state

    ms = zoo_state(gd, get_zoo(gd, name))
    _lockstep(gd, ms, 300, every=5, actions=[(1, p, ActivatePower(BLOON_BOOST)) for p in (0, 1)])


@pytest.mark.slow
@pytest.mark.parametrize("name", PKG3_ZOOS)
def test_package3_zoo_every_tick(gd, cfull, native_all, name):
    from bloonsim.match.actions import ActivatePower

    from .zoos import get_zoo, zoo_state

    ms = zoo_state(gd, get_zoo(gd, name))
    _lockstep(gd, ms, 2400, every=1, actions=[(1, p, ActivatePower(BLOON_BOOST)) for p in (0, 1)])


@pytest.mark.parametrize("map_name,rnd", [("park", 25), ("mine", 28)])
def test_ninja_sabotage_supply_lines(gd, cfull, native_all, map_name, rnd):
    """Ninja x/4 Sabotage Supply Lines: the BloonSpawnedEvent task lives 15 s and gives every bloon spawned meanwhile
    the Sabotage status with Duration = the time remaining; every tick digest-equal, no Python tick."""
    ms = _tower_zoo(gd, "NinjaMonkey", 5, map_name, rnd)
    acts, n = _ability_actions(gd, ms, 700, 1400)
    kinds, m = _lockstep(gd, ms, 1400, actions=acts, python_ticks=n)
    assert "bloon_spawned_event" in kinds


def test_ninja_sabotage_import_mid_event(gd, cfull, native_all):
    """A state whose live BloonSpawnedEvent tasks were made by Python is imported, run natively and exported."""
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    ms = _tower_zoo(gd, "NinjaMonkey", 5, "park", 25)
    acts, _ = _ability_actions(gd, ms, 2000, 60)
    m = Match.from_state(clone_state(ms), gd)
    for at, p, a in acts:
        m.submit(p, [a], at_tick=m.tick + at)
    m.step(300)
    assert any(t.kind == "bloon_spawned_event" for s in m.state.sides for t in s.tasks.values())
    _lockstep(gd, m.state, 900, every=1)


def test_sub_remove_status_and_first_strike(gd, cfull, native_all):
    """Monkey Sub (RemoveStatusEffect: decamo / Regen strip, DamageSpread: First Strike) every tier, abilities."""
    ms = _tower_zoo(gd, "MonkeySub", 5, "park", 28)
    acts, n = _ability_actions(gd, ms, 500, 1200)
    _lockstep(gd, ms, 1200, actions=acts, python_ticks=n)


@pytest.mark.slow
@pytest.mark.parametrize("lo,seed", [(("NinjaMonkey", "SpikeFactory", "MonkeySub"), 7),
                                     (("MonkeyEngineer", "Bloonchipper", "BoomerangThrower"), 11),
                                     (("MortarTower", "GlueGunner", "TackTower"), 13)])
def test_package3_random_action_stream(gd, cfull, native_all, lo, seed):
    """A seeded random stream on both fields over 3000 ticks (placements, upgrades along compiling sequences up to
    tier 4, UseAbility, sales after 2200 ticks, sends), digest-equal every tick; only sale ticks may run on Python."""
    import random

    from bloonsim.fast import Rollout, static
    from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, UpgradeTower, UseAbility
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    from .test_aircraft_native import _spots

    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(lo), Loadout(lo)), seed=seed, max_round=40,
                              core="py"), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 500000.0
    m.step(30)
    r = Rollout(m.state, gd)
    rng = random.Random(seed)
    t0 = m.tick
    for p in (0, 1):
        for k, (x, y) in enumerate(_spots(gd, m, p, 6, lo[0])):
            a = PlaceTower(lo[k % 3], x, y)
            m.submit(p, [a], at_tick=t0 + 1 + 5 * k)
            r.submit(p, a, at_tick=t0 + 1 + 5 * k)
    for _ in range(60):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest()
    ids = {p: [(t.id, t.type_name) for t in m.state.sides[p].towers.values() if t.kind == "tower"] for p in (0, 1)}
    assert all(len(v) >= 3 for v in ids.values()), ids
    seqs = {tid: () for p in (0, 1) for tid, _ in ids[p]}
    typs = {tid: typ for p in (0, 1) for tid, typ in ids[p]}
    plan: dict[int, list] = {}
    for dt in range(3, 2900, 11):
        p = rng.randrange(2)
        tid, typ = rng.choice(ids[p])
        roll = rng.random()
        if roll < 0.4:
            s = seqs[tid] + (rng.randrange(2),)
            if max(s.count(0), s.count(1)) > 4 or min(s.count(0), s.count(1)) > 2:
                continue
            try:
                static.compile_spec(gd, typs[tid], s)
            except static.SpecUnsupported:
                continue
            seqs[tid] = s
            a = UpgradeTower(tid, s[-1])
        elif roll < 0.6:
            a = UseAbility(tid)
        elif roll < 0.64 and dt > 2200:
            a = SellTower(tid)
        else:
            a = SendBloons(rng.choice(["RedGroup1", "CeramicGroup1", "ZebraGroup1", "RainbowGroup1"]))
        plan.setdefault(dt, []).append((p, a))
    t0 = m.tick
    for dt, acts in sorted(plan.items()):
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    for _ in range(3000):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
    # Python ticks: only sales and what a sold tower leaves behind (a Spike Factory's spikes carry its GoneTower
    # for their statuses: refused by the support check until they expire)
    assert all((w.kind == "action" and "SellTower" in w.detail) or (w.kind == "task" and "removed tower" in w.detail)
               for w in r.fallback_counts), r.fallback_counts
    kinds = collections.Counter(type(x.action).__name__ for x in m.state.action_results if x.accepted)
    assert kinds["UpgradeTower"] >= 10, kinds


def every_sequence_check(gd, tower: str, ticks: int = 1200, every: int = 20, abilities: int = 0) -> int:
    """Every upgrade sequence of ``tower`` (six per field, rounds 18+ with sends and Bloon Boost) natively and
    digest-equal every ``every`` ticks (``abilities``: UseAbility on every ability slot that often). Returns the number
    of sequences run. Every sequence must compile."""
    import itertools

    from bloonsim.engine.paths import side_routes
    from bloonsim.fast import static
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    seqs = []
    for a, b in gd.towers[tower].legal_combos or [(0, 0)]:
        for pos in itertools.combinations(range(a + b), b):
            seqs.append(tuple(1 if i in pos else 0 for i in range(a + b)))
    for s in seqs:
        static.compile_spec(gd, tower, s)  # raises SpecUnsupported
    maps = ("park", "mine", "interchange", "the_rift", "hydro_dam")
    sends = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")
    for ci in range(0, len(seqs), 6):
        chunk, map_name, rnd = seqs[ci:ci + 6], maps[(ci // 6) % 5], 18 + (ci // 6) % 15
        cfg = MatchConfig(map_name=map_name, loadouts=(Loadout((tower,)),) * 2, seed=5, core="py")
        specs = []
        for side in cfg.map_sides:
            r = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
            r = r[min(r)]
            n = len(r.xs)
            out = []
            for k, seq in enumerate(chunk):
                j = int((k + 1) * (n - 1) / (len(chunk) + 1))
                j2 = min(j + 1, n - 1)
                dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
                norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
                off = 22.0 if k % 2 == 0 else -22.0
                out.append(TowerSpec(tower, min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0),
                                     min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0), seq))
            specs.append(tuple(out))
        ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
            PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i], power_elapsed={BLOON_BOOST: 1000.0})
            for i in (0, 1)), incoming_sends=(sends, sends), trust_positions=True), gd)
        acts = [(1, p, ActivatePower(BLOON_BOOST)) for p in (0, 1)]
        n_py = 0
        if abilities:
            more, n_py = _ability_actions(gd, ms, abilities, ticks)
            acts += more
        _lockstep(gd, ms, ticks, actions=acts, python_ticks=n_py, every=every)
    return len(seqs)


@pytest.mark.slow
@pytest.mark.parametrize("tower", ["DartlingGun", "TackTower", "MortarTower", "MonkeyVillage", "SuperMonkey",
                                   "BombTower", "SpikeFactory", "GlueGunner", "MonkeySub", "Bloonchipper",
                                   "BoomerangThrower", "NinjaMonkey"])
def test_package3_every_upgrade_sequence(gd, cfull, native_all, tower):
    """Every upgrade sequence of the towers package 3 completes (with package 1's statuses for the Mortar, package
    4's modifiers for the Village's 4/x Energy Beacon chains) compiles, runs natively and stays digest-equal;
    abilities every 400 ticks."""
    assert every_sequence_check(gd, tower, abilities=400) == 91


@pytest.mark.slow
@pytest.mark.parametrize("tower,period", [("DartlingGun", 700), ("TackTower", 1250), ("MortarTower", 700)])
@pytest.mark.parametrize("map_name,rnd", [("park", 25), ("mine", 28), ("interchange", 30)])
def test_package3_tower_zoo_long(gd, cfull, native_all, tower, period, map_name, rnd):
    ms = _tower_zoo(gd, tower, 5, map_name, rnd)
    acts, n = _ability_actions(gd, ms, period, 3600)
    _lockstep(gd, ms, 3600, actions=acts, python_ticks=n)


# ---------------------------------------------------------------------------------------------------------------
# [sim-cobra] the Cobra's player-level tasks (docs/simulator/NATIVE_GAPS_2026-10-22.md §4.2): BloonAdjustment,
# BoostReducer, PlayerDamage, TransferGame
# ---------------------------------------------------------------------------------------------------------------

_COBRA_LOADOUT = ("CobraMonkey", "NinjaMonkey", "SuperMonkey")


def _cobra_state(gd, towers: tuple, rnd: int = 21, layout: str = "cluster", sends: bool = False):
    from .zoos import Zoo, zoo_state

    z = Zoo(towers, 0, rnd, "park", loadout=_COBRA_LOADOUT, layout=layout, prelude=() if sends else ("no_sends",))
    return zoo_state(gd, z)


def test_cobra_bloon_adjustment_native(gd, cfull, native_all, monkeypatch):
    """Cobra 2/x BloonAdjustment: six per field (2/0, 2/1, 4/1 twice each: count 6, so the k = 5 branch draws twice)
    flag their towers once (MaxShots 1) and every natural spawn of the opponent's field runs apply_bloon_adjustments on
    the spawn counter and the round seed (camo, regrow, rank-ups); the sent waves are not adjusted. Digest-equal every
    tick, no Python tick; the reference's adjustment changed bloons (else the test tests nothing)."""
    from bloonsim.engine import spawning

    changed: collections.Counter = collections.Counter()
    orig = spawning.apply_bloon_adjustments

    def spy(counter, count, seed, bloon, camo, regrow):
        out = orig(counter, count, seed, bloon, camo, regrow)
        changed["calls" if count == 6 else f"count{count}"] += 1
        if out != (bloon, camo, regrow):
            changed["camo" if out[1] != camo else "regrow" if out[2] != regrow else "rank_up"] += 1
        return out

    monkeypatch.setattr(spawning, "apply_bloon_adjustments", spy)
    ms = _cobra_state(gd, ("CobraMonkey@2/0", "CobraMonkey@2/1", "CobraMonkey@4/1"), layout="route", sends=True)
    _, m = _lockstep(gd, ms, 900)
    assert all(t.flags.get("bloon_adjustment") == 1 for s in m.state.sides for t in s.towers.values()
               if t.type_name == "CobraMonkey")
    assert changed["calls"] > 50 and changed["camo"] and changed["regrow"] and changed["rank_up"], changed
    assert set(changed) <= {"calls", "camo", "regrow", "rank_up"}, changed  # count 6 from the first spawn on


def test_cobra_boost_reducer_tower_cooldown(gd, cfull, native_all):
    """Cobra 3/x BoostReducer Tower (Amount 5) on a 3/1 and a 4/0: the Tower Boost cooldown is 30 - 5 - 5 = 20 s
    (powers.cooldown_of, fs_match.cpp cooldown_of): from elapsed 0 the tracker stops just past 20 s and an
    ActivatePower at 21 s is accepted natively (30 s without the reducers); the Bloon Boost tracker runs on to 30."""
    from bloonsim.match.actions import ActivatePower

    ms = _cobra_state(gd, ("CobraMonkey@3/1", "CobraMonkey@4/0", "NinjaMonkey@2/2", "SuperMonkey@3/2"))
    for p in ms.players:
        for tr in p.powers:
            tr.elapsed = 0.0
    acts = [(1260, p, ActivatePower("TowerPower_Boost")) for p in (0, 1)]
    _, m = _lockstep(gd, ms, 1250)
    for p in m.state.players:
        el = {tr.power: tr.elapsed for tr in p.powers}
        assert 20.0 <= el["TowerPower_Boost"] < 20.02 and el["BloonPower_Boost"] > 20.5, el
    from bloonsim.match.snapshot import clone_state

    _, m = _lockstep(gd, clone_state(ms), 1300, actions=acts)
    res = [r for r in m.state.action_results if type(r.action).__name__ == "ActivatePower"]
    assert len(res) == 2 and all(r.accepted for r in res), res


def test_cobra_bloon_round_reducer_and_sale(gd, cfull, native_all):
    """Cobra 4/x BoostReducer BloonRound: send_unlock_reducers 1 once its slot fired (a send whose unlock round is the
    next round is accepted natively), 0 after the Cobra's sale (fs_subtowers.cpp; the same send is then send_locked).
    Digest-equal every tick, no Python tick."""
    from bloonsim.match import sends as S
    from bloonsim.match.actions import SellTower, SendBloons

    ms = _cobra_state(gd, ("CobraMonkey@4/1", "NinjaMonkey@2/2", "SuperMonkey@3/2"), rnd=12)
    for p in ms.players:
        p.cash = 1e6
    rnd = ms.sides[0].round.round
    early = next(d.name for d in gd.sends if S.unlock_round(gd, d) == rnd + 1 and S.unlock_round(gd, d, 1) == rnd)
    cobras = {p: next(t.id for t in ms.sides[p].towers.values() if t.type_name == "CobraMonkey") for p in (0, 1)}
    acts = [(30, p, SendBloons(early)) for p in (0, 1)] + [(60, p, SellTower(cobras[p])) for p in (0, 1)] + \
           [(90, p, SendBloons(early)) for p in (0, 1)]
    _, m = _lockstep(gd, ms, 120, actions=acts)
    assert [p.send_unlock_reducers for p in m.state.players] == [0, 0]
    res = [(r.tick - ms.tick, r.accepted, r.reason) for r in m.state.action_results
           if type(r.action).__name__ in ("SendBloons", "SellTower")]
    assert [x[1] for x in res] == [True, True, True, True, False, False], res
    assert {str(getattr(x[2], "value", x[2])) for x in res[4:]} == {"send_locked"}, res


def _events(m, kind: str) -> list:
    return [e for e in m.state.events.events if e.kind.value == kind]


@pytest.mark.parametrize("lives", [(140, 140), (2, 1)], ids=["plain", "min_health"])
def test_cobra_player_damage_native(gd, cfull, native_all, lives):
    """Cobra x/2 PlayerDamage (Amount 2, MinHealth 1, every 15 s from placement): with the opponent's lives as the
    owner knows them (synced_opponent_lives, else their lives) a = player_damage_amount (unsigned compares): a > 0 -> the
    lives crate for the owner (LivesRange (a, a), LimitHealth: sim-lives-native's give_lives) and the "player_damage"
    message, whose arrival a tick later takes player_damage_amount(victim lives) from the victim; a = 0 -> the cash
    crate, no message. ``min_health``: player 0 at 2 lives loses 1 (clamped to lives - MinHealth), player 1 at 1 life
    is not damaged (player 0's Cobra drops its 50-cash crate). Digest-equal every tick, no Python tick."""
    ms = _cobra_state(gd, ("CobraMonkey@0/2", "NinjaMonkey@2/2", "SuperMonkey@3/2"))
    for i, p in enumerate(ms.players):
        p.lives = lives[i]
        # plain: the owner's synced view of the opponent; min_health: none yet (the opponent's lives are read)
        p.synced_opponent_lives = lives[1 - i] if lives == (140, 140) else None
    _, m = _lockstep(gd, ms, 1000)
    lost = {(e.tick, e.player, e.data["amount"]) for e in _events(m, "lives_lost")}
    gained = [(e.tick, e.player, e.data["amount"]) for e in _events(m, "lives_gained")]
    fired = sorted({e.tick for e in _events(m, "collectable_spawned")})
    assert fired and fired[0] - ms.tick >= 899, fired  # StartsOnCooldown, CooldownTime 15
    if lives == (140, 140):
        assert {(t, p) for t, p, _ in lost} == {(fired[0] + 1, 0), (fired[0] + 1, 1)} and {a for *_, a in lost} == {2}
        assert sorted(p for _, p, a in gained if a == 2) == [0, 1], gained
        assert [p.lives for p in m.state.players] == [140, 140]
    else:
        assert lost == {(fired[0] + 1, 0, 1)}, lost  # player 1's crate: a = 2 - 1
        assert [(p, a) for _, p, a in gained] == [(1, 1)], gained
        assert [p.lives for p in m.state.players] == [1, 2]
        cash = [e for e in _events(m, "collected") if e.data.get("amount") == 50.0]
        assert len(cash) == 1, _events(m, "collected")  # player 0's Cobra: the cash crate (a = 0)


def test_cobra_bloon_boost_reducer_and_misdirection(gd, cfull, native_all, monkeypatch):
    """Cobra x/3 BoostReducer Bloon (Amount 10): Bloon Boost 30 -> 20 s, Tower Boost unchanged; Cobra x/4 Misdirection
    (UseAbility after its 15 s start cooldown): AreaOfEffect > TransferGame, each bloon flown to the other field and
    released at its path start (docs/simulator/ida/misdirection.md). Digest-equal every tick; the reference moved
    bloons both ways (else the test tests nothing)."""
    from bloonsim.engine.tasks import special
    from bloonsim.match.actions import UseAbility

    moved: collections.Counter = collections.Counter()
    orig = special._transfer_bloon

    def spy(ms_, gd_, ctx, task, src, row, dst):
        moved[(src.index, dst.index)] += 1
        return orig(ms_, gd_, ctx, task, src, row, dst)

    monkeypatch.setattr(special, "_transfer_bloon", spy)
    ms = _cobra_state(gd, ("CobraMonkey@1/3", "CobraMonkey@2/4", "NinjaMonkey@2/2", "SuperMonkey@3/2"))
    for p in ms.players:
        for tr in p.powers:
            tr.elapsed = 0.0
    cobra4 = {p: next(t.id for t in ms.sides[p].towers.values() if tuple(t.upgrade_seq).count(1) == 4) for p in (0, 1)}
    acts = [(905 + 60 * k, p, UseAbility(cobra4[p])) for k in range(3) for p in (0, 1)]
    _, m = _lockstep(gd, ms, 1300, actions=acts)
    for p in m.state.players:
        el = {tr.power: tr.elapsed for tr in p.powers}
        assert 10.0 <= el["BloonPower_Boost"] < 10.02 and el["TowerPower_Boost"] > 21.0, el  # two x/3: 30 - 20
    used = [r for r in m.state.action_results if type(r.action).__name__ == "UseAbility" and r.accepted]
    assert {r.player for r in used} == {0, 1}, m.state.action_results
    assert [e.data for e in _events(m, "unimplemented")] == []
    assert moved[(0, 1)] and moved[(1, 0)], moved


def test_cobra_zoo(gd, cfull, native_all):
    """The zoo ``cobra`` (tests/fast/zoos.py): every coupling at once, digests every 5 ticks for 900 ticks."""
    from .zoos import get_zoo, zoo_actions, zoo_state

    z = get_zoo(gd, "cobra")
    ms = zoo_state(gd, z)
    acts = [(at - ms.tick, sa.player, sa.action) for at, sa in zoo_actions(z, ms.tick, gd)]
    _lockstep(gd, ms, 900, actions=acts, every=5)


@pytest.mark.slow
def test_cobra_zoo_every_tick(gd, cfull, native_all):
    """The zoo ``cobra`` for its 1800 ticks, digests every tick: the adjusted spawns, the 20 s Tower / Bloon Boost
    cooldowns, send_unlock_reducers 1, the lives crates (10**6 -> 150 under LimitHealth) and the player_damage hits,
    the Misdirection report."""
    from .zoos import get_zoo, zoo_actions, zoo_state

    z = get_zoo(gd, "cobra")
    ms = zoo_state(gd, z)
    acts = [(at - ms.tick, sa.player, sa.action) for at, sa in zoo_actions(z, ms.tick, gd)]
    _, m = _lockstep(gd, ms, z.ticks, actions=acts)
    assert [p.send_unlock_reducers for p in m.state.players] == [1, 1]
    assert [p.lives for p in m.state.players] == [146, 146]
    used = [r.player for r in m.state.action_results if type(r.action).__name__ == "UseAbility" and r.accepted]
    assert sorted(used) == [0], m.state.action_results  # player 0 at +950 (player 1: no target in range)
    assert [e.data for e in _events(m, "unimplemented")] == []
    for p in m.state.players:
        el = {tr.power: tr.elapsed for tr in p.powers}
        assert 20.0 <= el["TowerPower_Boost"] < 20.02 and 20.0 <= el["BloonPower_Boost"] < 20.02, el
