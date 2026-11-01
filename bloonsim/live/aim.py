"""Hand aim for the live game: ``SetAimPoint`` for the bot's own Dartling Guns / Mortars.  [dec-aim]

In the real game a Dartling Gun (``ManualPassive``) fires toward the mouse pointer and a Mortar (``ManualActive``)
at a ground target; nobody aims them for the player. The simulator's stand-in for the bot's hand aim is the engine
rule ``engine.weapons.auto_aim_point`` (``MatchConfig.hand_aim`` "auto"). :class:`AimPolicy` computes the same point
from the bot's :class:`~bloonsim.match.observation.Observation` so the live game gets the aim the simulator assumed:

* reach = the largest ``TargetRange`` over the tower's resolved weapons (no modifiers: the Observation has none);
* the first visible own-field bloon within reach (least ``route_length - distance``, ties -> higher file RBE, then
  the lower id), camo bloons only when the tower can target camo;
* else the reachable track point furthest along the track (``engine.weapons.furthest_track_point``, shared with the
  engine);
* a ``SetAimPoint`` is emitted only when the point moved more than ``min_move_px`` (8 px) from the last one sent for
  that tower, at most once per call (= per decision) per tower.

Differences from the engine rule (accepted): the engine picks the bloon with the grid scan of
``targeting.select_target`` (live comparator over rebuild-time cells) and applies TargetingFilter / underground
eligibility and the tower's range modifiers; the policy sees the Observation only (DESIGN rule B4a). The actuation
layer cannot press this input yet (``screen.actuator`` raises PlanError for SetAimPoint: the client's input is not
modelled); wiring it into ``live.loop`` is an E10 precondition (``docs/live/G3_PLAN_2026-10-21.md``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.match.actions import SetAimPoint

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import Observation

MANUAL_MODES = frozenset({"ManualActive", "ManualPassive"})


class AimPolicy:
    """``policy(obs) -> list[SetAimPoint]`` for the observing player's own manual-mode towers (module docstring).
    ``map_name``: the match's map (``MatchInfo.map_name``); the side comes from ``obs.my_board.map_side``."""

    def __init__(self, gd: "GameData", map_name: str, *, min_move_px: float = 8.0) -> None:
        self.gd = gd
        self.map_name = map_name
        self.min_move_px = float(min_move_px)
        #: tower id -> the last point sent
        self.sent: dict[int, tuple[float, float]] = {}
        self._reach: dict[tuple[str, int, int], tuple[float, bool]] = {}
        self._routes: dict[str, Any] = {}

    def reset(self) -> None:
        self.sent.clear()

    def _tower_reach(self, type_name: str, p1: int, p2: int) -> tuple[float, bool]:
        key = (type_name, int(p1), int(p2))
        hit = self._reach.get(key)
        if hit is not None:
            return hit
        from bloonsim.engine import towers as ET
        from bloonsim.engine.weapons import weapon_camo

        t = ET.TowerState(id=0, type_name=type_name, x=0.0, y=0.0, upgrade_seq=(0,) * int(p1) + (1,) * int(p2))
        reach, camo = 0.0, False
        for w in ET.spec(self.gd, t).weapons:
            if w is None:
                continue
            r = float(w.params.get("TargetRange", 0.0))
            if r > reach:
                reach, camo = r, bool(weapon_camo(self.gd, t, w))
        self._reach[key] = (reach, camo)
        return reach, camo

    def _side_routes(self, map_side: str) -> Any:
        rs = self._routes.get(map_side)
        if rs is None:
            from bloonsim.engine import paths
            from bloonsim.unknowns import UnknownsConfig

            rs = paths.side_routes(self.gd, self.map_name, map_side, UnknownsConfig().link_flag_underground_bit)
            self._routes[map_side] = rs
        return rs

    def point(self, obs: "Observation", tower: Any) -> tuple[float, float] | None:
        """The aim point of one own tower view (None: nothing in reach, keep the aim)."""
        from bloonsim.engine.weapons import furthest_track_point

        reach, camo_ok = self._tower_reach(tower.type_name, tower.p1, tower.p2)
        rr = reach * reach
        best: tuple[float, int, int] | None = None
        best_xy: tuple[float, float] | None = None
        rbe_of = {n: int(d.rbe) for n, d in self.gd.bloons.items()}
        for b in obs.my_board.bloons or ():
            if b.camo and not camo_ok:
                continue
            dx, dy = float(b.x) - float(tower.x), float(b.y) - float(tower.y)
            if dx * dx + dy * dy > rr:
                continue
            key = (float(b.route_length) - float(b.distance), -rbe_of.get(b.type_name, 0), int(b.id))
            if best is None or key < best:
                best, best_xy = key, (float(b.x), float(b.y))
        if best_xy is not None:
            return best_xy
        return furthest_track_point(self._side_routes(obs.my_board.map_side), float(tower.x), float(tower.y), reach)

    def __call__(self, obs: "Observation") -> list[SetAimPoint]:
        out: list[SetAimPoint] = []
        towers = obs.my_board.towers or ()
        live = set()
        for tv in towers:
            if tv.kind != "tower" or tv.targeting not in MANUAL_MODES:
                continue
            live.add(tv.id)
            pt = self.point(obs, tv)
            if pt is None:
                continue
            last = self.sent.get(tv.id)
            if last is not None and (pt[0] - last[0]) ** 2 + (pt[1] - last[1]) ** 2 <= self.min_move_px ** 2:
                continue
            self.sent[tv.id] = pt
            out.append(SetAimPoint(tv.id, pt[0], pt[1]))
        for tid in [t for t in self.sent if t not in live]:  # sold towers
            del self.sent[tid]
        return out


def aim_policy(obs: "Observation", gd: "GameData", map_name: str,
               state: AimPolicy | None = None) -> list[SetAimPoint]:
    """Functional form: ``state`` keeps the last points between decisions (a fresh one emits every tower's point)."""
    pol = state if state is not None else AimPolicy(gd, map_name)
    return pol(obs)
