"""Scenario helpers for the power tests: a Sandbox match (no natural rounds) on the Default ruleset, so any power
can be in the loadout, with bloons put at chosen path distances."""

from __future__ import annotations

from typing import Any

import numpy as np

from bloonsim.engine.phases import StepContext
from bloonsim.match.actions import ActivatePower
from bloonsim.match.config import Loadout, MatchConfig

TOWERS = ("DartMonkey", "BananaFarm", "MonkeyVillage")


def sandbox_match(gd: Any, *powers: str, map_name: str = "park", unknowns: Any = None, core: str | None = None) -> Any:
    from bloonsim.match.match import Match
    from bloonsim.unknowns import UnknownsConfig

    lo = Loadout(TOWERS, tuple(powers))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), mode="Sandbox", ruleset="Default", sandbox=True,
                      unknowns=unknowns or UnknownsConfig(), core=core)
    return Match.new(cfg, gd)


def freeze_bloons(monkeypatch: Any) -> None:
    """Bloons keep their positions (speed table 0; use with ``core="py"``), so a scenario's geometry holds."""
    import bloonsim.engine.bloons as eb

    orig = eb.speed_table
    monkeypatch.setattr(eb, "speed_table", lambda gd, rnd: np.zeros_like(orig(gd, rnd)))


def ctx_of(m: Any, slot: int = 0) -> StepContext:
    return StepContext(ms=m.state, gd=m.gd, tick=m.state.tick, slot=slot)


def make_ready(m: Any, player: int, power: str) -> None:
    from bloonsim.match import powers as mp

    t = mp.tracker(m.state, player, power)
    t.elapsed = mp.cooldown_of(m.state, m.gd, player, power)
    m.state.players[player].global_power_lock = 0.0


def route(m: Any, player: int = 0, node: int | None = None) -> Any:
    from bloonsim.engine.bloons import field_routes

    side = m.state.sides[player]
    routes = field_routes(side, m.gd, ctx_of(m, player))
    if node is None:
        node = m.gd.map(side.map_name).sides[side.map_side].spawn_nodes[0]
    return routes[node]


def put(m: Any, player: int, btype: str, distance: float, *, camo: bool = False, node: int | None = None,
        sent: bool = False) -> int:
    """Add a bloon and move it to ``distance`` along its route (natural route unless ``sent``)."""
    from bloonsim.engine.bloons import add_bloon

    side = m.state.sides[player]
    bid = add_bloon(side, m.gd, ctx_of(m, player), btype, sent=sent, camo=camo, regrow=False)
    b = side.bloons
    r = row(m, player, bid)
    rt = route(m, player, int(b.route[r]) if node is None else node)
    if node is not None:
        b.route[r] = node
    d = np.float32(distance)
    b.distance[r] = d
    x, y = rt.position_at(float(d))
    b.x[r], b.y[r] = np.float32(x), np.float32(y)
    return bid


def row(m: Any, player: int, bid: int) -> int:
    b = m.state.sides[player].bloons
    return int(np.nonzero(b.id[: b.n] == bid)[0][0])


def alive(m: Any, player: int, bid: int) -> bool:
    b = m.state.sides[player].bloons
    hit = np.nonzero(b.id[: b.n] == bid)[0]
    return bool(hit.size) and bool(b.alive[hit[0]]) and not bool(b.popped[hit[0]])


def activate(m: Any, player: int, power: str, x: float | None = None, y: float | None = None) -> Any:
    """Submit the activation and step once; returns its ActionResult."""
    n0 = len(m.state.action_results)
    m.submit(player, [ActivatePower(power, x, y)])
    m.step()
    res = [r for r in m.state.action_results[n0:] if r.player == player and r.action.power == power]
    return res[-1]


def live(m: Any, player: int, kind: str) -> list[Any]:
    return [t for t in m.state.sides[player].tasks.values() if t.alive and t.kind == kind]


def statuses(m: Any, player: int, bid: int) -> dict[int, Any]:
    return dict(m.state.sides[player].bloons.statuses.get(bid, {}))
