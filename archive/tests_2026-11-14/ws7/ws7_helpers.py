"""Hand-built fixtures for WS7 unit tests: a synthetic field, game knowledge and Observation factory.  [WS7]

The field is 240x320 with one straight vertical path at x = 120 (path pixels |x - 120| <= PATH_HALF_WIDTH). Tower
footprints and the overlap test follow the shape rules of tools/decode_mask.py (circle / rect; circle-circle
touching allowed); they are a *test stand-in* for the data layer's mask test, which the real player uses.
Prices, ranges and send sizes are fixture values copied from game_data (6.24) so the decisions look realistic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from bloonsim.constants import DT
from bloonsim.match.actions import ActionResult
from bloonsim.match.observation import (BloonView, BoardView, CollectableView, Observation, PlayerView,
                                        PowerView, SendOption, TowerView)
from bloonsim.players.base import MatchInfo
from bloonsim.players.scripted import FieldGeometry, GameKnowledge

PATH_X = 120.0
PATH_HALF_WIDTH = 6.0
W, H = 240.0, 320.0


@dataclass(frozen=True)
class FakeFootprint:
    use_radius: bool
    radius: float = 0.0
    w: float = 0.0
    h: float = 0.0
    can_be_overlapped: bool = False


FOOTPRINTS = {
    "Bloonchipper": FakeFootprint(True, 8.0),
    "MonkeyApprentice": FakeFootprint(True, 8.0),
    "DartMonkey": FakeFootprint(True, 8.0),
    "TackTower": FakeFootprint(True, 8.0),
    "BananaFarm": FakeFootprint(False, w=39.9, h=39.9),
}


def _extent(fp: FakeFootprint, x: float, y: float) -> tuple[float, float, float, float]:
    if fp.use_radius:
        return x - fp.radius, x + fp.radius, y - fp.radius, y + fp.radius
    return x - fp.w / 2, x + fp.w / 2, y - fp.h / 2, y + fp.h / 2


def fake_allows(tower: str, x: float, y: float) -> bool:
    fp = FOOTPRINTS.get(tower)
    if fp is None:
        return False
    left, right, top, bottom = _extent(fp, x, y)
    if left < 0 or top < 0 or right >= W or bottom >= H:
        return False
    # land tower: no path pixel under the footprint
    if fp.use_radius:
        return abs(x - PATH_X) > PATH_HALF_WIDTH + fp.radius
    return right < PATH_X - PATH_HALF_WIDTH or left > PATH_X + PATH_HALF_WIDTH


def fake_overlaps(a: FakeFootprint, pa, b: FakeFootprint, pb) -> bool:
    if b.can_be_overlapped:
        return False
    if a.use_radius and b.use_radius:
        return a.radius + b.radius > math.hypot(pa[0] - pb[0], pa[1] - pb[1])
    if not a.use_radius and not b.use_radius:
        al, ar, at, ab = _extent(a, *pa)
        bl, br, bt, bb = _extent(b, *pb)
        return ar > bl and br > al and ab > bt and bb > at
    rect, rp, circ, cp = (b, pb, a, pa) if a.use_radius else (a, pa, b, pb)
    l, r, t, bt = _extent(rect, *rp)
    nx, ny = min(max(cp[0], l), r), min(max(cp[1], t), bt)
    return (cp[0] - nx) ** 2 + (cp[1] - ny) ** 2 < circ.radius ** 2


def fake_on_path(x: float, y: float) -> bool:
    return abs(x - PATH_X) <= PATH_HALF_WIDTH and 0 <= y < H


def line_geometry() -> FieldGeometry:
    route = (np.array([[PATH_X, 0.0], [PATH_X, H]]),)
    return FieldGeometry(routes=(route,), allows=fake_allows, footprints=dict(FOOTPRINTS), overlaps=fake_overlaps,
                         on_path=fake_on_path, width=W, height=H)


# (quantity, interval, cost, eco, file unlock round) from BloonSetDefinitions (6.24), menu order
SENDS = {
    "RedGroup1": (8, 0.1, 25, 1.0, 0), "BlueSpaced1": (6, 0.33, 25, 1.0, 0), "BlueGroup1": (6, 0.1, 42, 1.7, 2),
    "PinkSpaced1": (3, 0.5, 42, 1.7, 2), "GreenGroup1": (5, 0.08, 60, 2.4, 4), "BlackSpaced1": (3, 0.6, 60, 2.4, 4),
    "YellowGroup1": (5, 0.06, 75, 3.0, 6), "WhiteSpaced1": (4, 0.5, 90, 3.0, 6), "PinkGroup1": (3, 0.05, 90, 3.6, 8),
    "LeadSpaced1": (2, 1.35, 90, 3.6, 8), "WhiteGroup1": (3, 0.1, 125, 5.0, 9), "ZebraSpaced1": (3, 0.54, 125, 5.0, 9),
    "BlackGroup1": (3, 0.1, 150, 6.0, 10), "RainbowSpaced1": (1, 1.0, 150, 6.0, 10),
    "ZebraGroup1": (3, 0.1, 220, 6.0, 11), "RainbowGroup1": (3, 0.12, 550, 3.0, 11),
    "LeadGroup1": (4, 0.2, 200, 6.0, 13), "CeramicSpaced1": (1, 1.0, 300, 0.0, 13),
    "CeramicGroup1": (1, 0.2, 450, -5.0, 16), "MOABSpaced1": (1, 5.0, 1500, -24.0, 16),
    "MOABGroup1": (1, 0.5, 1500, -56.0, 18), "BFBSpaced1": (1, 4.0, 2500, -100.0, 18),
    "BFBGroup1": (1, 0.6, 2500, -140.0, 20), "ZOMGSpaced1": (1, 6.0, 9000, -400.0, 20),
    "ZOMGGroup1": (1, 1.0, 10000, -450.0, 22),
}
MOAB_CLASS_SENDS = ("MOABSpaced1", "MOABGroup1", "BFBSpaced1", "BFBGroup1", "ZOMGSpaced1", "ZOMGGroup1")
RBE = {"Red": 1, "Blue": 2, "Green": 3, "Yellow": 4, "Pink": 5, "Black": 11, "White": 11, "Lead": 23, "Zebra": 23,
       "Rainbow": 47, "Ceramic": 104, "MOAB": 616, "BFB": 3164, "ZOMG": 16656}


def knowledge() -> GameKnowledge:
    return GameKnowledge(
        tower_cost={"Bloonchipper": 600.0, "BananaFarm": 1100.0, "MonkeyApprentice": 500.0, "DartMonkey": 200.0,
                    "TackTower": 360.0},
        upgrade_prices={
            "Bloonchipper": ((250, 400, 4000, 6000), (300, 450, 1600, 10000)),
            "BananaFarm": ((400, 1500, 3200, 12500), (250, 3500, 2800, 5700)),
            "MonkeyApprentice": ((200, 1200, 2000, 4200), (250, 500, 2600, 4000)),
            "DartMonkey": ((90, 160, 500, 1900), (140, 170, 475, 8000)),
            "TackTower": ((210, 300, 500, 2500), (75, 175, 600, 2800)),
        },
        tower_range={"Bloonchipper": 110.0, "MonkeyApprentice": 120.0, "BananaFarm": 120.0, "DartMonkey": 100.0,
                     "TackTower": 70.0},
        send_occupancy_s={n: (q + 1) * iv + DT for n, (q, iv, *_rest) in SENDS.items()},
        bloon_rbe={k: float(v) for k, v in RBE.items()},
        geometry=line_geometry(),
    )


def send_menu(round_: int) -> tuple[SendOption, ...]:
    out = []
    for name, (_q, _iv, cost, eco, unlock) in SENDS.items():
        modifiable = name not in MOAB_CLASS_SENDS
        out.append(SendOption(bloonset=name, cost=float(cost),
                              camo_cost=cost * 2.2 if modifiable and round_ >= 12 else None,
                              regrow_cost=cost * 1.8 if modifiable and round_ >= 8 else None,
                              income_change=eco, unlocked=round_ >= unlock + 2))
    return tuple(out)


def match_info(towers=("Bloonchipper", "BananaFarm", "MonkeyApprentice"), player: int = 0) -> MatchInfo:
    return MatchInfo(player=player, map_name="test", my_map_side="left", opponent_map_side="right",
                     my_towers=tuple(towers),
                     my_powers=("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"),
                     opponent_towers=None, opponent_powers=None, mode="Assault", ruleset="FreePowerups_BoostsOnly",
                     dt=DT, is_host=player == 0, data_fingerprint="test")


def powers(tb=(3, 0.0), bb=(3, 0.0), rhs=(3, 0.0)) -> tuple[PowerView, ...]:
    return (PowerView("TowerPower_Boost", tb[0], tb[1]), PowerView("BloonPower_Boost", bb[0], bb[1]),
            PowerView("TrackPower_RedHotSpikes", rhs[0], rhs[1]))


def tower(id_: int, type_name: str, x: float, y: float, p1: int = 0, p2: int = 0, targeting: str | None = "First"):
    return TowerView(id=id_, type_name=type_name, x=x, y=y, p1=p1, p2=p2, kind="tower", targeting=targeting,
                     ability_ready=(), sell_value=None)


def bloon(id_: int, type_name: str, fraction: float, route_length: float = H):
    return BloonView(id=id_, type_name=type_name, camo=False, regrow=False, x=PATH_X, y=fraction * route_length,
                     route=0, distance=fraction * route_length, route_length=route_length, health=None)


def collectable(id_: int, x: float, y: float, expires_in: float = 10.0, value: float = 60.0):
    return CollectableView(id=id_, x=x, y=y, value=value, expires_in=expires_in)


def accepted(action, tick: int, player: int = 0, **info) -> ActionResult:
    return ActionResult(tick=tick, player=player, seq=0, action=action, accepted=True, info=dict(info))


def rejected(action, tick: int, reason, player: int = 0) -> ActionResult:
    return ActionResult(tick=tick, player=player, seq=0, action=action, accepted=False, reason=reason)


def obs(tick: int = 0, round_: int = 0, phase: str = "pre_game", cash: float = 650.0, income: float = 250.0,
        lives: int = 150, towers=(), bloons=(), collectables=(), power_views=None, events=(), results=(),
        menu=None, incoming=None, player: int = 0, match_over: bool = False) -> Observation:
    me = PlayerView(index=player, cash=cash, income=income, lives=lives,
                    powers=powers() if power_views is None else power_views,
                    loadout_towers=None)
    opp = PlayerView(index=1 - player, cash=None, income=None, lives=None, powers=None, loadout_towers=None)
    my_board = BoardView(side=player, map_side="left", towers=tuple(towers), bloons=tuple(bloons),
                         collectables=tuple(collectables), incoming_sends=None)
    opp_board = BoardView(side=1 - player, map_side="right", towers=(), bloons=(), collectables=None,
                          incoming_sends=incoming)
    return Observation(player=player, tick=tick, time=tick * DT, round=round_, round_phase=phase,
                       next_round_in=None, next_income_in=0.0, me=me, opponent=opp, my_board=my_board,
                       opponent_board=opp_board, send_menu=send_menu(round_) if menu is None else menu,
                       events=tuple(events), action_results=tuple(results), match_over=match_over, winner=None)
