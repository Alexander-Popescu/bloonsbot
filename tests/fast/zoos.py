"""Named scenarios ("zoos") for engine-vs-engine diffs: ``tools/diff_engines.py --zoo NAME`` and tests.  [C2/C6]

A zoo is a scenario state built with ``match.scenario`` (towers along the first route of each field, natural round
``round`` plus a full send queue on both fields, lives 10**6) and the actions submitted at its first tick (Bloon
Boost for ``boost`` zoos). Names:

* ``idle`` / ``idle_boost``: no towers (the stage 1 native path: bloons, spawning, rounds, cash, sends);
* ``stage2a_park`` / ``stage2a_rift`` / ``stage2a_hydro`` / ``stage2a_mine``: the stage 2a native zoos (as in
  ``tests/fast/test_full_tick.py``);
* ``meta``: the meta strategy's loadout towers;
* ``groupN``: the tower zoo groups of ``test_core_diff.py`` (every loadout tower, three per group);
* ``tower:<TypeName>``: four copies of one tower type (two per upgrade path), loadout filled with other towers.

``--tiers`` / ``--round`` / ``--map`` override a zoo's values.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from bloonsim.match.config import Loadout, MatchConfig

BLOON_BOOST = "BloonPower_Boost"
SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")
_FILLERS = ("DartMonkey", "TackTower", "SuperMonkey", "BombTower")


@dataclass(frozen=True)
class Zoo:
    towers: tuple[str, ...]  # placed tower types (each placed twice per field, two upgrade paths)
    tiers: int = 2
    round: int = 25
    map: str = "park"
    boost: bool = False
    loadout: tuple[str, ...] | None = None  # None = ``towers`` (three distinct types)
    ticks: int = 600  # default length of a diff run


FIXED: dict[str, Zoo] = {
    "idle": Zoo((), loadout=("DartMonkey", "TackTower", "BombTower"), round=28, ticks=3000),
    "idle_boost": Zoo((), loadout=("DartMonkey", "TackTower", "BombTower"), round=28, boost=True, ticks=3000),
    "stage2a_park": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park"),
    "stage2a_rift": Zoo(("DartlingGun", "MonkeyBuccaneer", "DartMonkey"), 2, 20, "the_rift"),
    "stage2a_hydro": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 3, 32, "hydro_dam"),
    "stage2a_mine": Zoo(("TackTower", "SuperMonkey", "DartlingGun"), 3, 28, "mine"),
}


def zoo_names(gd: Any = None) -> list[str]:
    names = list(FIXED) + ["meta"]
    if gd is not None:
        names += [f"group{i}" for i in range(len(_groups(gd)))]
    return names + ["tower:<TypeName>"]


def _groups(gd: Any) -> list[tuple[str, ...]]:
    from .helpers import zoo_towers

    names = zoo_towers(gd)
    out = [tuple(names[i:i + 3]) for i in range(0, len(names), 3)]
    out[-1] = tuple((list(out[-1]) + names)[:3])
    return out


def get_zoo(gd: Any, name: str, **override: Any) -> Zoo:
    """The zoo called ``name`` (KeyError with the known names otherwise), with ``override`` fields applied."""
    if name in FIXED:
        z = FIXED[name]
    elif name == "meta":
        from .helpers import strategy

        z = Zoo(tuple(strategy("meta").towers), tiers=3, round=25)
    elif name.startswith("group") and name[5:].isdigit():
        z = Zoo(_groups(gd)[int(name[5:])], tiers=4, round=25)
    elif name.startswith("tower:"):
        t = name.split(":", 1)[1]
        if t not in gd.towers:
            raise KeyError(f"unknown tower type {t!r}")
        z = Zoo((t,), loadout=(t,) + tuple(f for f in _FILLERS if f != t)[:2])
    else:
        raise KeyError(f"unknown zoo {name!r}; known: {', '.join(zoo_names(gd))}")
    return replace(z, **{k: v for k, v in override.items() if v is not None})


def zoo_state(gd: Any, zoo: Zoo, core: str = "py", seed: int = 5) -> Any:
    """The zoo's start state (towers placed as ``tests/fast/helpers.zoo_state`` places them)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    from .helpers import _combo

    lo = Loadout(tuple(zoo.loadout or zoo.towers))
    cfg = MatchConfig(map_name=zoo.map, loadouts=(lo, lo), seed=seed, core=core)
    placed = zoo.towers + zoo.towers if len(zoo.towers) > 1 else zoo.towers * 4
    specs = []
    for side in cfg.map_sides:
        routes = side_routes(gd, zoo.map, side, UnknownsConfig().link_flag_underground_bit)
        r = routes[min(routes)]
        n = len(r.xs)
        out = []
        for k, name in enumerate(placed):
            j = int((k + 1) * (n - 1) / (len(placed) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            x = min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0)
            y = min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0)
            out.append(TowerSpec(name, x, y, _combo(gd, name, (k * 2 // len(placed)) % 2, zoo.tiers)))
        specs.append(tuple(out))
    elapsed = {BLOON_BOOST: 1000.0} if zoo.boost else {}
    sc = Scenario(config=cfg, round=zoo.round, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i],
                                           power_elapsed=dict(elapsed)) for i in (0, 1)),
                  incoming_sends=(SENDS, SENDS), trust_positions=True)
    return build_state(sc, gd)


def zoo_actions(zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """``(submit tick, StampedAction)`` of the zoo's opening actions (Bloon Boost on both fields)."""
    from bloonsim.match.actions import ActivatePower, StampedAction

    if not zoo.boost:
        return []
    return [(tick, StampedAction(tick=tick, player=p, seq=-1, action=ActivatePower(BLOON_BOOST))) for p in (0, 1)]
