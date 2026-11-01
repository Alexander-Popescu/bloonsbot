"""Wave 2 package 7: sub-towers, tower lifetimes and abilities in the C++ engine (bloonsim/cpp/full/fs_subtowers.cpp).

* CreateTower (subtowers.create_subtower): the sub-tower at the task point + the Effect / RandomFire direction, RNG 1,
  ``pending_add`` until the TOWERS loop ends (then the draw sort), UseParentTowerUpgradeLevel, TowerLifetime;
* RandomFire OnlyTargetPlacementLocations (the placement search through engine.placement.can_place);
* tower lifetimes (towers.tick_lifetime), removal with the parent (remove_tower's children), the round-start reseed of
  sub-towers as towers;
* tower-targeted abilities (Engineer Overclock: tap, pick, direct target) through the native UseAbility action.

Real data reaches CreateTower through a Ninja's Shadow Double (an inactive slot whose committed wind-up still fires:
the zoo prelude ``begin_shadow``). The Engineer's sentries and Overclock run on a patched GameData until package 3
(Effect with sub-tasks) lands: its SpawnTurret RandomFire fires the CreateTower directly (no Effect delay), both
engines read the same patched specs. Every test compares state digests with the Python reference and runs with
``Rollout(require_native=True)`` where nothing may fall back.
"""

from __future__ import annotations

import collections
import itertools

import pytest

from bloonsim.match.match import Match

PKG7 = frozenset({"NinjaMonkey", "MonkeyEngineer", "MonkeyEngineerSentry", "MonkeyEngineerSentryTier4"})
ENGINEER_LOADOUT = ("MonkeyEngineer", "DartMonkey", "MonkeyVillage")


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def subset(monkeypatch):
    """The native tower set plus the package-7 types, whatever the environment says."""
    from bloonsim import fast
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | PKG7)
    return bridge


def _census(ms, seen: collections.Counter, ids: set) -> None:
    for s in ms.sides:
        for t in s.towers.values():
            if t.kind == "subtower":
                if t.id not in ids:
                    ids.add(t.id)
                    seen["subtower:" + t.type_name] += 1
                if t.flags.get("pending_add"):
                    seen["pending"] += 1
                if t.upgrade_seq:
                    seen["parent_level"] += 1
        for t in s.towers.values():
            if t.flags.get("ability_target") is not None:
                seen["ability_target"] += 1
            for w in t.weapons:
                if w is not None and "target_screen" in w.private:
                    seen["screen:" + w.private["target_screen"]] += 1
            if any(m.source != "aura" and getattr(m, "level", 0) == 3 for m in t.modifiers):
                seen["overclocked"] += 1


def _lockstep(gd, ms, ticks: int, every: int, plan=None, require=True) -> tuple[collections.Counter, Match, object]:
    """Python Match and native Rollout from ``ms``; ``plan``: {tick offset: [(player, action)]} for both."""
    from bloonsim.fast import Rollout

    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd, require_native=require)
    assert r.is_native, r.fallback_reason
    t0 = m.tick
    for dt, acts in sorted((plan or {}).items()):
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    seen: collections.Counter = collections.Counter()
    ids: set = set()
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick
        _census(m.state, seen, ids)
    if require:
        assert r.python_ticks == 0
    return seen, m, r


def _zoo(gd, name, **over):
    from .zoos import get_zoo, zoo_state

    return zoo_state(gd, get_zoo(gd, name, **over))


# ---- real data: Ninja (Shadow Double) ------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["ninja", "ninja_mix"])
def test_ninja_zoo(gd, cfull, subset, name):
    """The wound-up Shadow Doubles fire natively in the first TOWERS phase: placement search, CreateTower, pending
    join and draw sort, the shadows shoot and expire after 10 s of round time (600 ticks, digests every 5)."""
    seen, m, _ = _lockstep(gd, _zoo(gd, name), 900, 5)
    assert seen["subtower:NinjaMonkey"] >= 8, seen
    assert not any(t.kind == "subtower" for s in m.state.sides for t in s.towers.values())  # expired


@pytest.mark.slow
@pytest.mark.parametrize("name,map_,rnd", [("ninja", None, None), ("ninja_mix", None, None), ("ninja", "the_rift", 30),
                                           ("ninja_mix", "hydro_dam", 22)])
def test_ninja_zoo_every_tick(gd, cfull, subset, name, map_, rnd):
    seen, _, _ = _lockstep(gd, _zoo(gd, name, map=map_, round=rnd), 3600, 1)
    assert seen["subtower:NinjaMonkey"] >= 8, seen


def _arm_shadows(gd, ms) -> int:
    """begin_shadow on a live state: every Ninja whose Shadow Double weapon is IDLE winds it up."""
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.engine.weapons import begin_firing

    n = 0
    for side in ms.sides:
        for t in side.towers.values():
            if t.type_name != "NinjaMonkey" or t.kind != "tower":
                continue
            rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
            ws, w = t.weapons[4], rt.weapons[4]
            if ws is not None and w is not None and ws.phase == WeaponPhase.IDLE and begin_firing(side, t, ws, w):
                n += 1
    return n


@pytest.mark.slow
def test_shadows_across_rounds_and_imports(gd, cfull, subset):
    """Shadow Doubles re-armed every 250 ticks over 6000 ticks (rounds end and start with shadows alive: their
    round-time lifetime pauses between rounds, the round-start reseed takes them as towers); each chunk is a fresh
    import of the Python state (pending_add, lifetimes, children lists), digest-equal every tick."""
    from bloonsim.fast import Rollout
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(_zoo(gd, "ninja", round=12), gd)
    armed = starts = 0
    alive_at_start = 0
    for _ in range(24):
        armed += _arm_shadows(gd, m.state)
        r = Rollout(clone_state(m.state), gd, require_native=True)
        for _ in range(250):
            rnd = m.state.round.current
            m.step(1)
            r.step(1)
            assert r.digest() == m.digest(), m.tick
            if m.state.round.current != rnd:
                starts += 1
                alive_at_start += sum(t.kind == "subtower" for s in m.state.sides for t in s.towers.values())
        assert r.python_ticks == 0
    assert armed >= 8 and starts >= 2 and alive_at_start, (armed, starts, alive_at_start)


def test_import_export_round_trip(gd, egd, cfull, subset):
    """A state holding sub-towers (lifetimes, children lists; pending_add of a sentry created in the TASKS phase)
    imports into the C++ engine and exports back unchanged (flags order, children lists, lifetime floats)."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import state_digest

    m = Match.from_state(_zoo(gd, "ninja"), gd)
    m.step(1)
    # (TASKS runs before TOWERS: a sentry created by a live RandomFire is pending in that tick's TOWERS loop only, so
    # no tick ends with pending_add set)
    me = Match.from_state(_eng_zoo(egd, ("MonkeyEngineer@2/0", "MonkeyEngineer@1/2", "DartMonkey@2/2")), egd)
    me.step(900)
    for mm, g in ((m, gd), (me, egd)):
        ms = mm.state
        assert any(t.kind == "subtower" for t in ms.sides[0].towers.values())
        sim = bridge.to_sim(ms, g)
        out = bridge.template_like(ms)
        bridge.export_into(sim, out)
        assert state_digest(out) == state_digest(ms)
        a = [(t.id, t.kind, list(t.flags), t.children, t.lifetime_left, t.round_lifetime_left)
             for t in out.sides[1].towers.values()]
        b = [(t.id, t.kind, list(t.flags), t.children, t.lifetime_left, t.round_lifetime_left)
             for t in ms.sides[1].towers.values()]
        assert a == b


def test_ninja_compile_verdicts(gd, cfull):
    """Ninja: CreateTower and the placement search compile (0/0 to 4/0, x/1 to x/3 with package 2's Target); [package
    3] x/4 Sabotage Supply Lines (BloonSpawnedEvent) too: every sequence."""
    from bloonsim.fast.static import SpecUnsupported, compile_spec

    def verdict(seq):
        try:
            compile_spec(gd, "NinjaMonkey", seq)
            return "ok"
        except SpecUnsupported as e:
            return str(e)

    assert all(verdict(s) == "ok" for s in [(), (0,), (0, 0, 0, 0), (1, 1, 1), (0, 0, 1, 1), (1, 1, 1, 0, 0)])
    assert all(verdict(s) == "ok" for s in [(1, 1, 1, 1), (0, 0, 1, 1, 1, 1), (1, 1, 1, 1, 0, 0)])


# ---- patched data: Engineer sentries and Overclock -------------------------------------------------------------

def _all_seqs(gd, tower: str) -> list[tuple[int, ...]]:
    out = []
    for a, b in gd.towers[tower].legal_combos or [(0, 0)]:
        for pos in itertools.combinations(range(a + b), b):
            out.append(tuple(1 if i in pos else 0 for i in range(a + b)))
    return out


def engineer_gd(gd):
    """GameData whose Engineer SpawnTurret RandomFires fire their CreateTower directly (the Effect with sub-tasks of
    package 3 dropped: no 0.45 s delay, no Effect direction)."""
    import copy
    import dataclasses

    from bloonsim.data.upgrades import ResolutionPolicy
    from bloonsim.unknowns import UnknownsConfig

    def weapon(w):
        tasks = []
        for t in w.tasks:
            kids = tuple(c.children[0] if c.type == "Effect" and c.children else c for c in t.children)
            # the Effect's delay becomes a RandomFire wait: the CreateTower then runs in the TASKS phase (a live
            # "randomfire"), so the sentry is still pending in that tick's TOWERS loop (skipped, then joined)
            tasks.append(dataclasses.replace(t, children=kids, params={**t.params, "WaitTimeRange": [0.3, 0.6]}))
        return dataclasses.replace(w, tasks=tuple(tasks))

    g = copy.copy(gd)
    g._resolved = dict(gd._resolved)
    for seq in _all_seqs(gd, "MonkeyEngineer"):
        for pol in {ResolutionPolicy(), ResolutionPolicy.from_unknowns(UnknownsConfig())}:
            rt = gd.resolved("MonkeyEngineer", seq, pol)
            ws = list(rt.weapons)
            if ws and ws[0] is not None:
                ws[0] = weapon(ws[0])
            g._resolved[(("MonkeyEngineer", seq), pol)] = dataclasses.replace(rt, weapons=tuple(ws))
    return g


@pytest.fixture(scope="module")
def egd(gd):
    return engineer_gd(gd)


def _eng_zoo(g, towers, rnd=26, map_="park"):
    from .zoos import Zoo, zoo_state

    return zoo_state(g, Zoo(towers, 0, rnd, map_, loadout=ENGINEER_LOADOUT))


def test_engineer_compiles_on_patched_data(gd, egd, cfull):
    from bloonsim.fast.static import compile_spec

    # [package 3] Effect with sub-tasks and TrapBloon compile on the real data; [C8-4] so does the 4/x Bloon Trap's
    # cash pickup (RBEProjectile > Collectable, MoneyRange = rbe_cur)
    for seq in [(), (0,), (0, 0, 0), (1, 1, 1, 1), (0, 0, 0, 1, 1), (0, 0, 0, 0), (0, 0, 0, 0, 1, 1)]:
        compile_spec(gd, "MonkeyEngineer", seq)
    for seq in [(), (0,), (0, 0, 1, 1), (1, 1, 1, 1), (0, 1, 1, 1, 1)]:
        compile_spec(egd, "MonkeyEngineer", seq)


def test_engineer_sentries(egd, cfull, subset):
    """Sentries (UseParentTowerUpgradeLevel: the parent's tiers, CanBeOverlapped draw sort first), TowerLifetime 25 s,
    the RNG-1 sub-towers firing, reseeded at the next round start; digests every 5 ticks."""
    ms = _eng_zoo(egd, ("MonkeyEngineer@2/0", "MonkeyEngineer@1/2", "DartMonkey@2/2", "MonkeyEngineer@2/4"))
    seen, m, _ = _lockstep(egd, ms, 2400, 5)
    assert seen["subtower:MonkeyEngineerSentry"] >= 6 and seen["parent_level"], seen


def test_engineer_sentries_real_data(gd, cfull, subset):
    """[package 3] The real Engineer: SpawnTurret's Effect with sub-tasks (the 0.45 s animation, then CreateTower with
    the Effect direction), 3/x foam (Effect with sub-tasks > RandomFire path search), Overclock (x/4); digests every
    5 ticks, no Python tick."""
    ms = _eng_zoo(gd, ("MonkeyEngineer@2/0", "MonkeyEngineer@3/2", "DartMonkey@2/2", "MonkeyEngineer@2/4"))
    seen, m, _ = _lockstep(gd, ms, 2400, 5)
    assert seen["subtower:MonkeyEngineerSentry"] >= 6 and seen["parent_level"], seen


@pytest.mark.slow
@pytest.mark.parametrize("map_,rnd", [("park", 26), ("mine", 29), ("interchange", 15)])
def test_engineer_sentries_real_data_every_tick(gd, cfull, subset, map_, rnd):
    ms = _eng_zoo(gd, ("MonkeyEngineer@3/2", "MonkeyEngineer@1/0", "MonkeyVillage@2/2", "MonkeyEngineer@2/4"),
                  rnd, map_)
    seen, _, _ = _lockstep(gd, ms, 4800, 1)
    assert seen["subtower:MonkeyEngineerSentry"] >= 6, seen


@pytest.mark.slow
@pytest.mark.parametrize("map_,rnd", [("park", 26), ("mine", 29), ("interchange", 15)])
def test_engineer_sentries_every_tick(egd, cfull, subset, map_, rnd):
    ms = _eng_zoo(egd, ("MonkeyEngineer@2/2", "MonkeyEngineer@1/0", "MonkeyVillage@2/2", "MonkeyEngineer@2/4"),
                  rnd, map_)
    seen, _, _ = _lockstep(egd, ms, 4800, 1)
    assert seen["subtower:MonkeyEngineerSentry"] >= 6, seen


def _towers(ms, p, typ, seq=None):
    return [t.id for t in ms.sides[p].towers.values()
            if t.type_name == typ and t.kind == "tower" and (seq is None or tuple(t.upgrade_seq) == seq)]


def test_overclock_tap_pick_and_target(egd, cfull, subset):
    """Overclock (Engineer x/4) through the native UseAbility: the tap (no target) fires the weapon, opens the screen
    on the next tick (target_screen tap -> open, IDLE), the pick fires the modifiers with count_shot=False at the
    picked tower and enters COOLDOWN; a direct use with a target waits in flags["ability_target"] for the Fire; the
    Python rejections (no target on the open screen is a new tap, an opponent's tower, not ready, no ability)."""
    from bloonsim.match.actions import UseAbility

    ms = _eng_zoo(egd, ("MonkeyEngineer@2/4", "DartMonkey@2/2", "MonkeyEngineer@1/4", "MonkeyVillage@2/2"))
    e0 = _towers(ms, 0, "MonkeyEngineer")
    e1 = _towers(ms, 1, "MonkeyEngineer")
    d0 = _towers(ms, 0, "DartMonkey")
    v1 = _towers(ms, 1, "MonkeyVillage")
    d1 = _towers(ms, 1, "DartMonkey")
    plan = {
        2: [(0, UseAbility(e0[0])), (1, UseAbility(e1[0], target_tower_id=d0[0]))],  # tap / opponent's tower
        3: [(0, UseAbility(e0[0], target_tower_id=d0[0]))],  # the screen is not open yet: cooldown -> not ready
        6: [(0, UseAbility(e0[0], target_tower_id=d0[1])), (1, UseAbility(e1[0], target_tower_id=v1[0]))],
        8: [(0, UseAbility(e0[0], target_tower_id=d0[1])), (0, UseAbility(d0[0])),  # cooldown; Dart 2/2: none
            (1, UseAbility(e1[1], target_tower_id=d1[0]))],
        40: [(0, UseAbility(e0[1])), (1, UseAbility(e1[1]))],
        42: [(0, UseAbility(e0[1], target_tower_id=e0[1])), (1, UseAbility(e1[1], target_tower_id=d1[0]))],
    }
    n0 = len(ms.action_results)
    seen, m, _ = _lockstep(egd, ms, 600, 1, plan)
    got = [(a.tick - ms.tick, type(a.action).__name__, a.accepted, a.reason.value if a.reason else None)
           for a in m.state.action_results[n0:]]
    acc = [g for g in got if g[2]]
    assert len(acc) >= 6, got
    reasons = {g[3] for g in got if not g[2]}
    assert {"invalid_argument", "ability_not_ready", "no_ability"} <= reasons, got
    assert seen["screen:open"] and seen["overclocked"], seen


@pytest.mark.slow
def test_overclock_between_rounds_and_sentry_target(egd, cfull, subset):
    """A direct Overclock on a sentry (a sub-tower is a valid target) and a tap / pick on the other field, then 2400
    ticks every tick (the 60 s modifiers end, the sentry expires with the modifier on it). (CRoundManager+0x40 is never
    cleared after round 1 in a match, so the manual weapons' between-rounds freeze is not reachable here.)"""
    from bloonsim.match.actions import UseAbility

    ms = _eng_zoo(egd, ("MonkeyEngineer@2/4", "DartMonkey@2/2", "MonkeyEngineer@2/4", "MonkeyVillage@2/2"), rnd=8)
    m = Match.from_state(ms, egd)
    while not any(t.kind == "subtower" for t in m.state.sides[0].towers.values()):
        m.step(10)
    e0 = _towers(m.state, 0, "MonkeyEngineer")
    sentry = next(t.id for t in m.state.sides[0].towers.values() if t.kind == "subtower")
    e1 = _towers(m.state, 1, "MonkeyEngineer")
    d1 = _towers(m.state, 1, "DartMonkey")
    plan = {1: [(0, UseAbility(e0[0], target_tower_id=sentry)), (1, UseAbility(e1[1]))],
            4: [(1, UseAbility(e1[1], target_tower_id=d1[0]))]}
    seen, m, _ = _lockstep(egd, m.state, 2400, 1, plan)
    assert seen["overclocked"] and seen["screen:open"], seen
    assert sentry not in m.state.sides[0].towers  # expired (TowerLifetime 25 s)


@pytest.mark.slow
def test_random_action_stream(egd, cfull, subset):
    """A seeded random stream on both fields over 3000 ticks (Engineer / Ninja placements, upgrades inside the
    compiling tiers, Overclock taps / picks / direct targets, sales, sends), digest-equal every tick. Sales of a tower
    whose spec holds a RandomFire run their tick on Python (a pending RandomFire keeps the removed tower: package 3)."""
    import random

    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, UpgradeTower, UseAbility
    from bloonsim.match.config import Loadout, MatchConfig

    from .test_aircraft_native import _spots

    lo = ("MonkeyEngineer", "NinjaMonkey", "DartMonkey")
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(lo), Loadout(lo)), seed=17, max_round=40, core="py"),
                  egd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 200000.0
    m.step(30)
    r = Rollout(m.state, egd)
    rng = random.Random(7)
    spots = {p: _spots(egd, m, p, 6, "MonkeyEngineer") for p in (0, 1)}
    t0 = m.tick
    plan: dict[int, list] = {}
    for p in (0, 1):
        for k, (x, y) in enumerate(spots[p]):
            plan.setdefault(1 + 5 * k, []).append((p, PlaceTower(lo[k % 3], x, y)))
    for dt, acts in sorted(plan.items()):
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    for _ in range(60):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest()
    ids = {p: [(t.id, t.type_name) for t in m.state.sides[p].towers.values() if t.kind == "tower"] for p in (0, 1)}
    seqs = {tid: [] for p in (0, 1) for tid, _ in ids[p]}
    typs = {tid: typ for p in (0, 1) for tid, typ in ids[p]}
    plan = {}
    for p in (0, 1):  # every Engineer to x/4 first (Overclock), the random stream adds path-1 tiers
        for tid, typ in ids[p]:
            if typ == "MonkeyEngineer":
                for k in range(4):
                    plan.setdefault(1 + k, []).append((p, UpgradeTower(tid, 1)))
                seqs[tid] = [1, 1, 1, 1]
    for dt in range(5, 2900, 13):
        p = rng.randrange(2)
        tid, typ = rng.choice(ids[p])
        roll = rng.random()
        if roll < 0.3:
            path = rng.randrange(2)
            s = seqs[tid] + [path]
            a1, a2 = s.count(0), s.count(1)
            # patched Engineer: 3/x foam needs Effect with sub-tasks (package 3); Ninja x/4: BloonSpawnedEvent
            lim = (2, 4) if typ == "MonkeyEngineer" else ((4, 0) if a2 == 0 else (2, 3))
            if typ == "NinjaMonkey" and a2 and a1 > 2:
                continue
            if a1 > lim[0] or a2 > lim[1] or min(a1, a2) > 2:
                continue
            seqs[tid] = s
            a = UpgradeTower(tid, path)
        elif roll < 0.6 and typ == "MonkeyEngineer":
            others = [t for t, _ in ids[p]]
            a = rng.choice([UseAbility(tid), UseAbility(tid, target_tower_id=rng.choice(others))])
        elif roll < 0.65 and dt > 2200:
            a = SellTower(tid)
        else:
            a = SendBloons(rng.choice(["RedGroup1", "BlueGroup1", "GreenGroup1"]))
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
    sells = sum(isinstance(a, SellTower) for acts in plan.values() for _, a in acts)
    # a sale tick, then the sold Engineer's pending RandomFire (user_tower, at most its 0.6 s wait); the orphan sentry
    # it builds is native (gated by its own type)
    assert r.python_ticks <= 40 * sells, r.fallback_counts
    assert all((w.kind == "action" and "SellTower" in w) or (w.kind == "task" and "randomfire" in w)
               for w in r.fallback_counts), r.fallback_counts
    kinds = collections.Counter(type(x.action).__name__ for x in m.state.action_results if x.accepted)
    assert kinds["UseAbility"] >= 3 and kinds["UpgradeTower"] >= 5, kinds


# ---- every compiling sequence ----------------------------------------------------------------------------------

def compiling_sequences(g, tower: str) -> list[tuple[int, ...]]:
    from bloonsim.fast import static

    out = []
    for s in _all_seqs(g, tower):
        try:
            static.compile_spec(g, tower, s)
        except static.SpecUnsupported:
            continue
        out.append(s)
    return out


@pytest.mark.slow
@pytest.mark.parametrize("tower", ["NinjaMonkey", "MonkeyEngineer", "MonkeyEngineer:real"])
def test_native_every_upgrade_sequence(gd, egd, cfull, subset, tower):
    """Every compiling sequence of Ninja (real data, Shadow Doubles wound up) / Engineer (patched data, and [package
    3] the real data: Effect with sub-tasks, TrapBloon): six per field, five maps, 1200 ticks, digests every 5; no
    Python tick."""
    from bloonsim.fast import Rollout

    from .test_aircraft_native import sweep_chunk_state
    from .zoos import _begin_abilities

    real = tower.endswith(":real")
    tower = tower.split(":")[0]
    g = gd if tower == "NinjaMonkey" or real else egd
    ok = compiling_sequences(g, tower)
    # Ninja 91 / 91 ([package 3] x/4: BloonSpawnedEvent), patched Engineer 55 / 91 (3/x foam: Effect with sub-tasks),
    # real Engineer 91 / 91 ([C8-4] 4/x: the Bloon Trap's RBEProjectile > Collectable native)
    want = {"NinjaMonkey": 91, "MonkeyEngineer": 91 if real else 55}[tower]
    assert len(ok) >= want, len(ok)
    maps = ("park", "mine", "interchange", "the_rift", "hydro_dam")
    for ci in range(0, len(ok), 6):
        k = ci // 6
        chunk = ok[ci:ci + 6]
        ms = sweep_chunk_state(g, tower, chunk, maps[k % 5], 18 + k % 15, ())
        if tower == "NinjaMonkey":
            _begin_abilities(g, ms, inactive=True)
        m = Match.from_state(ms, g)
        ro = Rollout(m.state, g, require_native=True)
        for _ in range(240):
            m.step(5)
            ro.step(5)
            assert ro.digest() == m.digest(), (tower, chunk, m.tick)
        assert ro.python_ticks == 0


@pytest.mark.slow
def test_every_ability_through_native_use_ability(gd, egd, cfull, subset):
    """Every native tower type's compiling sequences with a ManuallyFired slot (Engineer on the patched data): six per
    field, UseAbility (first slot, and each ability slot explicitly) at several ticks, 2000 ticks, digests every 5;
    the action is applied natively (no Python tick)."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.actions import UseAbility

    from .test_aircraft_native import sweep_chunk_state

    used = collections.Counter()
    for tower in sorted(bridge.NATIVE_TOWER_TYPES | PKG7):
        if tower not in gd.towers or not gd.towers[tower].legal_combos or "Sentry" in tower:
            continue
        g = egd if tower == "MonkeyEngineer" else gd
        seqs = [s for s in compiling_sequences(g, tower)
                if any(w is not None and w.params.get("ManuallyFired") for w in g.resolved(tower, s).weapons)]
        seqs = sorted(seqs, key=lambda s: (-len(s), s))[:6]
        if not seqs:
            continue
        ms = sweep_chunk_state(g, tower, seqs, "park", 24, ())
        m = Match.from_state(ms, g)
        ro = Rollout(m.state, g, require_native=True)
        assert ro.is_native, (tower, ro.fallback_reason)
        acts = []
        for p, side in enumerate(ms.sides):
            for t in side.towers.values():
                if t.kind != "tower":
                    continue
                slots = [i for i, w in enumerate(g.resolved(t.type_name, tuple(t.upgrade_seq)).weapons)
                         if w is not None and w.params.get("ManuallyFired")]
                for dt in (2, 300, 1300):
                    acts.append((dt, p, UseAbility(t.id)))
                for sl in slots:
                    acts.append((700, p, UseAbility(t.id, slot=sl)))
        t0 = m.tick
        for dt, p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            ro.submit(p, a, at_tick=t0 + dt)
        n0 = len(m.state.action_results)
        for _ in range(400):
            m.step(5)
            ro.step(5)
            assert ro.digest() == m.digest(), (tower, seqs, m.tick)
        assert ro.python_ticks == 0, (tower, ro.fallback_counts)
        used[tower] = sum(r.accepted for r in m.state.action_results[n0:])
    assert sum(used.values()) >= 20 and used["MonkeyEngineer"] and used["DartMonkey"], used


def test_sentry_targeting_accepted_other_commands_refused(gd, cfull, subset):
    """[sentry-target] SetTargeting on an Engineer sentry (kind ``subtower``) is accepted and applied by both engines
    (the game accepts it: the 137 recorded event 23s on sentry ids, ``pro_replay_fidelity_2026-10-31.md``), with the
    same mode validation (a sentry has the four basic modes); an upgrade, a sale, an ability, an aim point and a tower
    command on the sentry stay ``no_such_tower``; the opponent's sentry is ``not_owner``. Digest-equal every tick."""
    from bloonsim.match.actions import SellTower, SetAimPoint, SetTargeting, TowerCommand, UpgradeTower, UseAbility
    from bloonsim.match.match import allowed_target_modes

    ms = _eng_zoo(gd, ("MonkeyEngineer@2/0", "DartMonkey@2/2", "MonkeyEngineer@2/0", "DartMonkey@2/2"))
    m = Match.from_state(ms, gd)
    while not all(any(t.kind == "subtower" for t in s.towers.values()) for s in m.state.sides):
        m.step(10)
        assert m.tick < ms.tick + 3000
    s0 = next(t for t in m.state.sides[0].towers.values() if t.kind == "subtower")
    s1 = next(t.id for t in m.state.sides[1].towers.values() if t.kind == "subtower")
    assert s0.type_name.startswith("MonkeyEngineerSentry") and s0.targeting == "First"
    assert set(allowed_target_modes(m.state, gd, s0)) == {"First", "Last", "Close", "Strong"}
    sid = s0.id
    plan = {1: [(0, SetTargeting(sid, "Strong")), (0, SetTargeting(sid, "Submerged")),
                (0, SellTower(sid)), (0, UseAbility(sid)), (0, SetAimPoint(sid, 50.0, 50.0)),
                (0, TowerCommand(sid, "flight_path", (1,))), (0, SetTargeting(s1, "Last")),
                (1, SetTargeting(s1, "Close"))]}
    n0 = len(m.state.action_results)
    start = m.state
    _, m, r = _lockstep(gd, start, 60, 1, plan)  # strict: no Python tick
    got = [(type(a.action).__name__, a.accepted, a.reason.value if a.reason else None)
           for a in m.state.action_results[n0:]]
    assert got == [("SetTargeting", True, None), ("SetTargeting", False, "invalid_target_mode"),
                   ("SellTower", False, "no_such_tower"),
                   ("UseAbility", False, "no_such_tower"), ("SetAimPoint", False, "no_such_tower"),
                   ("TowerCommand", False, "no_such_tower"), ("SetTargeting", False, "not_owner"),
                   ("SetTargeting", True, None)], got
    assert m.state.sides[0].towers[sid].targeting == "Strong" and m.state.sides[1].towers[s1].targeting == "Close"
    assert r.state.sides[0].towers[sid].targeting == "Strong" and r.state.action_results == m.state.action_results
    # an upgrade on the sentry: still refused (the bridge runs that tick on Python: the sentry's upgraded spec is not
    # compiled), both engines digest-equal
    n1 = len(m.state.action_results)
    _, m2, _ = _lockstep(gd, m.state, 10, 1, {1: [(0, UpgradeTower(sid, 0))]}, require=False)
    assert [(a.accepted, a.reason.value) for a in m2.state.action_results[n1:]] == [(False, "no_such_tower")]


def test_default_native_set():
    from bloonsim.fast import bridge, static

    assert "NinjaMonkey" in static.PACKAGE7_TOWER_TYPES <= bridge.NATIVE_TOWER_TYPES
    assert PKG7 <= bridge.NATIVE_TOWER_TYPES  # [package 3] the Engineer and its sentries joined
    assert {"MortarTower", "SpikeFactory", "GlueGunner"} <= static.PACKAGE3_TOWER_TYPES <= bridge.NATIVE_TOWER_TYPES
