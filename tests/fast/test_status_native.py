"""[status] Statuses on the full-tick C++ engine (bloonsim/cpp/full/fs_status.cpp) against the Python reference
(engine.status): digest equality every tick, and the C++ engine never falls back (``Rollout.python_ticks == 0``,
``require_native=True``).

Two kinds of states carry statuses while the status-applying towers are not native yet:

* **stripped tower zoos**: a Python match with Glue / Ice / Bomb / Chipper / Apprentice / Ninja / Mortar / Sniper /
  Engineer towers runs until statuses exist, then its towers are removed (``engine.towers.remove_tower``: the
  statuses keep a GoneTower) and their projectiles dropped, so only bloons, statuses and spawning run;
* **injected families**: ``engine.status.apply_status`` (the Python CApplyStatusEffectTask) puts every status type
  on the bloons of a busy field, either with live native towers as the source (DartMonkey: tower RNG, rotation,
  PlacementRadius, weapon timer) or with the towers removed afterwards (GoneTower). ``native_apply`` applies the
  same tasks through ``Sim.apply_status`` (fs_status.cpp apply_status) instead and compares right after.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from .zoos import Zoo, zoo_state

# ---------------------------------------------------------------------------------------------------------------
# families: StatusEffect task params applied round-robin to the field's bloons
# ---------------------------------------------------------------------------------------------------------------

FAMILIES: dict[str, list[dict[str, Any]]] = {
    "glue": [
        {"Status": "Glue", "Duration": 6.0, "SpeedScale": 0.5, "DamageRate": 0.7, "NumPersists": 2},
        {"Status": "StrongGlueTop", "Duration": 4.0, "SpeedScale": 0.3, "NumPersists": -1},
        {"Status": "StrongGlueBottom", "Duration": 5.0, "SpeedScale": 0.4, "DamageRate": 1.1},
        {"Status": "GlueOnTrack", "Duration": 3.0, "SpeedScale": 0.6},
        {"Status": "Slow", "Duration": 2.5, "SpeedScale": 0.7, "NumPersists": -1},
        {"Status": "Sabotage", "Duration": 7.0, "SpeedScale": 0.75, "AllowTimeRemainingOverride": True},
        {"Status": "Sabotage", "Duration": 3.0, "SpeedScale": 0.8, "NumPersists": 3},
        {"Status": "MOABSlow", "Duration": 4.0, "SpeedScale": 0.5, "NumPersists": -1},
        {"Status": "CrippleMOAB", "Duration": 3.0, "SpeedScale": 0.0, "NumPersists": -1},
    ],
    "ice": [
        {"Status": "Ice", "Duration": 1.5, "NumPersists": 1, "DiminishingReturnsDur": 3.0,
         "DiminishingReturnsMult": 0.5, "DiminishingReturnsMax": 3},
        {"Status": "Permafrost", "Duration": 3.0, "SpeedScale": 0.6, "NumPersists": -1},
        {"Status": "AbsoluteZero", "Duration": 2.0, "NumPersists": 2},
        {"Status": "AbsoluteZeroPermafrost", "Duration": 4.0, "SpeedScale": 0.5, "NumPersists": -1},
        {"Status": "Ice", "Duration": 0.8, "NumPersists": 2, "AllowTimeRemainingOverride": True,
         "DiminishingReturnsDur": 2.0, "DiminishingReturnsMult": 0.7, "DiminishingReturnsMax": 2},
        {"Status": "IceShards", "FireMode": ["FireOnApply", "RemoveOnLastApply"], "NumPersists": 2,
         "src": None},
        {"Status": "ViralFrost", "Duration": 2.0, "ViralDepth": 0},
    ],
    "dot": [
        {"Status": "Napalm", "Duration": 3.0, "DamageRate": 0.5, "Amount": 1, "NumPersists": 1},
        {"Status": "DamageOverTime", "Duration": 4.0, "DamageRate": 0.4, "Amount": 2, "RangeFromTower": 60.0,
         "NumPersists": -1},
        {"Status": "Stun", "Duration": 1.0, "NumPersists": 1},
        {"Status": "DazeEffect", "Duration": 2.0, "SpeedScale": 0.5},
        {"Status": "DamageMultiplier", "Duration": 5.0, "Multiplier": 2.0, "Add": 1.0, "NumPersists": -1},
        {"Status": "Napalm", "Duration": 2.0, "DamageRate": 0.3, "Amount": 1, "InitialTimer": 0.25,
         "NumPersists": -1},
    ],
    "motion": [
        {"Status": "MoveToPath", "PercentageChance": 1.0},
        {"Status": "TempestTornado", "PercentageChance": 0.8},
        {"Status": "VacStatus", "Duration": 2.0, "NumPersists": 1},
        {"Status": "ShredBloon", "Duration": 3.0, "DamageRate": 0.2, "Amount": 1, "ShredsMultipleLayers": True},
        {"Status": "HoldBloon"},
        {"Status": "BloonChipperSuck", "Duration": 1.5, "NumPersists": 1},
        {"Status": "ShredBloon", "Duration": 0.1, "DamageRate": 0.5, "Amount": 1},
    ],
    "overkill": [
        {"Status": "MultiLayerDamage", "Kill": True, "damage": 7},
        {"Status": "MultiLayerDamage", "Kill": False, "damage": 12},
        {"Status": "MultiLayerDamage", "RemoveOnPop": False, "damage": 30},
        {"Status": "RBEDamage", "damage": 9},
        {"Status": "MultiLayerDamage", "damage": 0},  # a survivor: expired at once (visible one frame)
        {"Status": "RBEDamage", "damage": 40},
        {"Status": "Napalm", "Duration": 2.0, "DamageRate": 0.2, "Amount": 1},
    ],
    "flare": [
        {"Status": "Foam"},
        {"Status": "SignalFlare", "Duration": 3.0, "NumPersists": -1},
        {"Status": "Glue", "Duration": 9.0, "SpeedScale": 0.5, "DamageRate": 0.9, "NumPersists": -1,
         "TargetingFilter": {"Exclude": {"BloonType": ["Red", "Blue"]}}},
        {"Status": "Slow", "Duration": 9.0, "SpeedScale": 0.8, "NumPersists": -1, "IgnoreImmunity": True,
         "TargetingFilter": {"Include": {"BloonType": ["Ceramic", "Rainbow", "Zebra", "Black", "White", "Lead",
                                                       "Pink", "Yellow", "Green", "Blue", "Red", "MOAB"]}}},
        {"Status": "Misdirection", "Duration": 2.0},
        {"Status": "Unknownish"},
    ],
}


def _task_params(p: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in p.items() if k not in ("src", "damage")}


def _rows(side: Any) -> list[int]:
    b = side.bloons
    return [i for i in range(b.n) if b.alive[i] and not b.popped[i]]


def busy_state(gd: Any, *, rnd: int = 30, map_name: str = "park", warm: int = 360, regrow: bool = True) -> Any:
    """A DartMonkey zoo (four native darts per field) stepped ``warm`` ticks on Python, with every third bloon made
    camo / regrow (so the copies, regrows and Foam / Flare have something to act on)."""
    from bloonsim.match.match import Match

    ms = zoo_state(gd, Zoo(("DartMonkey",), tiers=2, round=rnd, map=map_name))
    m = Match.from_state(ms, gd)
    m.step(warm)
    ms = m.state
    order = list(gd.bloon_order)
    for side in ms.sides:
        b = side.bloons
        for k, i in enumerate(_rows(side)):
            if regrow and k % 3 == 1 and not gd.bloons[order[int(b.type_idx[i])]].is_moab_class:
                b.regrow[i] = True
                bid = int(b.id[i])
                if bid not in b.regrow_history:
                    b.regrow_history[bid] = (int(b.type_idx[i]),)
            if k % 3 == 2:
                b.camo[i] = True
    return ms


def injection_plan(gd: Any, ms: Any, family: str) -> list[tuple[int, int, dict[str, Any], int | None, int]]:
    """(slot, bloon id, params, source tower, damage) per application, round-robin over the family."""
    plan = []
    fam = FAMILIES[family]
    for side in ms.sides:
        src = next(iter(side.towers), None)
        for k, i in enumerate(_rows(side)):
            p = fam[k % len(fam)]
            plan.append((side.index, int(side.bloons.id[i]), p, p.get("src", src), int(p.get("damage", 0))))
            if k % 4 == 0:  # a second status on some bloons (speed chains, stop + speed, ...)
                q = fam[(k + 3) % len(fam)]
                plan.append((side.index, int(side.bloons.id[i]), q, q.get("src", src), 0))
    return plan


def apply_damages(gd: Any, ms: Any, plan: list) -> None:
    from bloonsim.engine.damage import apply_damage
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    for slot, bid, _p, _src, dmg in plan:
        if dmg:
            side = ms.sides[slot]
            apply_damage(side, gd, ctx, side.bloons.row_of(bid), dmg, "Sharp")


def apply_python(gd: Any, ms: Any, plan: list) -> None:
    from bloonsim.engine import status as S
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    for slot, bid, p, src, _dmg in plan:
        side = ms.sides[slot]
        ctx.slot = slot
        S.apply_status(side, gd, ctx, side.bloons.row_of(bid), SimpleNamespace(params=_task_params(p)),
                       source_tower=src, source_player=slot)


def strip(gd: Any, ms: Any) -> None:
    """Remove every tower (GoneTower snapshots, Shred / Vac tower-removed events) and drop the live tasks."""
    from bloonsim.engine import towers as etowers
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    for side in ms.sides:
        ctx.slot = side.index
        for tid in [t.id for t in side.towers.values() if t.kind == "tower"]:
            if tid in side.towers:
                etowers.remove_tower(side, ctx, tid)
        side.tasks.clear()
        side.pending_tasks.clear()
        side.homing.clear()


def family_state(gd: Any, family: str, *, keep_towers: bool, **kw: Any) -> Any:
    ms = busy_state(gd, **kw)
    plan = injection_plan(gd, ms, family)
    apply_damages(gd, ms, plan)
    apply_python(gd, ms, plan)
    if not keep_towers:
        strip(gd, ms)
    return ms


def lockstep(gd: Any, ms: Any, ticks: int, every: int = 1) -> tuple[Any, Any]:
    """Python Match and require_native Rollout from the same state, digest-equal every ``every`` ticks."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    why = bridge.check_supported(ms, gd)
    assert why is None, why
    py = Match.from_state(clone_state(ms), gd)
    r = Rollout(clone_state(ms), gd, require_native=True)
    assert r.is_native and r.digest() == py.digest()
    done = 0
    seen: set[str] = set()
    while done < ticks and py.result is None:
        n = min(every, ticks - done)
        py.step(n)
        r.step(n)
        done += n
        assert r.digest() == py.digest(), (py.tick, done)
        seen |= statuses_seen(py.state)
    assert r.python_ticks == 0
    py.seen = seen  # type: ignore[attr-defined]  (statuses present at some checked tick)
    return py, r


def statuses_seen(ms: Any) -> set[str]:
    from bloonsim.engine.status import status_name

    return {status_name(bit) for side in ms.sides for sts in side.bloons.statuses.values() for bit in sts}


def _make_scenario(family: str, keep: bool) -> Any:
    def scenario(gd: Any) -> Any:
        return family_state(gd, family, keep_towers=keep)

    scenario.__name__ = f"scenario_{family}_{'live' if keep else 'gone'}"
    return scenario


# tools/diff_engines.py --scenario tests.fast.test_status_native:scenario_<family>_<live|gone>
for _fam in FAMILIES:
    for _keep in (True, False):
        _fn = _make_scenario(_fam, _keep)
        globals()[_fn.__name__] = _fn


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


# ---------------------------------------------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------------------------------------------

#: (towers, tiers, round, map, warm ticks): stripped status zoos
TOWER_ZOOS = [
    (("GlueGunner", "IceTower", "BombTower"), 4, 25, "park", 600),
    (("Bloonchipper", "MonkeyApprentice", "NinjaMonkey"), 4, 25, "park", 700),
    (("MortarTower", "SniperMonkey", "MonkeyEngineer"), 4, 32, "mine", 900),
    (("IceTower", "GlueGunner", "CobraMonkey"), 4, 36, "hydro_dam", 700),
    (("SniperMonkey", "BombTower", "MonkeySub"), 6, 30, "park", 800),
    (("Bloonchipper", "MonkeyApprentice", "NinjaMonkey"), 6, 30, "the_rift", 900),
]


@pytest.mark.parametrize("towers,tiers,rnd,map_name,warm", TOWER_ZOOS)
def test_stripped_tower_zoo_statuses_native(gd, cfull, towers, tiers, rnd, map_name, warm):
    from bloonsim.match.match import Match

    z = Zoo(towers, tiers=tiers, round=rnd, map=map_name, loadout=towers)
    m = Match.from_state(zoo_state(gd, z), gd)
    m.step(warm)
    ms = m.state
    seen = statuses_seen(ms)
    strip(gd, ms)
    assert seen, towers
    lockstep(gd, ms, 600)


@pytest.mark.parametrize("family", sorted(FAMILIES))
@pytest.mark.parametrize("keep_towers", [True, False], ids=["live_tower", "gone_tower"])
def test_injected_family_native(gd, cfull, family, keep_towers):
    ms = family_state(gd, family, keep_towers=keep_towers)
    assert statuses_seen(ms)
    lockstep(gd, ms, 600)


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_native_apply_status_equals_python(gd, cfull, family):
    """fs_status.cpp apply_status (Sim.apply_status) on the imported state == engine.status.apply_status."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, state_digest

    ms = busy_state(gd)
    plan = injection_plan(gd, ms, family)
    apply_damages(gd, ms, plan)
    ref = clone_state(ms)
    apply_python(gd, ref, plan)
    nat = clone_state(ms)
    sim = bridge.to_sim(nat, gd)
    for slot, bid, p, src, _dmg in plan:
        sim.apply_status(slot, bid, _task_params(p), src, slot)
    bridge.export_into(sim, nat)
    assert state_digest(nat) == state_digest(ref)
    py = Match.from_state(clone_state(ref), gd)
    r = Rollout(clone_state(nat), gd, require_native=True)
    for _ in range(20):
        py.step(15)
        r.step(15)
        assert r.digest() == py.digest(), py.tick
    assert r.python_ticks == 0


def seq_zoo(gd: Any, towers: list[tuple[str, tuple[int, ...]]], rnd: int, map_name: str) -> Any:
    """Both fields get exactly ``towers`` ((type, purchase sequence)) along their first route (as zoos.zoo_state)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    from .zoos import SENDS

    types = tuple(dict.fromkeys(t for t, _s in towers))
    lo = Loadout(tuple(dict.fromkeys(types + ("DartMonkey", "TackTower", "BombTower")))[:3])
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=5)
    specs = []
    for side in cfg.map_sides:
        routes =side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
        r = routes[min(routes)]
        n = len(r.xs)
        out = []
        for k, (name, seq) in enumerate(towers):
            j = int((k + 1) * (n - 1) / (len(towers) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            x = min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0)
            y = min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0)
            out.append(TowerSpec(name, x, y, seq))
        specs.append(tuple(out))
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
                  incoming_sends=(SENDS, SENDS), trust_positions=True)
    return build_state(sc, gd)


@pytest.mark.parametrize("rnd,map_name", [(28, "park"), (34, "mine")])
def test_native_tower_status_task(gd, cfull, rnd, map_name):
    """A native tower spec holding a StatusEffect task (SuperMonkey x/4: MultiLayerDamage Kill in the manually fired
    slot 6, compiled as run_task TT_STATUS) runs natively, digest-equal to Python. The slot only fires through
    UseAbility (a Python-applied action today); apply_status itself is pinned by
    test_native_apply_status_equals_python."""
    from bloonsim.fast import bridge

    if not bridge.tower_type_native("SuperMonkey"):
        pytest.skip("SuperMonkey not in the native tower set")
    ms = seq_zoo(gd, [("SuperMonkey", (1, 1, 1, 1)), ("SuperMonkey", (1, 0, 1, 1, 1)),
                      ("SuperMonkey", (0, 1, 1, 1, 1, 0)), ("DartMonkey", (0, 0, 1))], rnd, map_name)
    from bloonsim.fast.static import STATUS_SPECS, spec_key

    py, _r = lockstep(gd, ms, 900, every=1)
    assert py.state.sides[0].stats.get("pops", 0) > 50
    assert spec_key("SuperMonkey", (1, 1, 1, 1)) in STATUS_SPECS


def test_status_import_export_roundtrip(gd, cfull):
    """Every family's statuses (typed params, GoneTower identity) survive import + export digest-identically."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    for family in sorted(FAMILIES):
        for keep in (True, False):
            ms = family_state(gd, family, keep_towers=keep)
            c = clone_state(ms)
            bridge.export_into(bridge.to_sim(c, gd), c)
            assert state_digest(c) == state_digest(ms), (family, keep)


def test_weapon_status_native(gd, cfull):
    """[pkg1+] IceShards from a live tower (a Dart Monkey: no slot 3, fire_from_bloon fires nothing) and a spreading
    ViralFrost without a tower (GetLastBloon, then the weapon_status_without_tower report) run natively,
    digest-equal (the Ice Tower's real fires: tests/fast/test_ice_native.py)."""
    from bloonsim.constants import STATUS_FLAGS

    ms = busy_state(gd)
    side = ms.sides[0]
    src = next(iter(side.towers))
    bid = int(side.bloons.id[_rows(side)[0]])
    apply_python(gd, ms, [(0, bid, {"Status": "IceShards", "FireMode": ["FireOnPop"]}, src, 0)])
    assert STATUS_FLAGS["IceShards"] in side.bloons.statuses[bid]
    lockstep(gd, ms, 240)
    ms = busy_state(gd)
    side = ms.sides[0]
    plan = [(0, int(side.bloons.id[i]), {"Status": "ViralFrost", "Duration": 2.0, "ViralDepth": 2}, None, 0)
            for i in _rows(side)[:6]]
    apply_python(gd, ms, plan)
    lockstep(gd, ms, 240)
