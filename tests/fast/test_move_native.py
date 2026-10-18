"""Wave 2 package 2: the non-Forward projectile movements in the full-tick C++ engine (``fs_projectiles.cpp``):
Target (homing, ``SideState.homing`` and the bloon events), GoToTarget, MotionCurve, RotateAroundTower,
ReturnToSender (+ the Harpoon task and the Bloonchipper's ``UseBloonStore``), RBEProjectile.  [perf]

Every test runs the same state on the Python reference and natively (``Rollout(require_native=True)``: a Python tick
raises) and compares state digests. The movement each test is about must really occur in the Python run (checked).
RotateAroundTower (Boomerang 4/x needs RestoreAmmo) and RBEProjectile (Engineer 4/x, Shield power) have no natively
compiling user yet: their specs are compiled and refused per tower elsewhere.
"""

from __future__ import annotations

import collections

import pytest

from bloonsim.match.match import Match

from .helpers import BLOON_BOOST

MOVE_TOWERS = frozenset({"BoomerangThrower", "MonkeySub", "Bloonchipper", "MonkeyApprentice"})


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def move_native(monkeypatch):
    """The native tower set plus the package-2 towers, whatever the environment says."""
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | MOVE_TOWERS)
    return bridge


def _census(ms, seen: collections.Counter, ids: set) -> None:
    for s in ms.sides:
        if s.homing:
            seen["homing"] += 1
        for t in list(s.tasks.values()) + list(s.pending_tasks):
            if getattr(t, "kind", None) != "projectile":
                continue
            mv = t.private.get("mv") or {}
            if t.id not in ids:
                ids.add(t.id)
                seen[mv.get("type")] += 1
            if mv.get("carried") is not None:
                seen["carried"] += 1
            if mv.get("travelled") == -1.0:
                seen["spotter"] += 1
        for tw in s.towers.values():
            if any(w is not None and w.private.get("bloon_store") for w in tw.weapons):
                seen["store"] += 1


def _lockstep(gd, ms, ticks: int, every: int, acts=None) -> collections.Counter:
    """Python Match and native Rollout from ``ms``; digests every ``every`` ticks; ``acts(python match) -> [(p,
    action)]`` submitted to both before each chunk."""
    from bloonsim.fast import Rollout

    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd, require_native=True)
    assert r.is_native, r.fallback_reason
    seen: collections.Counter = collections.Counter()
    ids: set = set()
    _census(m.state, seen, ids)
    for _ in range(ticks // every):
        for p, a in (acts(m) if acts else ()):
            m.submit(p, [a])
            r.submit(p, a)
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick
        _census(m.state, seen, ids)
    assert r.python_ticks == 0
    return seen


def _zoo(gd, name, **over):
    from .zoos import get_zoo, zoo_state

    return zoo_state(gd, get_zoo(gd, name, **over))


FAST_ZOOS = [
    ("tower:BoomerangThrower", 4, 25, "park", ("MotionCurve", "GoToTarget")),
    ("tower:MonkeySub", 2, 25, "park", ("Target", "homing")),
    ("tower:Bloonchipper", 2, 25, "park", ("ReturnToSender", "carried", "store")),
]


@pytest.mark.parametrize("name,tiers,rnd,map_name,expect", FAST_ZOOS)
def test_move_zoo(gd, cfull, move_native, name, tiers, rnd, map_name, expect):
    seen = _lockstep(gd, _zoo(gd, name, tiers=tiers, round=rnd, map=map_name), 600, 10)
    assert all(seen[k] for k in expect), seen


LONG_ZOOS = [
    ("boomer_glaive", None, None, None, ("MotionCurve", "GoToTarget")),
    ("sub_chipper", None, None, None, ("Target", "homing", "ReturnToSender", "carried", "store")),
    ("tower:BoomerangThrower", 4, 28, "mine", ("MotionCurve", "GoToTarget")),
    ("tower:BoomerangThrower", 3, 26, "interchange", ("MotionCurve",)),  # 2/1, 1/2
    ("tower:MonkeySub", 3, 28, "mine", ("Target", "homing")),
    ("tower:MonkeySub", 3, 26, "interchange", ("Target", "homing")),
    ("tower:Bloonchipper", 4, 28, "mine", ("ReturnToSender", "store")),
    ("tower:Bloonchipper", 4, 26, "interchange", ("ReturnToSender", "store")),
    ("air_target", None, None, None, ("Target", "homing")),  # aircraft-fired Target projectiles (package 6)
]


@pytest.mark.slow
@pytest.mark.parametrize("name,tiers,rnd,map_name,expect", LONG_ZOOS)
def test_move_zoo_long(gd, cfull, move_native, name, tiers, rnd, map_name, expect):
    """Digest-equal every tick for 3600 ticks (round ends / starts, reseeds, store stalls included)."""
    seen = _lockstep(gd, _zoo(gd, name, tiers=tiers, round=rnd, map=map_name), 3600, 1)
    assert all(seen[k] for k in expect), seen


def test_harpoon_takes_moabs(gd, cfull, move_native):
    """Buccaneer x/4 MOAB Takedown (Harpoon task, ReturnToSender without StartOnTarget, CHarpoon::OnCutOffEnd firing
    every sub-task at the carried MOAB): UseAbility on both engines when a MOAB-class bloon is within 100 px."""
    from bloonsim.match.actions import UseAbility

    from .zoos import Zoo, zoo_state

    z = Zoo(("MonkeyBuccaneer@2/4", "MonkeyBuccaneer@0/4", "DartMonkey"), 2, 30, "park",
            loadout=("MonkeyBuccaneer", "DartMonkey", "TackTower"))
    ms = zoo_state(gd, z)
    x4 = [(p, t.id) for p, s in enumerate(ms.sides) for t in s.towers.values()
          if t.type_name == "MonkeyBuccaneer" and tuple(t.upgrade_seq).count(1) == 4]
    assert x4
    moab = [i for i, n in enumerate(gd.bloon_order) if gd.bloons[n].is_moab_class]
    used: set = set()

    def acts(m):
        out = []
        for p, tid in x4:
            s, t = m.state.sides[p], m.state.sides[p].towers[tid]
            b = s.bloons
            near = any(b.alive[j] and int(b.type_idx[j]) in moab and (float(b.x[j]) - t.x) ** 2
                       + (float(b.y[j]) - t.y) ** 2 < 100.0 ** 2 for j in range(b.n))
            if near and tid not in used:
                used.add(tid)
                out.append((p, UseAbility(tid)))
        return out

    seen = _lockstep(gd, ms, 3600, 5, acts=acts)
    assert used and seen["ReturnToSender"] and seen["carried"], (used, seen)


def test_sub_spotter_cutoff(gd, cfull, move_native):
    """Sub 2/2 (CanSpotFromOtherTowers + ActivateCutOffFromSpotter) placed out of range of the track, Dart Monkeys on
    it: shots fired through a spotter carry travelled = -1, the spotter position and its draw range squared."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    from .zoos import SENDS

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("MonkeySub", "DartMonkey")),) * 2, seed=5, core="py")
    specs = []
    for side in cfg.map_sides:
        r = side_routes(gd, "park", side, UnknownsConfig().link_flag_underground_bit)
        r = r[min(r)]
        n = len(r.xs)
        out = []
        for k in range(4):
            j = int((k + 1) * (n - 1) / 5)
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            for off, (name, seq) in ((22.0, ("DartMonkey", (0, 1))), (95.0, ("MonkeySub", (0, 0, 1, 1)))):
                sgn = 1.0 if k % 2 == 0 else -1.0
                x = min(max(float(r.xs[j]) - dy / norm * off * sgn, 5.0), 235.0)
                y = min(max(float(r.ys[j]) + dx / norm * off * sgn, 5.0), 315.0)
                out.append(TowerSpec(name, x, y, seq))
        specs.append(tuple(out))
    ms = build_state(Scenario(config=cfg, round=24, time_into_round=0.0, players=tuple(
        PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i], power_elapsed={BLOON_BOOST: 1000.0})
        for i in (0, 1)), incoming_sends=(SENDS, SENDS), trust_positions=True), gd)
    seen = _lockstep(gd, ms, 2400, 5)
    assert seen["Target"] and seen["spotter"], seen


@pytest.mark.parametrize("name", ["boomer_glaive", "sub_chipper"])
def test_import_export_mid_flight(gd, cfull, move_native, name):
    """A Python state with live Target / GoToTarget / MotionCurve / ReturnToSender projectiles, homing observers and
    bloon stores imports into the C++ engine (private["mv"] -> MvState) and exports back unchanged; then both engines
    continue digest-equal."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    m = Match.from_state(_zoo(gd, name), gd)
    kinds = ("GoToTarget", "MotionCurve") if name == "boomer_glaive" else ("Target", "homing", "ReturnToSender")
    for _ in range(600):  # hand over at the first tick where every kind is live
        m.step(3)
        seen: collections.Counter = collections.Counter()
        _census(m.state, seen, set())
        if all(seen[k] for k in kinds):
            break
    assert all(seen[k] for k in kinds), seen
    ms = clone_state(m.state)
    sim = bridge.to_sim(ms, gd)
    bridge.export_into(sim, ms)
    assert state_digest(ms) == state_digest(m.state)
    r = Rollout(m.state, gd, require_native=True)
    for _ in range(40):
        m.step(10)
        r.step(10)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0


def _patched_gd(gd, tower: str, seqs, patch):
    """A shallow copy of ``gd`` whose resolved towers ``(tower, seq)`` are replaced by ``patch(ResolvedTower)`` (both
    engines read every spec through ``GameData.resolved``; the copy gets its own C++ Data and spec memo)."""
    import copy

    from bloonsim.data.upgrades import ResolutionPolicy
    from bloonsim.unknowns import UnknownsConfig

    g = copy.copy(gd)
    g._resolved = dict(gd._resolved)
    for seq in seqs:
        for pol in {ResolutionPolicy(), ResolutionPolicy.from_unknowns(UnknownsConfig())}:
            g._resolved[((tower, tuple(seq)), pol)] = patch(gd.resolved(tower, tuple(seq), pol))
    return g


def _replace_tasks(rt, slot, fn):
    import dataclasses

    ws = list(rt.weapons)
    ws[slot] = fn(ws[slot])
    return dataclasses.replace(rt, weapons=tuple(ws))


@pytest.mark.slow
def test_rotate_around_tower_patched_spec(gd, cfull, move_native):
    """RotateAroundTower (Glaive Lord orbit, Boomerang 4/x) with the slot's RestoreAmmo terminate child replaced by
    a cosmetic Effect and TotalAmmo dropped (package 3 ports RestoreAmmo): orbit spawn on the world grid with prev =
    the launch point, Speed * dt per tick, TerminateOnCompletedRevolution, collisions along the orbit."""
    import dataclasses

    from bloonsim.data.towers import TaskSpec

    from .zoos import Zoo, zoo_state

    def weapon(w):
        tasks = tuple(dataclasses.replace(t, children=tuple(TaskSpec("Effect", {}) if c.type == "RestoreAmmo" else c
                                                            for c in t.children)) for t in w.tasks)
        return dataclasses.replace(w, params={k: v for k, v in w.params.items() if k != "TotalAmmo"}, tasks=tasks)

    seqs = [(0, 0, 0, 0), (0, 0, 0, 0, 1, 1)]
    g = _patched_gd(gd, "BoomerangThrower", seqs, lambda rt: _replace_tasks(rt, 1, weapon))
    z = Zoo(("BoomerangThrower@4/0", "BoomerangThrower@4/2", "BoomerangThrower@2/2"), 2, 27, "mine",
            loadout=("BoomerangThrower", "DartMonkey", "TackTower"))
    seen = _lockstep(g, zoo_state(g, z), 1800, 1)
    assert seen["RotateAroundTower"] and seen["GoToTarget"], seen


@pytest.mark.slow
def test_rbe_projectile_patched_spec(gd, cfull, move_native):
    """RBEProjectile (CRBELimitedProjectile: MaxRBE cap, MinRequiredPathTraversal, own TargetingFilter, captured RBE
    as an InformDamageFromParentTask amount, its Terminate) on a Dart Monkey whose dart is turned into one."""
    import dataclasses

    from .zoos import Zoo, zoo_state

    def weapon(w):
        t0 = w.tasks[0]
        dmg = dataclasses.replace(t0.children[0], params={**t0.children[0].params, "InformDamageFromParentTask": True})
        p = {**t0.params, "MaxRBE": 7, "MinRequiredPathTraversal": 0.15, "NumPersists": -1,
             "TargetingFilter": {"Exclude": {"BloonType": ["Lead"]}}, "TasksToProcessOnTerminate": [1]}
        rbe = dataclasses.replace(t0, type="RBEProjectile", params=p, children=(dmg, t0.children[0]))
        return dataclasses.replace(w, tasks=(rbe,) + tuple(w.tasks[1:]))

    seqs = [(0, 1), (1, 0)]
    g = _patched_gd(gd, "DartMonkey", seqs, lambda rt: _replace_tasks(rt, 0, weapon))
    z = Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park")
    seen = _lockstep(g, zoo_state(g, z), 1800, 1)
    ids: set = set()
    m = Match.from_state(zoo_state(g, z), g)
    rbe = 0
    for _ in range(300):
        m.step(1)
        for s in m.state.sides:
            for t in s.tasks.values():
                if getattr(t, "kind", "") == "projectile" and t.private.get("rbe_cur") and t.id not in ids:
                    ids.add(t.id)
                    rbe += 1
    assert rbe, seen


def _seqs(tdef) -> list[tuple[int, ...]]:
    import itertools

    out = []
    for a, b in tdef.legal_combos or [(0, 0)]:
        for pos in itertools.combinations(range(a + b), b):
            out.append(tuple(1 if i in pos else 0 for i in range(a + b)))
    return out


@pytest.mark.slow
@pytest.mark.parametrize("tower", sorted(MOVE_TOWERS))
def test_move_every_upgrade_sequence(gd, cfull, move_native, tower):
    """Every compiling upgrade sequence of a package-2 tower runs natively and stays digest-equal: six sequences per
    field, rounds 18+ with sends and Bloon Boost, 1200 ticks, digests every 20 (as test_full_tick's wave-1 sweep)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.fast import Rollout, static
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    from .zoos import SENDS

    ok = []
    for s in _seqs(gd.towers[tower]):
        try:
            static.compile_spec(gd, tower, s)
            ok.append(s)
        except static.SpecUnsupported:
            pass
    assert len(ok) >= 14
    maps = ("park", "mine", "interchange", "the_rift", "hydro_dam")
    for ci in range(0, len(ok), 6):
        chunk, map_name, rnd = ok[ci:ci + 6], maps[(ci // 6) % 5], 18 + (ci // 6) % 15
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
            for i in (0, 1)), incoming_sends=(SENDS, SENDS), trust_positions=True), gd)
        m = Match.from_state(ms, gd)
        ro = Rollout(ms, gd, require_native=True)
        for p in (0, 1):
            m.submit(p, [ActivatePower(BLOON_BOOST)])
            ro.submit(p, ActivatePower(BLOON_BOOST))
        for _ in range(60):
            m.step(20)
            ro.step(20)
            assert ro.digest() == m.digest(), (tower, chunk, map_name, m.tick)
        assert ro.python_ticks == 0


# ---- the Boomerang trace regression on the full-tick engine (tests/verify/test_boomerang_trace2.py) ----

from tests.verify.test_boomerang_trace2 import _check_projectiles, _replay, sgd, trace  # noqa: E402,F401


@pytest.mark.parametrize("tid,S,N,rnd,max_fell", [(611, 6781, 359, 0, 280), (612, 8200, 255, 1, 25)])
def test_boomerang_trace_native(trace, sgd, cfull, move_native, tid, S, N, rnd, max_fell):  # noqa: F811
    """test_boomerang_trace2.test_full_engine with the Boomerang in the native set: the C++ engine replays the
    trace windows (MotionCurve throws, 0/4 Turbo Charge) natively; 611's 4/0 Glaive Lord (RestoreAmmo) compiles since
    package 3, so ``max_fell`` is only an upper bound now (it was the per-tick fallback from the purchase on)."""
    from bloonsim.fast import drive

    before = sum(drive.FALLBACK_TICKS.values())
    bad, births, tracks = _replay(trace[tid], sgd, tid, S, N, sandbox=False, core="cpp_full", rnd=rnd)
    assert bad == []
    _check_projectiles(trace[tid], births, tracks, S + N)
    fell = sum(drive.FALLBACK_TICKS.values()) - before
    assert fell <= max_fell, (fell, N)
