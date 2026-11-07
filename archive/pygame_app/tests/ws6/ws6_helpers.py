"""Hand-built Observations for WS6 tests (what a WS5 observation builder would hand the human player)."""

from __future__ import annotations

from bloonsim.match.observation import (BloonView, BoardView, CollectableView, Observation, PlayerView, PowerView,
                                        SendOption, TowerView)

LOADOUT = ("DartMonkey", "TackTower", "BananaFarm")
POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


def make_obs(catalog, *, cash: float = 650.0, towers=(), opp_towers=(), bloons=(), pickups=(), powers=None,
             rnd: int = 15, tick: int = 2000, unlocked: bool = True, my_side: str = "left", loadout=LOADOUT,
             match_over: bool = False, action_results=()) -> Observation:
    top, bottom = catalog.send_rows()
    menu = []
    for name in top + bottom:
        raw = catalog.raw(f"BloonSetDefinitions/{name}.bloonset") or {}
        cost = float(raw.get("Cost", 0.0))
        moab = raw.get("BloonType") in ("MOAB", "BFB", "ZOMG")
        menu.append(SendOption(name, cost, None if moab else round(cost * 2.2, 2),
                               None if moab else round(cost * 1.8, 2), float(raw.get("IncomeChange", 0.0)),
                               unlocked))
    if powers is None:
        powers = tuple(PowerView(p, 3, 0.0) for p in POWERS)
    opp_side = "right" if my_side == "left" else "left"
    return Observation(
        player=0, tick=tick, time=tick / 60.0, round=rnd, round_phase="IN_ROUND", next_round_in=None,
        next_income_in=2.5,
        me=PlayerView(0, cash, 250.0, 150, tuple(powers), tuple(loadout)),
        opponent=PlayerView(1, None, None, None, None, None),
        my_board=BoardView(0, my_side, tuple(towers), tuple(bloons), tuple(pickups), ()),
        opponent_board=BoardView(1, opp_side, tuple(opp_towers), (), None, None),
        send_menu=tuple(menu), events=(), action_results=tuple(action_results), match_over=match_over,
        winner=None)


def tower(tid: int, type_name: str, x: float, y: float, p1: int = 0, p2: int = 0, targeting: str | None = "First",
          sell: int = 160) -> TowerView:
    return TowerView(tid, type_name, x, y, p1, p2, "tower", targeting, (), sell)


def bloon(bid: int, type_name: str, x: float, y: float, camo: bool = False, regrow: bool = False,
          health: float | None = None) -> BloonView:
    return BloonView(bid, type_name, camo, regrow, x, y, 0, 100.0, 1000.0, health)


def pickup(pid: int, x: float, y: float) -> CollectableView:
    return CollectableView(pid, x, y, 60.0, 10.0)
