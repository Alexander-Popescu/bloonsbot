"""[pkg1+] Package 1+ (the status follow-ups) on the full-tick C++ engine: the weapon status fire (IceShards: the
clone of the Ice Tower's slot 3 fired from a frozen bloon, ``fs_weapons.cpp fire_from_bloon`` with the ``wse_src``
marks; ViralFrost: ``GetLastBloon`` + the slot-4 clone, ``fs_status.cpp viral_fire``, and the re-queue of bloons
infected during the status pass) and RemoveStatusEffect (Ice 0/0's disabled decamo, Glue 3/x and x/3, Sub 3/x).

Every test runs the same state on the Python reference and natively (``Rollout(require_native=True)``) and compares
state digests; the behaviour each test is about must really occur in the Python run (checked).
"""

from __future__ import annotations

import collections

import pytest

from bloonsim.constants import STATUS_FLAGS
from bloonsim.match.match import Match

PKG1P_TOWERS = frozenset({"IceTower", "GlueGunner", "MonkeySub"})
_VIRAL = STATUS_FLAGS["ViralFrost"]
_SHARDS = STATUS_FLAGS["IceShards"]
_GLUES = (STATUS_FLAGS["StrongGlueTop"], STATUS_FLAGS["StrongGlueBottom"])


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def ice_native(monkeypatch):
    """The native tower set plus the package-1+ towers, whatever the environment says."""
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | PKG1P_TOWERS)
    return bridge


def _census(ms, seen: collections.Counter, ids: set) -> None:
    for s in ms.sides:
        b = s.bloons
        for sts in b.statuses.values():
            v = sts.get(_VIRAL)
            if v is not None and 0 < v.params["wse"]["depth"] < 50:
                seen["viral_spread"] += 1  # a ViralFrost passed on (the AoE's has ViralDepth 50)
            if _SHARDS in sts:
                seen["shards_status"] += 1
            if any(g in sts for g in _GLUES):
                seen["strong_glue"] += 1
        seen["camo"] += int(b.camo[:b.n].sum())
        seen["regrow"] += int(b.regrow[:b.n].sum())
        for t in list(s.tasks.values()) + list(s.pending_tasks):
            pr = getattr(t, "private", None) or {}
            if "wse_src" in pr and t.id not in ids:
                ids.add(t.id)
                seen["shard"] += 1


def _lockstep(gd, ms, ticks: int, every: int = 1, plan=None) -> tuple[collections.Counter, Match, object]:
    from bloonsim.fast import Rollout

    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd, require_native=True)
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
    assert r.python_ticks == 0
    return seen, m, r


def _zoo(gd, name, **over):
    from .zoos import get_zoo, zoo_state

    return zoo_state(gd, get_zoo(gd, name, **over))


ZOOS = [
    ("ice", 600, ("camo", "regrow")),
    ("ice_viral", 900, ("viral_spread",)),
    ("ice_shards", 900, ("shard", "shards_status")),
    ("glue_rs", 600, ("strong_glue",)),
    ("sub_rs", 600, ("camo",)),
]


@pytest.mark.parametrize("name,ticks,expect", ZOOS)
def test_pkg1p_zoo(gd, cfull, ice_native, name, ticks, expect):
    seen, _m, _r = _lockstep(gd, _zoo(gd, name), ticks)
    assert all(seen[k] for k in expect), seen


LONG_ZOOS = [
    ("ice_abs", ("viral_spread", "shard")),
    ("ice_glue_sub", ("viral_spread", "strong_glue")),
    ("ice_viral", ("viral_spread",)),
    ("ice_shards", ("shard",)),
]


@pytest.mark.slow
@pytest.mark.parametrize("name,expect", LONG_ZOOS)
def test_pkg1p_zoo_long(gd, cfull, ice_native, name, expect):
    """Digest-equal every tick for 3600 ticks (round ends / starts, reseeds, MOAB layers, the chain re-queue)."""
    seen, _m, _r = _lockstep(gd, _zoo(gd, name), 3600)
    assert all(seen[k] for k in expect), seen


def test_shards_marked_and_exported(gd, cfull, ice_native):
    """The shards fired from frozen bloons carry private["wse_src"] = (bloon id, 0x200) natively; a mid-flight state
    survives import + export digest-identically."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import state_digest

    m = Match.from_state(_zoo(gd, "ice_shards"), gd)
    for _ in range(900):
        m.step(1)
        if any("wse_src" in (getattr(t, "private", None) or {}) for s in m.state.sides for t in s.tasks.values()):
            break
    ms = m.state
    src = [t.private["wse_src"] for s in ms.sides for t in s.tasks.values()
           if "wse_src" in (getattr(t, "private", None) or {})]
    assert src and all(isinstance(x, tuple) and x[1] == _SHARDS for x in src)
    out = bridge.template_like(ms)
    bridge.export_into(bridge.to_sim(ms, gd), out)
    assert state_digest(out) == state_digest(ms)


@pytest.mark.slow
def test_random_action_stream(gd, cfull, ice_native):
    """A seeded random stream on both fields over 3000 ticks (Ice / Glue / Sub placements, upgrades along every
    compiling tier, Absolute Zero uses, camo / regrow sends), digest-equal every tick, no Python tick. (Sales stay
    out: a sold Glue's projectile applies statuses with its GoneTower, which bridge._task_reason keeps on Python.)"""
    import random

    from bloonsim.fast import Rollout, static
    from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower, UseAbility

    from .test_aircraft_native import _spots
    from .zoos import Zoo, zoo_state

    lo = ("IceTower", "GlueGunner", "MonkeySub")
    ms = zoo_state(gd, Zoo(("IceTower@2/0", "GlueGunner@2/0", "MonkeySub@1/1", "IceTower@0/2"), 0, 26, "park",
                           loadout=lo, prelude=("camo_regrow",)), seed=23)
    for p in ms.players:
        p.cash = 300000.0
    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd, require_native=True)
    rng = random.Random(29)
    spots = {p: _spots(gd, m, p, 4, "IceTower") for p in (0, 1)}
    plan: dict[int, list] = {}
    for p in (0, 1):
        for k, (x, y) in enumerate(spots[p]):
            plan.setdefault(1 + 5 * k, []).append((p, PlaceTower(lo[k % 3], x, y)))
    seen, m, r = _lockstep_from(m, r, plan, 60)
    ids = {p: [(t.id, t.type_name) for t in m.state.sides[p].towers.values() if t.kind == "tower"] for p in (0, 1)}
    seqs = {t.id: list(t.upgrade_seq) for s in m.state.sides for t in s.towers.values() if t.kind == "tower"}
    typs = {tid: typ for p in (0, 1) for tid, typ in ids[p]}

    def compiles(typ: str, seq: list[int]) -> bool:
        """The upgrade is applied natively: the spec compiles and its lifecycle is native (Sub 4/x: the upgrade's
        TargetingMode change with TowerModifier tasks is applied by Python)."""
        try:
            return not static.compile_spec(gd, typ, tuple(seq))["life"]["reason"]
        except static.SpecUnsupported:
            return False

    plan = {}
    for dt in range(3, 2900, 11):
        p = rng.randrange(2)
        tid, typ = rng.choice(ids[p])
        roll = rng.random()
        if roll < 0.4:
            path = rng.randrange(2)
            s = seqs[tid] + [path]
            a1, a2 = s.count(0), s.count(1)
            if a1 > 4 or a2 > 4 or min(a1, a2) > 2 or not compiles(typ, s):
                continue
            seqs[tid] = s
            a = UpgradeTower(tid, path)
        elif roll < 0.5:
            a = UseAbility(tid)
        else:
            a = SendBloons(rng.choice(["CeramicGroup1", "ZebraGroup1", "RainbowGroup1", "MOABSpaced1", "LeadGroup1"]),
                           camo=rng.random() < 0.5, regrow=rng.random() < 0.5)
        plan.setdefault(dt, []).append((p, a))
    seen2, m, r = _lockstep_from(m, r, plan, 3000)
    seen.update(seen2)
    kinds = collections.Counter(type(x.action).__name__ for x in m.state.action_results if x.accepted)
    assert kinds["UpgradeTower"] >= 20 and kinds["SendBloons"] >= 20, kinds
    assert seen["viral_spread"] or seen["shard"], seen
    assert typs


def _lockstep_from(m, r, plan, ticks: int):
    t0 = m.tick
    for dt, acts in sorted(plan.items()):
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    seen: collections.Counter = collections.Counter()
    ids: set = set()
    for _ in range(ticks):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        _census(m.state, seen, ids)
    assert r.python_ticks == 0, r.fallback_counts
    return seen, m, r
