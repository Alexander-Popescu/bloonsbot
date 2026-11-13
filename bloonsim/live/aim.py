"""Hand aim for the live game: ``SetAimPoint`` for the bot's own Dartling Guns / Mortars.  [dec-aim, live-aim-act]

In the real game a Dartling Gun (``ManualPassive``) fires toward the mouse pointer and a Mortar (``ManualActive``)
at a ground target; nobody aims them for the player. The simulator's stand-in for the bot's hand aim is the engine
rule ``engine.weapons.auto_aim_point`` (``MatchConfig.hand_aim`` "auto"). :class:`AimPolicy` computes the same point
from the bot's :class:`~bloonsim.match.observation.Observation` so the live game gets the aim the simulator assumed:

* reach = the largest ``TargetRange`` over the tower's resolved weapons (no modifiers: the Observation has none);
* the first visible own-field bloon within reach (least ``route_length - distance``, ties -> higher file RBE, then
  the lower id), camo bloons only when the tower can target camo;
* else the reachable track point furthest along the track (``engine.weapons.furthest_track_point``, shared with the
  engine);
* the point is clamped to the side's map rect (the client ignores a pointer outside the map);
* a ``SetAimPoint`` is emitted only when the point moved more than ``min_move_px`` (8 px) from the last one sent,
  at most once per call (= per decision).

**The client has one shared point for every Dartling** (static analysis of the 6.24 binary, branch trace-detector,
``docs/live/DETECTOR_STATIC_2026-11-01.md`` CBaseTower+0x264): a plain mouse move over the map records a hover point
and ``CTowerManager::Input`` (0x10016e238) calls ``SetManualTargetPosition(point)`` every frame on EVERY
ManualPassive tower whose own footprint does not contain it. So the Dartlings get ONE point (the first bloon in
reach of any Dartling, else the first Dartling's furthest reachable track point) and one ``SetAimPoint`` per
decision, addressed to the first Dartling whose footprint does not contain the point (the one the actuator verifies;
the move re-aims the others too). It is sent again, unmoved, when a new Dartling appears (a click's mouseUp ends the
hover state, so the new tower was not aimed). Mortars (ManualActive) are aimed one by one through their target
screen (``live.actuate.MemoryActionPlanner``), each with its own point as before (``mortars=False`` while the
layout has no target button: ``MemoryActionPlanner.can_aim_mortar``). The same hover point steers a
Heli Pilot in FollowPlayer (``CAircraftManager::Input`` 0x100101ebc; the Heli's InitialFlightMode, and the live bot
cannot change flight modes: TowerCommand is not planned), so no aim is emitted while one of our aircraft follows the
pointer (``held`` counts those decisions).

Differences from the engine rule (accepted): the engine picks the bloon with the grid scan of
``targeting.select_target`` (live comparator over rebuild-time cells) and applies TargetingFilter / underground
eligibility and the tower's range modifiers; the policy sees the Observation only (DESIGN rule B4a). [aim-shared] The
engine also aims every Dartling of the field at one ``SetAimPoint`` (``engine.towers.aim_passive_towers``), as the
client does.
``live.loop.LiveLoop`` appends the policy's actions to every decision when our loadout has a manual-mode tower.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.match.actions import SetAimPoint

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import Observation

PASSIVE, ACTIVE = "ManualPassive", "ManualActive"
MANUAL_MODES = frozenset({ACTIVE, PASSIVE})
#: the side-local map rect (``CMap+0x68`` left, right, top, bottom; ``engine.aircraft.map_rect``)
MAP_RECT = (0.0, 240.0, 0.0, 320.0)


def clamp_to_map(x: float, y: float, margin: float = 0.5) -> tuple[float, float]:
    """The point moved inside the map rect (``margin`` units in): the client ignores a pointer outside the map."""
    l, r, t, b = MAP_RECT
    return min(max(float(x), l + margin), r - margin), min(max(float(y), t + margin), b - margin)


def in_footprint(gd: "GameData", type_name: str, tx: float, ty: float, x: float, y: float) -> bool:
    """Whether the cursor at ``(x, y)`` is on a ``type_name`` tower at ``(tx, ty)`` for the aim, i.e. does not re-aim
    it: [aim-shared] ``CTowerManager::_HitTestTower(point, tower, d2, 1.0, 20.0)`` (``engine.towers.aim_hit_test``):
    the placement radius * 1.0 + 20.0 (the base radius: the Observation has no upgrade-resolved PlacementRadius), or
    the w x h box grown by 20."""
    from bloonsim.engine.placement import footprint_of
    from bloonsim.engine.towers import AIM_HIT_MARGIN, AIM_HIT_SCALE

    fp = footprint_of(gd, type_name)
    dx, dy = float(x) - float(tx), float(y) - float(ty)
    if fp.use_radius:
        return dx * dx + dy * dy < (float(fp.radius) * AIM_HIT_SCALE + AIM_HIT_MARGIN) ** 2
    return abs(dx) < float(fp.w) / 2.0 + AIM_HIT_MARGIN and abs(dy) < float(fp.h) / 2.0 + AIM_HIT_MARGIN


def loadout_aims(gd: "GameData", towers: Sequence[str]) -> bool:
    """Whether a loadout has a tower that starts in a manual mode (Dartling Gun, Mortar)."""
    return any(t in gd.towers and gd.towers[t].targeting_mode in MANUAL_MODES for t in towers or ())


def follow_aircraft(obs: "Observation", gd: "GameData") -> list[int]:
    """Our aircraft that follow the pointer (InitialFlightMode FollowPlayer: the Heli Pilot's)."""
    out = []
    for tv in obs.my_board.towers or ():
        td = gd.towers.get(tv.type_name) if hasattr(gd.towers, "get") else None
        raw = getattr(td, "raw", None) or {}
        if tv.kind == "aircraft" and str(raw.get("InitialFlightMode", "")) == "FollowPlayer":
            out.append(int(tv.id))
    return out


class AimPolicy:
    """``policy(obs) -> list[SetAimPoint]`` for the observing player's own manual-mode towers (module docstring).
    ``map_name``: the match's map (``MatchInfo.map_name``); the side comes from ``obs.my_board.map_side``."""

    def __init__(self, gd: "GameData", map_name: str, *, min_move_px: float = 8.0, mortars: bool = True) -> None:
        self.gd = gd
        self.map_name = map_name
        self.min_move_px = float(min_move_px)
        #: aim the Mortars too (False: the actuator cannot, ``MemoryActionPlanner.can_aim_mortar``)
        self.mortars = bool(mortars)
        #: Mortar tower id -> the last point sent
        self.sent: dict[int, tuple[float, float]] = {}
        #: the Dartlings' shared point last sent, and the Dartlings there were then
        self.shared: tuple[float, float] | None = None
        self.passive_ids: frozenset[int] = frozenset()
        #: decisions without aim because one of our aircraft follows the pointer
        self.held = 0
        self._reach: dict[tuple[str, int, int], tuple[float, bool]] = {}
        self._routes: dict[str, Any] = {}

    def reset(self) -> None:
        self.sent.clear()
        self.shared, self.passive_ids = None, frozenset()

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

    def _first_bloon(self, obs: "Observation", towers: Sequence[Any]) -> tuple[float, float] | None:
        """The first visible own-field bloon in reach of any of ``towers`` (module docstring's order)."""
        reach = [(t, *self._tower_reach(t.type_name, t.p1, t.p2)) for t in towers]
        rbe_of = {n: int(d.rbe) for n, d in self.gd.bloons.items()}
        best: tuple[float, int, int] | None = None
        best_xy: tuple[float, float] | None = None
        for b in obs.my_board.bloons or ():
            ok = False
            for t, r, camo_ok in reach:
                if b.camo and not camo_ok:
                    continue
                dx, dy = float(b.x) - float(t.x), float(b.y) - float(t.y)
                if dx * dx + dy * dy <= r * r:
                    ok = True
                    break
            if not ok:
                continue
            key = (float(b.route_length) - float(b.distance), -rbe_of.get(b.type_name, 0), int(b.id))
            if best is None or key < best:
                best, best_xy = key, (float(b.x), float(b.y))
        return best_xy

    def point(self, obs: "Observation", tower: Any) -> tuple[float, float] | None:
        """The (unclamped) aim point of one own tower view (None: nothing in reach, keep the aim)."""
        return self.shared_point(obs, [tower])

    def shared_point(self, obs: "Observation", towers: Sequence[Any]) -> tuple[float, float] | None:
        """One point for ``towers`` (unclamped): the first bloon in reach of any, else the furthest reachable track
        point of the first tower that has one."""
        from bloonsim.engine.weapons import furthest_track_point

        hit = self._first_bloon(obs, towers)
        if hit is not None:
            return hit
        routes = self._side_routes(obs.my_board.map_side)
        for t in towers:
            reach, _ = self._tower_reach(t.type_name, t.p1, t.p2)
            pt = furthest_track_point(routes, float(t.x), float(t.y), reach)
            if pt is not None:
                return pt
        return None

    def _moved(self, pt: tuple[float, float], last: tuple[float, float] | None) -> bool:
        return last is None or (pt[0] - last[0]) ** 2 + (pt[1] - last[1]) ** 2 > self.min_move_px ** 2

    def __call__(self, obs: "Observation") -> list[SetAimPoint]:
        out: list[SetAimPoint] = []
        manual = [tv for tv in obs.my_board.towers or () if tv.kind == "tower" and tv.targeting in MANUAL_MODES]
        if manual and follow_aircraft(obs, self.gd):
            self.held += 1
            return out
        passive = [tv for tv in manual if tv.targeting == PASSIVE]
        if not passive:
            self.shared, self.passive_ids = None, frozenset()
        else:
            raw = self.shared_point(obs, passive)
            if raw is not None:
                pt = clamp_to_map(*raw)
                ids = frozenset(int(t.id) for t in passive)
                if self._moved(pt, self.shared) or not ids <= self.passive_ids:
                    target = next((t for t in passive
                                   if not in_footprint(self.gd, t.type_name, t.x, t.y, pt[0], pt[1])), None)
                    if target is not None:
                        self.shared, self.passive_ids = pt, ids
                        out.append(SetAimPoint(int(target.id), pt[0], pt[1]))
        live = set()
        for tv in manual:
            if tv.targeting != ACTIVE or not self.mortars:
                continue
            live.add(tv.id)
            raw = self.point(obs, tv)
            if raw is None:
                continue
            pt = clamp_to_map(*raw)
            if not self._moved(pt, self.sent.get(tv.id)):
                continue
            self.sent[tv.id] = pt
            out.append(SetAimPoint(tv.id, pt[0], pt[1]))
        for tid in [t for t in self.sent if t not in live]:  # sold towers
            del self.sent[tid]
        return out


def aim_policy(obs: "Observation", gd: "GameData", map_name: str,
               state: AimPolicy | None = None) -> list[SetAimPoint]:
    """Functional form: ``state`` keeps the last points between decisions (a fresh one emits every point)."""
    pol = state if state is not None else AimPolicy(gd, map_name)
    return pol(obs)
