"""Aircraft flight: ``CAircraft``, ``CAircraftManager``, ``CLaunchAircraftTask`` (ES §6.3a).  [RE-AIR]

Everything here was read from the 6.24 binary (static analysis; addresses in the comments) and runs in float32.

* **Flight modes** (``+0x340``; ``CFlagStringConvertor`` category, ``CTowerFactory::CTowerFactory`` 0x100036b94):
  FollowPath 1, Patrol 2, FollowPlayer 4, LockInPlace 8, RedeployTower 0x10, Pursuit 0x20. ``InitialFlightMode``
  defaults to 1 (``CTowerFactory::Create`` 0x10009ab8c): the Ace, carrier planes, Phoenix and Supply Drop fly mode 1.
* **Per tick** (``CAircraftManager`` = ``CTowerManager::Process`` @0x10016de4c, aircraft in insertion order):
  ``CBaseTower::Process`` (weapons; then, while enabled, ``elapsed += dt`` and ``elapsed >= Duration`` sets the
  remove flag +0x184), then ``CAircraft::Process`` @0x10029e278 (drops a popped curve / pursuit target) and
  ``UpdateMotion`` @0x10029e2dc (always), then removal when +0x184 is set (same tick).
* **FollowPath** (mode 1): curve flight when +0x438 (``UseTargetPath``: carrier planes), else ``UpdateMotionOnPath``
  @0x10029f142 / ``UpdateMotionOffPath`` @0x10029f35c on a unit-scale ``CPath`` scaled by ``AircraftRadius``
  around a centre (+0x374). Paths come from ``CAircraftManager::GeneratePathPoints`` @0x1001015b4.
* **FollowPlayer / LockInPlace** (4 / 8): fly to the movement target +0x380 (the game sets it from the cursor in
  FollowPlayer, ``CAircraftManager::Input`` @0x100101ebc; the simulator sets it with ``TowerCommand``).
  **Patrol** (2): between two points, switching at d^2 < 400. **Pursuit** (0x20): a global First bloon.
  These share the generic move (0x10029eb12): ``step = min(|v|^2, speed) * dt * v/|v|``, clamped to the map.
* **RedeployTower** (0x10, the Heli x/4 Support Chinook): fly to a tower, pick it up, set it down at the drop point
  (:func:`redeploy`, :func:`_redeploy_motion`; docs/simulator/ida/redeploy.md).
* Rotation: ``CBaseTower+0xbc`` in degrees = direction angle + 90 (``TowerState.flags["rotation_deg"]``, the
  simulator's heading convention in degrees). Aircraft with ``RotatesToTarget`` turn towards their movement goal
  at 4.25 rad/s (``UpdateRotationToTarget`` @0x10029fa6a, called by every mode but FollowPath after the move; no
  turn while the goal is closer than d^2 7000). A placed tower's list aircraft start at 90
  (``tower_placement::make_tower`` -> ``CBaseTower::SetAircraftAngle(90)`` @0x1002b21e2); launched ones at 0 and
  their path / curve flight sets it every tick. 0 = facing up, clockwise (the sprite rotation).
* Coordinates: the simulator's side frame (0..240 x 0..320) stands for the map rect ``CMap+0x68``.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.engine.towers import TowerState

# ---- constants (float32 values read from the binary) ----------------------------------------------------------------
PI_F = 3.1415927410125732  # @0x100b1205c
TWO_PI_F = 6.2831854820251465  # @0x100b1119c
#: [RE-AIR] CONFIRMED @0x100b10800: CAircraftManager::Add / AddTowerBeingPlaced set the movement target to pos + (0, -15)
MOVE_TARGET_OFFSET_Y = -15.0
#: [RE-AIR] CONFIRMED UpdateMotion 0x10029e3ac-0x10029e417: pursuit stand-off 40 (@0x100b0f09c), clamp(40 - d, 0.1f, 0.5)
#: in double, offset = f32(1/c) * 4.8f (@0x100b19b68) added to both components of the vector to the bloon
PURSUIT_STANDOFF = 40.0
PURSUIT_CLAMP_LO = 0.10000000149011612  # 0x3fb99999a0000000 = (double)0.1f
PURSUIT_CLAMP_HI = 0.5
PURSUIT_FACTOR = 4.800000190734863
#: [RE-AIR] CONFIRMED @0x100b19b64: patrol / redeploy "reached" test d^2 < 400
PATROL_REACHED_D2 = 400.0
#: [RE-AIR] CONFIRMED AvoidOtherAircraft @0x10029f8f8: neighbours with d^2 < 7000 (@0x100b19b78) push by 100*d/|d|^2
#: (@0x100b140f0), averaged, x35 (@0x100b19b90) x dt
AVOID_D2 = 7000.0
AVOID_PUSH = 100.0
AVOID_GAIN = 35.0
#: [RE-AIR] CONFIRMED UpdateRotationToTarget @0x10029fa6a: max turn 4.25 rad/s (@0x100b19b7c), none when d^2 < 7000
TURN_RATE = 4.25
#: [fix-air] CONFIRMED tower_placement::make_tower 0x100539fcb: SetAircraftAngle(90.0f @0x100b0f0cc) on placement
PLACED_AIRCRAFT_ANGLE = 90.0
#: [RE-AIR] CONFIRMED GenerateCurveToTarget @0x10029df00: (200, -50) @0x100b19b80, +-200 @0x100b107cc / @0x100b107c8
CURVE_OUT = (200.0, -50.0)
CURVE_SIDE = 200.0
#: [RE-AIR] CONFIRMED FindTargetFromParentMode @0x10029de16: Last / Close search radius 1000 (@0x100b11194)
PARENT_MODE_RANGE = 1000.0
#: [RE-AIR] CONFIRMED UpdateMotionOffPath @0x10029f35c constants (0.02 @0x100b19b6c, 75 @0x100b1170c,
#: 0.6 @0x100b107f8, 0.0533333 @0x100b19b74 per tick, 1.5 @0x100b0f130, 0.05 @0x100b1080c, 45 deg @0x100b0dfc8)
OFF_NEAR = 0.019999999552965164
OFF_SLOW_DIST = 75.0
OFF_MIN_BLEND = 0.6000000238418579
OFF_TURN = 0.0533333346247673
OFF_JOIN_D2 = 1.5
OFF_JOIN_ANGLE = 0.05000000074505806
OFF_SEARCH_DEG = 45.0
INV_2_31 = 4.656612873077393e-10  # tower-RNG unit (CLaunchAircraftTask::GeneratePathNode @0x1003e509e)

FOLLOW_PATH, PATROL, FOLLOW_PLAYER, LOCK_IN_PLACE, REDEPLOY, PURSUIT = 1, 2, 4, 8, 0x10, 0x20
MODE_BITS: dict[str, int] = {"FollowPath": FOLLOW_PATH, "Patrol": PATROL, "FollowPlayer": FOLLOW_PLAYER,
                             "LockInPlace": LOCK_IN_PLACE, "RedeployTower": REDEPLOY, "Pursuit": PURSUIT}
MODE_NAMES: dict[int, str] = {v: k for k, v in MODE_BITS.items()}
#: [tv-bucc] CONFIRMED (trace btdb_20261017_001524_p99111_m1): the game (world) position of each side frame's (0, 0)
#: is the CMap+0x68 side rect's (left, top), recorded (16, 0) / (256, 0): two 240-wide fields centred on the
#: 512-wide logical screen. A launched carrier plane starts at world (0, 0) (= -LOGICAL_ORIGIN in the side frame,
#: ``aircraft_launch_position``): its first curve step from there sets the rotation that aims its first
#: ForwardFiring strafe (trace tick 2556: heading atan2(228.34, 376.69) = 31.22 deg, exact). The carrier's curve
#: "length" (distance from the world origin, CCubicBezier::UpdateCache @0x100705fae) uses the same origin.
LOGICAL_ORIGIN = {"left": (16.0, 0.0), "right": (256.0, 0.0)}


def _origin(side: Any) -> tuple[float, float]:
    """The field's world origin (``constants.FIELD_ORIGIN``, = ``LOGICAL_ORIGIN``)."""
    return LOGICAL_ORIGIN.get(getattr(side, "map_side", ""), (0.0, 0.0))


def _wadd(v: float, d: float, o: float) -> float:
    """[tv2-ace] ``v + d`` rounded the way the game rounds it: the game keeps aircraft positions in world coordinates
    (side-local + field origin), so the float32 sum is taken there and moved back (both conversions exact for a
    position that came from a world value). Real trace (wattle_resorts, Ace 623/625 on the right field): every
    plane position then matches the MultiFire / dart spawn points bit for bit (side-local sums were 1 ulp off).
    ``f32.world_add``: far off-field (world value below half the origin) the side-local sum is kept."""
    from bloonsim.f32 import world_add

    return world_add(v, d, o)


def _div(a: float, b: float) -> float:
    """float32 division with IEEE results for a zero divisor (the game divides without checks)."""
    if b == 0.0:
        if a == 0.0 or math.isnan(a):
            return math.nan
        return math.copysign(math.inf, a) * math.copysign(1.0, b)
    return f32(a / b)


def _sqrt(x: float) -> float:
    return f32(math.sqrt(x)) if x >= 0.0 else math.nan


def _atan2(y: float, x: float) -> float:
    return f32(math.atan2(y, x))


def _wrap_0_2pi(a: float) -> float:
    return f32(a + TWO_PI_F) if a < 0.0 else a


def _deg_to_rad(d: float) -> float:
    """``MATHS::DegToRad`` @0x1007db0ff: f32(d * pi) / 180."""
    return f32(f32(d * PI_F) / 180.0)


def _rad_to_deg(r: float) -> float:
    """``MATHS::RadToDeg`` @0x1007db119: f32(r * 180) / pi."""
    return f32(f32(r * 180.0) / PI_F)


def _wrap_pm_pi(a: float) -> float:
    while -PI_F > a:
        a = f32(a + TWO_PI_F)
    while a > PI_F:
        a = f32(a - TWO_PI_F)
    return a


def _bring_near(x: float, ref: float) -> float:
    """``while ref - pi > x: x += 2pi; while x > ref + pi: x -= 2pi`` (float32 bounds computed once)."""
    lo = f32(-PI_F + ref)
    while lo > x:
        x = f32(x + TWO_PI_F)
    hi = f32(ref + PI_F)
    while x > hi:
        x = f32(x - TWO_PI_F)
    return x


def angle_from_dir(dx: float, dy: float) -> float:
    """Rotation (+0xbc) for a direction: RadToDeg(atan2 wrapped to [0, 2pi)) + 90 (curve flight 0x10029e520,
    ``CWeapon::RotateToFaceTarget`` @0x10036cee6)."""
    return f32(_rad_to_deg(_wrap_0_2pi(_atan2(dy, dx))) + 90.0)


def heading_from_rotation(rot: float) -> float:
    """Simulator heading (radians, 0 = up, clockwise) of the game direction DegToRad(rot - 90) (0 = +x)."""
    return _deg_to_rad(f32(f32(rot) - 90.0)) + math.pi / 2.0


def set_rotation(t: "TowerState", rot: float) -> None:
    """``SetAngle`` (vfunc +0xc8): keeps the game value; ``facing`` (simulator heading, radians) follows it for the
    Arc target mode (``CBaseTower::FindTarget`` 0x1002b3441 uses DegToRad(rot - 90))."""
    t.flags["rotation_deg"] = rot
    t.flags["facing"] = heading_from_rotation(rot)


# ---- unit flight paths (CAircraftManager::GeneratePathPoints @0x1001015b4) -------------------------------------------

def _loop(start: float, step: float, scale: float, ox: float, oy: float, n: int = 201) -> list[tuple[float, float]]:
    pts = []
    a = f32(start)
    for _ in range(n):
        rad = f32(f32(a / 180.0) * PI_F)
        s, c = f32(math.sin(rad)), f32(math.cos(rad))  # __sincosf_stret
        pts.append((f32(f32(c * scale) + ox), f32(f32(s * scale) + oy)))
        a = f32(a + step)
    return pts


@dataclass(frozen=True, slots=True)
class FlightPath:
    """One ``CPath`` polyline with its float32 cumulative lengths (``CSparseGraph::AddNode`` @0x100233364)."""

    pts: tuple[tuple[float, float], ...]
    cum: tuple[float, ...]

    @classmethod
    def from_points(cls, pts: list[tuple[float, float]]) -> "FlightPath":
        cum = [0.0]
        acc = 0.0
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            dx, dy = f32(x1 - x0), f32(y1 - y0)
            acc = f32(acc + _sqrt(f32(f32(dx * dx) + f32(dy * dy))))
            cum.append(acc)
        return cls(tuple(pts), tuple(cum))

    @property
    def length(self) -> float:
        return self.cum[-1]

    def move(self, d: float) -> tuple[tuple[float, float], tuple[float, float]]:
        """``CPath::Move`` @0x1002405fa: (direction p_hi - p_lo, not normalised; position). hi = first index with
        cum >= d, lo = last index with cum < d (``LocatePositionOnPath`` @0x10024040a); lo = hi at the start or past
        the end, then the direction is (0, 0)."""
        n = len(self.pts)
        if d > self.cum[-1]:
            lo = hi = n - 1
        else:
            hi = bisect_left(self.cum, d)
            lo = hi - 1 if hi > 0 else 0
        if lo == hi:
            return (0.0, 0.0), self.pts[lo]
        (x0, y0), (x1, y1) = self.pts[lo], self.pts[hi]
        dx, dy = f32(x1 - x0), f32(y1 - y0)
        t = f32(f32(d - self.cum[lo]) / f32(self.cum[hi] - self.cum[lo]))
        return (dx, dy), (f32(x0 + f32(t * dx)), f32(y0 + f32(t * dy)))

    def nearest_by_heading(self, px: float, py: float, heading_deg: float, tol_deg: float
                           ) -> tuple[tuple[float, float], tuple[float, float]]:
        """``CPath::GetNearestPointOnPath(p, outPt, outDir, heading, tol)`` @0x1002400ae (path space)."""
        h = _deg_to_rad(heading_deg)
        tol = _deg_to_rad(tol_deg)
        pts = self.pts
        n = len(pts)
        out_pt = pts[0]
        out_dir = (f32(pts[1][0] - pts[0][0]), f32(pts[1][1] - pts[0][1]))
        best = f32(f32(f32(pts[0][0] - px) ** 2) + f32(f32(pts[0][1] - py) ** 2))
        for i in range(n):
            xi, yi = pts[i]
            d2 = f32(f32(f32(xi - px) ** 2) + f32(f32(yi - py) ** 2))
            if best >= d2:
                j1, j0 = (i + 1, i) if i != n - 1 else (i, i - 1)
                vx, vy = f32(pts[j1][0] - pts[j0][0]), f32(pts[j1][1] - pts[j0][1])
                ln = _sqrt(f32(f32(vx * vx) + f32(vy * vy)))
                vx, vy = (vx, vy) if ln == 0.0 else (f32(vx / ln), f32(vy / ln))
                a = _wrap_0_2pi(_atan2(vy, vx))
                a = _bring_near(a, h)
                if tol > abs(f32(a - h)):
                    out_pt, out_dir, best = (xi, yi), (vx, vy), d2
        return out_pt, out_dir

    def nearest_distance(self, px: float, py: float) -> float:
        """``CPath::GetNearestPointOnPath(p, dist, along, dir, bool)`` @0x10023fd7c: closest point on each segment
        (a later segment wins ties); returns the distance along the path."""
        best_d2 = 3.4028234663852886e38
        along = 0.0
        pts, cum = self.pts, self.cum
        for i in range(len(pts) - 1):
            (ax, ay), (bx, by) = pts[i], pts[i + 1]
            dx, dy = f32(bx - ax), f32(by - ay)
            ll = f32(f32(dx * dx) + f32(dy * dy))
            t = 0.0 if ll == 0 else f32(f32(f32(f32(px - ax) * dx) + f32(f32(py - ay) * dy)) / ll)
            t = min(max(t, 0.0), 1.0)
            cx, cy = f32(ax + f32(dx * t)), f32(ay + f32(dy * t))
            ex, ey = f32(cx - px), f32(cy - py)
            d2 = f32(f32(ex * ex) + f32(ey * ey))
            if best_d2 >= d2:
                best_d2 = d2
                seg = _sqrt(ll)
                part = _sqrt(f32(f32(f32(cx - ax) ** 2) + f32(f32(cy - ay) ** 2)))
                frac = f32(part / seg) if seg != 0 else 0.0
                along = f32(cum[i] + f32(f32(cum[i + 1] - cum[i]) * frac))
        return along


_UNIT_PATHS: tuple[FlightPath, ...] | None = None


def unit_paths() -> tuple[FlightPath, ...]:
    """Graph nodes 0..2 (CONFIRMED @0x1001015b4): 0 = vertical figure-8 (circle above first), 1 = horizontal
    figure-8, 2 = circle of radius 0.75. Angles step by 1.8f degrees, 201 points per loop."""
    global _UNIT_PATHS
    if _UNIT_PATHS is None:
        st = 1.7999999523162842
        p0 = _loop(90.0, -st, 0.5, 0.0, -0.5) + _loop(270.0, st, 0.5, 0.0, 0.5)
        p1 = _loop(180.0, -st, 0.5, 0.5, 0.0) + _loop(0.0, st, 0.5, -0.5, 0.0)
        p2 = [(f32(x), f32(y)) for x, y in _loop(0.0, st, 0.75, 0.0, 0.0)]
        _UNIT_PATHS = tuple(FlightPath.from_points(p) for p in (p0, p1, p2))
    return _UNIT_PATHS


# ---- state -------------------------------------------------------------------------------------------------------------

_UD = {"digest": "unless_default"}


@dataclass(slots=True)
class AirState:
    """The ``CAircraft`` fields the simulation needs (offsets in the comments)."""

    mode: int = FOLLOW_PATH  # +0x340
    prev_mode: int = FOLLOW_PATH  # +0x344
    path_index: int = 0  # +0x360 (DefaultFlightPath)
    on_path: bool = True  # +0x364 (constructor 1)
    dist: float = 0.0  # +0x368 path distance (path units) / curve distance
    vel: tuple[float, float] = (0.0, 0.0)  # +0x36c unit direction on the path
    centre: tuple[float, float] = (0.0, 0.0)  # +0x374
    terminate_at_end: bool = False  # +0x37c TerminateAtEndOfPath
    move_target: tuple[float, float] = (0.0, 0.0)  # +0x380
    patrol: tuple[tuple[float, float], tuple[float, float]] = ((0.0, 0.0), (0.0, 0.0))  # +0x3b0 / +0x3b8
    patrol_idx: int = 0  # +0x3c0
    pursuit: int | None = None  # +0x408 bloon id
    use_target_path: bool = False  # +0x438
    curve_idx: int = 0  # +0x43c
    curves: tuple[Any, ...] = ()  # +0x440: per curve (300 cached points, length)
    curve_target: int | None = None  # +0x458 bloon id
    join_t: tuple[float, float] = (0.0, 0.0)  # +0x478 off-path target point
    join_d: tuple[float, float] = (0.0, 0.0)  # +0x480 off-path target tangent (path space)
    custom_path: FlightPath | None = None  # UseCustomPath (Supply Drop): world points, centre 0, radius 1
    has_path: bool = True  # +0x358 != null
    elapsed: float = 0.0  # +0x180 (Duration)
    remove: bool = False  # +0x184
    # [redeploy] the RedeployTower flight (mode 0x10); digested only when set
    carry_id: int = field(default=0, metadata=_UD)  # +0x388 the carried tower's id
    drop: tuple[float, float] = field(default=(0.0, 0.0), metadata=_UD)  # +0x38c the drop point
    carrying: bool = field(default=False, metadata=_UD)  # +0x394 picked up, flying to the drop point
    waiting: bool = field(default=False, metadata=_UD)  # +0x395 the pick-up wait runs
    wait: float = field(default=0.0, metadata=_UD)  # +0x398 the wait timer
    #: +0x3a0 the drop area's map mask modifier (an entry of SideState.mask_mods)
    mask_mod: tuple | None = field(default=None, metadata=_UD)
    #: +0x3a8 the carried tower's +0x146 (can be upgraded) before the flight
    saved_flag: bool = field(default=True, metadata=_UD)


def state(t: "TowerState") -> AirState | None:
    st = t.flags.get("air")
    return st if isinstance(st, AirState) else None


def restore_flight(t: "TowerState", *, mode: int, path_index: int, on_path: bool, dist: float,
                   vel: tuple[float, float]) -> AirState | None:
    """[m15-r26] Put an imported aircraft back on its recorded flight state (the recorder's v4 aircraft record:
    ``mode`` +0x340, ``path_index`` +0x360, ``on_path`` +0x364, ``dist`` +0x368, ``vel_x/y`` +0x36c). An aircraft
    created by the importer starts a fresh :class:`AirState` (``dist`` 0, ``vel`` 0): its first :func:`_on_path`
    step then places it at the path's start point, a jump from the recorded position (e10_match15_ceramic slot 0,
    frame 36012: the Ace plane at (57.7, 112.8), ``dist`` 2.34 on path 0, was at (156.7, 160.1) 30 ticks later in
    the fork while the game's plane flew (70.9, 152.2)), so its dart rings cross the track at the wrong times (the
    sim's darts hit the round-26 Ceramics 20 times by 36168 against the game's 9 pierce drops by 36200). Returns
    the state, or None for a tower without one (no change)."""
    st = state(t)
    if st is None:
        return None
    st.mode = int(mode)
    st.path_index = int(path_index)
    st.on_path = bool(on_path)
    st.dist = f32(float(dist))
    st.vel = (f32(float(vel[0])), f32(float(vel[1])))
    return st


def _field(gd: "GameData", t: "TowerState", name: str, default: Any) -> Any:
    from bloonsim.engine.towers import tower_field

    try:
        v = tower_field(gd, t, name, default)
    except Exception:  # noqa: BLE001 - test doubles of GameData
        return default
    return default if v is None else v


def radius(gd: "GameData", t: "TowerState") -> float:
    return f32(float(_field(gd, t, "AircraftRadius", 0.0)))


def speed(gd: "GameData", t: "TowerState") -> float:
    """``+0x434``: the .tower value; a ``TowerUpgrade`` ``AircraftSpeed`` (Bigger Jets 120) overwrites it
    (``CTowerFactory::ApplyTowerUpgrade`` 0x1000a41ac)."""
    return f32(float(_field(gd, t, "AircraftSpeed", 0.0)))


def available_modes(gd: "GameData", t: "TowerState") -> set[int]:
    """``+0x460`` AvailableFlightModes; an upgrade ``FlightMode: Pursuit`` appends FollowPlayer, LockInPlace,
    Pursuit, Patrol (``ApplyTowerUpgrade`` 0x1000a4219-0x1000a47df; it does not switch the mode)."""
    out = {MODE_BITS[m] for m in (_field(gd, t, "AvailableFlightModes", ()) or ()) if m in MODE_BITS}
    fm = _field(gd, t, "FlightMode", None)
    if fm == "Pursuit":
        out |= {FOLLOW_PLAYER, LOCK_IN_PLACE, PURSUIT, PATROL}
    elif fm in MODE_BITS:
        out |= {FOLLOW_PLAYER, LOCK_IN_PLACE, PATROL, MODE_BITS[fm]}
    return out


def map_rect(side: "SideState") -> tuple[float, float, float, float]:
    """``CMap+0x68`` {left, right, top, bottom} in the side frame."""
    from bloonsim import constants as C

    return 0.0, float(C.SIDE_WIDTH), 0.0, float(C.SIDE_HEIGHT)


def _new_state(gd: "GameData", a: "TowerState") -> AirState:
    """``CTowerFactory::Create`` 0x10009aaa4-0x10009ad3c + ``Instantiate`` @0x10009f62b."""
    st = AirState()
    st.mode = MODE_BITS.get(str(_field(gd, a, "InitialFlightMode", "FollowPath")), FOLLOW_PATH)
    st.prev_mode = st.mode
    st.path_index = int(_field(gd, a, "DefaultFlightPath", 0))
    st.terminate_at_end = bool(_field(gd, a, "TerminateAtEndOfPath", False))
    a.flags["air"] = st
    a.flags["rotates_to_target"] = bool(_field(gd, a, "RotatesToTarget", False))
    a.flags.setdefault("rotation_deg", 0.0)
    return st


def set_flight_mode(a: "TowerState", st: AirState, mode: int, side: "SideState | None" = None,
                    gd: "GameData | None" = None) -> None:
    """``CAircraft::SetFlightMode(mode, true)`` @0x10029dd86 (the Pursuit event subscription is the per-tick
    first-child follow below). RedeployTower keeps the subscription (0x10029dd9a) and saves the carried tower's +0x146
    into +0x3a8, then clears it (``side`` given)."""
    st.mode = mode
    if mode not in (PURSUIT, REDEPLOY):
        st.pursuit = None
    if mode == REDEPLOY and side is not None and gd is not None:
        t = side.towers.get(st.carry_id)
        if t is not None:
            st.saved_flag = can_upgrade_flag(gd, t)
            t.flags["can_upgrade"] = False


def can_upgrade_flag(gd: "GameData", t: "TowerState") -> bool:
    """Tower +0x146 (tested by Can/UpgradeTowerFromTowerBoostActivation): ``flags["can_upgrade"]`` once a
    RedeployTower flight set it, else INFERRED true for a tower type with upgrade levels (RoadSpikes, farmers,
    pineapples have none); CCreateTowerTask::FireAt @0x1003b8980 sets it to 0 on every tower it creates (sentries,
    Shadow Double)."""
    v = t.flags.get("can_upgrade")
    if v is not None:
        return bool(v)
    tdef = gd.towers.get(t.type_name)
    return bool(t.kind != "subtower" and tdef is not None and getattr(tdef, "legal_combos", None))


# ---- creation ----------------------------------------------------------------------------------------------------------

def init_list_aircraft(side: "SideState", gd: "GameData", ctx: "StepContext", parent: "TowerState",
                       a: "TowerState") -> None:
    """``CTowerFactory::AddAircraft`` @0x1000a00ac, ``CAircraftManager::AddTowerBeingPlaced`` / ``Add``,
    ``tower_placement::complete_placement`` @0x10053daf3 -> ``CBaseTower::SetupAircraft`` @0x1002b415e: the plane
    starts at the runway / helipad, movement target = pos + (0, -15), ``Init`` (SetFlightMode), then
    ``GeneratePath(parent position)``: centre = the runway, path ``DefaultFlightPath``, on the path at distance 0."""
    st = _new_state(gd, a)
    a.x, a.y = f32(parent.x), f32(parent.y)
    # [fix-air] CONFIRMED tower_placement::make_tower 0x100539fcb-0x100539fd6 (and the remote placement,
    # CNetworkGameController::HandleEvent<15> 0x10021c574-0x10021c57f): CBaseTower::SetAircraftAngle(90) @0x1002b21e2
    # sets every list aircraft's +0xbc to 90 (SetAngle, vfunc +0xc8). Real trace btdb_20261017_213437 (HeliPilot):
    # angle 90.0 from the first frame until the first turn (tick 695). Launched aircraft keep the CBaseTower 0.
    set_rotation(a, PLACED_AIRCRAFT_ANGLE)
    st.move_target = (a.x, f32(a.y + MOVE_TARGET_OFFSET_Y))
    set_flight_mode(a, st, st.mode)
    st.centre = (f32(parent.x), f32(parent.y))
    st.patrol = ((a.x, a.y), (a.x, a.y))


def _lerp(a: float, b: float, t: float) -> float:
    """``MATHS::lerp`` @0x1007db145: a + (b - a) * t."""
    return f32(a + f32(f32(b - a) * t))


def _rng_unit(state_: int) -> float:
    return f32(f32(float(state_)) * INV_2_31)


def launch(task: "TaskSpec", tctx: "TaskContext") -> "TowerState | None":
    """``CLaunchAircraftTask::FireAt`` @0x1003e49d8 + ``InitialiseAircraft`` @0x1003e4b90 (ReadTask
    0x1000b4c5b-0x1000b5250: MaxAircraft default -1, PathIndex 0, UseTargetPath false)."""
    from bloonsim.engine.towers import create_tower
    from bloonsim.rng import minstd_next

    p = task.params
    parent = tctx.tower
    ctx, side, gd = tctx.ctx, tctx.side, tctx.gd
    if parent is None or not p.get("Aircraft"):
        ctx.report_unimplemented("LaunchAircraft")
        return None
    from bloonsim.engine.subtowers import tower_ref_name

    type_name = tower_ref_name(p["Aircraft"])
    xmin, xmax, ymin, ymax = map_rect(side)
    if p.get("PathOrigin") is not None:
        ox, oy = (float(v) for v in p["PathOrigin"])
        pos = (_lerp(xmin, xmax, f32(ox)), _lerp(ymin, ymax, f32(oy)))
    else:
        pos = (f32(tctx.origin[0]), f32(tctx.origin[1]))
    # MaxAircraft counts every aircraft of the user tower (+0x128 size), any type
    max_n = int(p.get("MaxAircraft", -1))
    n_air = sum(1 for c in parent.children if (t := side.towers.get(c)) is not None and t.kind == "aircraft")
    if max_n != -1 and max_n <= n_air:
        return None
    kw = {}
    import inspect

    if "own_definition" in inspect.signature(create_tower).parameters:
        kw["own_definition"] = True
    a = create_tower(side, gd, ctx, type_name, parent.x, parent.y, owner=parent.owner, price_paid=0.0,
                     kind="aircraft", parent_id=parent.id, **kw)
    if a.id not in parent.children:
        parent.children.append(a.id)
    st = _new_state(gd, a)
    # +0x260: the plane inherits the user tower's camo detection (FireAt 0x1003e4a4b)
    from bloonsim.engine import modifiers
    from bloonsim.engine.towers import tower_field

    if modifiers.has_flag(parent, "CanTargetCamo", bool(tower_field(gd, parent, "CanTargetCamo", False))):
        a.flags["can_target_camo"] = True
    # constructor position: never set before the first UpdateMotion (UnknownsConfig.aircraft_launch_position)
    if ctx.unknowns.aircraft_launch_position == "world_origin":
        lx, ly = LOGICAL_ORIGIN.get(getattr(side, "map_side", "left"), (0.0, 0.0))
        a.x, a.y = f32(-lx), f32(-ly)
    else:
        ctx.report_unknown("aircraft_launch_position", ctx.unknowns.aircraft_launch_position)
    st.move_target = (a.x, f32(a.y + MOVE_TARGET_OFFSET_Y))
    # one MINSTD step on the user tower, copied to the plane (+1 if 0) (0x1003e4c2f)
    parent.rng_state = minstd_next(parent.rng_state)
    a.rng_state = parent.rng_state if parent.rng_state != 0 else 1
    if p.get("Path"):
        pts = []
        for e in p["Path"]:  # GeneratePathNode @0x1003e509e: two user-tower draws per entry
            (x0, x1), (y0, y1) = e
            parent.rng_state = minstd_next(parent.rng_state)
            u1 = _rng_unit(parent.rng_state)
            parent.rng_state = minstd_next(parent.rng_state)
            u2 = _rng_unit(parent.rng_state)
            fx, fy = _lerp(f32(float(x0)), f32(float(x1)), u1), _lerp(f32(float(y0)), f32(float(y1)), u2)
            pts.append((f32(f32(fx * f32(xmax - xmin)) + xmin), f32(f32(fy * f32(ymax - ymin)) + ymin)))
        st.custom_path = FlightPath.from_points(pts)
        st.centre = (0.0, 0.0)
    elif p.get("UseTargetPath"):
        st.use_target_path = True
    else:
        st.centre = pos  # GeneratePath(task.GetXY())
    set_flight_mode(a, st, st.mode)  # Init @0x10029dc5a
    if st.use_target_path:
        tgt = find_target_from_parent_mode(side, gd, ctx, a)
        st.curve_target = tgt
        if tgt is not None:
            generate_curve_to_target(side, gd, a, st, parent, tgt)
    if not p.get("Path") and not p.get("UseTargetPath"):
        switch_to_path(st, int(p.get("PathIndex", 0)), True)
    return a


def switch_to_path(st: AirState, idx: int, on_path: bool) -> None:
    """``CAircraft::SwitchToPath`` @0x10029f014 (the path distance is kept)."""
    st.path_index = idx
    st.on_path = on_path
    st.join_t = (0.0, 0.0)
    st.join_d = (0.0, 0.0)
    st.has_path = True


def _path(st: AirState) -> FlightPath | None:
    if st.custom_path is not None:
        return st.custom_path
    paths = unit_paths()
    return paths[st.path_index] if 0 <= st.path_index < len(paths) else None


# ---- targets -------------------------------------------------------------------------------------------------------------

def _live_row(side: "SideState", ctx: "StepContext", bid: int | None) -> int | None:
    """The bloon's row; None when it is gone (escaped, popped, regrown). A popped pursuit target is dropped, not
    passed to its first child: ``SPursuitInfo::HandleEvent(CBloonPoppedEvent)`` @0x1002b07a4 would redirect it, but
    ``CAircraft::Process`` has already cleared the flagged target (audit item 1: 59 of 59 and 70 of 70 pursuit changes
    in the traces are step-0 re-picks). A regrown target is redirected by :func:`on_bloon_upgraded`."""
    from bloonsim.engine.targeting import row_of

    if bid is None:
        return None
    b = side.bloons
    r = row_of(side, bid)
    if r is None or not bool(b.alive[r]) or bool(b.popped[r]):
        return None
    return r


def on_bloon_upgraded(side: "SideState", old: int, new: int) -> None:
    """[p-pursuit] ``SPursuitInfo::HandleEvent(CBloonUpgradedEvent)`` @0x1002b07d4: an aircraft whose pursuit target
    (+0x408) is the bloon that just regrew follows the new bloon (``CBloonManager::UpgradeBloon`` sends the event
    with the new bloon at +0x10). Session P tick 16809 (field 1): the pursued regrow Yellow 4359 regrew into Pink 4429
    in the bloon phase and the Heli's step that tick is toward 4429's new position (0.1136, -1.9968), not a step-0
    re-pick (the regrown bloon is not flagged popped, so ``CAircraft::Process`` never drops it first)."""
    for t in side.towers.values():
        if t.kind != "aircraft":
            continue
        st = state(t)
        if st is not None and st.pursuit == old:
            st.pursuit = new


def find_target_from_parent_mode(side: "SideState", gd: "GameData", ctx: "StepContext",
                                 a: "TowerState") -> int | None:
    """``CAircraft::FindTargetFromParentMode`` @0x10029de16 (jump table 0x10029dee0), the user tower's mode:
    First -> ``GetFirstBloon()`` (global), Last / Close -> within 1000 of the parent, Strong -> the global
    ``GetStrongestBloon()`` @0x100109400 (``targeting.scan_strength_grid``); anything else -> none."""
    from bloonsim.engine import targeting as T

    import numpy as np

    parent = side.towers.get(a.parent_id) if a.parent_id is not None else None
    if parent is None:
        return None
    mode = parent.targeting or "First"
    if mode in ("First", "Strong"):
        # [fix-air] jump table 0x10029dee0: First -> GetFirstBloon() @0x10010837a (the by-distance grid scan,
        # every cell), Strong -> GetStrongestBloon() @0x100109400 (the strength-grid scan), as the getters walk
        rows = T.rows_in_range(side, gd, ctx, parent.x, parent.y, math.inf, camo_ok=True, underground_ok=True)
        if rows.size == 0:
            return None
        g = T.get_grid(side, gd, ctx)
        ok = np.zeros(g.n, dtype=np.bool_)
        ok[rows[rows < g.n]] = True
        row = (T.scan_strength_grid(side, gd, ctx, g, ok) if mode == "Strong"
               else T.scan_distance_grid(side, gd, ctx, g, ok, "First", None))
        return None if row is None else int(side.bloons.id[row])
    if mode in ("Last", "Close"):
        rows = T.rows_in_range(side, gd, ctx, parent.x, parent.y, PARENT_MODE_RANGE, camo_ok=True,
                               underground_ok=True)
        return T.find_target(side, gd, ctx, rows, mode, (parent.x, parent.y))
    return None


def _bez_cache(c: tuple[tuple[float, float], ...], origin: tuple[float, float]) -> tuple[Any, float]:
    """``CCubicBezier::UpdateCache`` @0x100705fae: B(i/300), i = 0..299; length = the summed change of the distance
    from the logical origin (``GetLength`` @0x10070636c = L[299] - L[0])."""
    from bloonsim.engine.projectiles import _bez_pt

    ox, oy = origin
    pts = []
    run = prev = 0.0
    first = None
    for i in range(300):
        # [tv-bucc] ``c`` is in world coordinates (as in the game): the point is evaluated there and moved back to
        # the side frame (exact: the subtraction of the field origin loses no bits)
        wx, wy = _bez_pt(c, f32(f32(float(i)) / 300.0))
        pts.append((f32(wx - ox), f32(wy - oy)))
        mag = _sqrt(f32(f32(wx * wx) + f32(wy * wy)))
        run = f32(abs(f32(mag - prev)) + run)
        prev = mag
        if first is None:
            first = run
    return tuple(pts), f32(run - (first or 0.0))


def generate_curve_to_target(side: "SideState", gd: "GameData", a: "TowerState", st: AirState,
                             parent: "TowerState", tgt: int) -> None:
    """``CAircraft::GenerateCurveToTarget`` @0x10029df00: L = the user tower's launch position, T = the target now.
    C1 = (L, L + (200, -50), (T.x + 200, T.y), T); C2 = (T, (T.x - 200, T.y), (L.x - 200, L.y), L)."""
    from bloonsim.engine.targeting import row_of

    r = row_of(side, tgt)
    if r is None:
        st.curves = ()
        return
    # [tv-bucc] the game builds and evaluates the curves in world coordinates (side frame + field origin): float32
    # rounding of the control points and of the cached points differs from a side-frame evaluation, and the
    # plane's rotation (the direction between consecutive cached points) aims its ForwardFiring strafe
    origin = LOGICAL_ORIGIN.get(getattr(side, "map_side", "left"), (0.0, 0.0))
    ox, oy = origin
    lx, ly = f32(f32(parent.x) + ox), f32(f32(parent.y) + oy)
    tx, ty = f32(f32(float(side.bloons.x[r])) + ox), f32(f32(float(side.bloons.y[r])) + oy)
    c1 = ((lx, ly), (f32(lx + CURVE_OUT[0]), f32(ly + CURVE_OUT[1])), (f32(tx + CURVE_SIDE), ty), (tx, ty))
    c2 = ((tx, ty), (f32(tx - CURVE_SIDE), ty), (f32(lx - CURVE_SIDE), ly), (lx, ly))
    st.curves = (_bez_cache(c1, origin), _bez_cache(c2, origin))


# ---- motion --------------------------------------------------------------------------------------------------------------

def _aircraft_list(side: "SideState") -> list["TowerState"]:
    return [t for t in side.towers.values() if t.kind == "aircraft"]


def avoid_other_aircraft(side: "SideState", a: "TowerState", dt: float) -> None:
    """``CAircraft::AvoidOtherAircraft`` @0x10029f8f8 (every aircraft of this field, manager order)."""
    lst = _aircraft_list(side)
    if len(lst) < 2:
        return
    ax_, ay_ = 0.0, 0.0
    n = 0
    for o in lst:
        if o is a:
            continue
        dx, dy = f32(a.x - o.x), f32(a.y - o.y)
        len2 = f32(f32(dx * dx) + f32(dy * dy))
        if AVOID_D2 > len2:
            ln = _sqrt(len2)
            ux, uy = (dx, dy) if ln == 0.0 else (_div(dx, ln), _div(dy, ln))
            ln2 = _sqrt(len2)
            ax_ = f32(ax_ + _div(f32(ux * AVOID_PUSH), ln2))
            ay_ = f32(ay_ + _div(f32(uy * AVOID_PUSH), ln2))
            n += 1
    if n:
        cn = f32(float(n))
        fx = f32(dt * f32(_div(ax_, cn) * AVOID_GAIN))
        fy = f32(dt * f32(_div(ay_, cn) * AVOID_GAIN))
        ox, oy = _origin(side)
        a.x, a.y = _wadd(a.x, fx, ox), _wadd(a.y, fy, oy)  # MoveXY (world coordinates)


def _goal_vector(side: "SideState", ctx: "StepContext", a: "TowerState", st: AirState) -> tuple[float, float] | None:
    """The vector UpdateRotationToTarget turns to (Patrol / FollowPlayer / LockInPlace / Pursuit), else None."""
    if st.mode == PATROL:
        px, py = st.patrol[1 if st.patrol_idx != 0 else 0]
        return f32(px - a.x), f32(py - a.y)
    if st.mode in (FOLLOW_PLAYER, LOCK_IN_PLACE):
        return f32(st.move_target[0] - a.x), f32(st.move_target[1] - a.y)
    if st.mode == PURSUIT and st.pursuit is not None:
        r = _live_row(side, ctx, st.pursuit)
        if r is not None:
            return f32(float(side.bloons.x[r]) - a.x), f32(float(side.bloons.y[r]) - a.y)
    return None


def update_rotation_to_target(side: "SideState", ctx: "StepContext", a: "TowerState", st: AirState, dt: float) -> None:
    """``CAircraft::UpdateRotationToTarget`` @0x10029fa6a (only with RotatesToTarget, tower+0x261)."""
    if not a.flags.get("rotates_to_target"):
        return
    m = f32(dt * TURN_RATE)
    v = _goal_vector(side, ctx, a, st) or (0.0, 0.0)
    len2 = f32(f32(v[0] * v[0]) + f32(v[1] * v[1]))
    if len2 < AVOID_D2:
        m = 0.0
    tgt = _wrap_0_2pi(_atan2(v[1], v[0]))
    rot = f32(float(a.flags.get("rotation_deg", 0.0)))
    cur = _deg_to_rad(f32(rot - 90.0))
    d = _wrap_pm_pi(f32(tgt - cur))
    neg = -m
    d = m if m < d else (neg if neg > d else d)  # maxss(-m, d), then m when m < d
    new = _wrap_pm_pi(f32(cur + d))
    set_rotation(a, f32(_rad_to_deg(new) + 90.0))


def _generic_move(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState", st: AirState,
                  v: tuple[float, float], dt: float) -> None:
    """UpdateMotion 0x10029eb12-0x10029ebeb: step = min(|v|^2, speed) * (dt * v/|v|), ClampPointToBounds, then
    UpdateRotationToTarget."""
    spd = speed(gd, a)
    if st.mode == PURSUIT:
        from bloonsim.engine import modifiers

        spd = f32(modifiers.effective_value(a, "AircraftSpeed", spd))
    vx, vy = v
    len2 = f32(f32(vx * vx) + f32(vy * vy))
    s = len2 if len2 < spd else spd
    ln = _sqrt(len2)
    dx, dy = (vx, vy) if ln == 0.0 else (_div(vx, ln), _div(vy, ln))
    ox, oy = _origin(side)
    nx = _wadd(a.x, f32(s * f32(dt * dx)), ox)
    ny = _wadd(a.y, f32(s * f32(dt * dy)), oy)
    xmin, xmax, ymin, ymax = map_rect(side)
    a.x = min(max(nx, xmin), xmax)  # MATHS::clampf: maxss then minss
    a.y = min(max(ny, ymin), ymax)
    update_rotation_to_target(side, ctx, a, st, dt)


def _pursuit_target(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState") -> int | None:
    """UpdateMotion 0x10029e6c7-0x10029e783: ``GetStrongestBloon()`` @0x100109400 through a filter: not underground
    (term 0x40), not camo unless the plane detects camo. [fix-air] The getter walks the strength-sorted grid lists
    but ranks by distance (``targeting.scan_strength_grid``): within a cell the strongest bloon ahead of the best
    wins (real trace btdb_20261017_213437 ticks 3771 / 3772), not the global First."""
    import numpy as np

    from bloonsim.engine import modifiers
    from bloonsim.engine import targeting as T

    camo = bool(modifiers.has_flag(a, "CanTargetCamo", bool(_field(gd, a, "CanTargetCamo", False))
                                   or bool(a.flags.get("can_target_camo"))))
    rows = T.rows_in_range(side, gd, ctx, a.x, a.y, math.inf, camo_ok=camo, underground_ok=False)
    if rows.size == 0:
        return None
    g = T.get_grid(side, gd, ctx)
    ok = np.zeros(g.n, dtype=np.bool_)
    ok[rows[rows < g.n]] = True
    row = T.scan_strength_grid(side, gd, ctx, g, ok)
    return None if row is None else int(side.bloons.id[row])


def _follow_path(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState", st: AirState,
                 dt: float) -> None:
    if st.use_target_path:
        _curve_flight(side, gd, ctx, a, st, dt)
    elif not st.has_path or _path(st) is None:
        parent = side.towers.get(a.parent_id) if a.parent_id is not None else None
        if parent is not None:
            a.x, a.y = f32(parent.x), f32(parent.y)
        set_rotation(a, 90.0)
    elif st.on_path:
        _on_path(gd, a, st, dt, _origin(side))
    else:
        _off_path(gd, a, st, dt, _origin(side))


def _curve_flight(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState", st: AirState,
                  dt: float) -> None:
    """UpdateMotion 0x10029e420-0x10029e56e / 0x10029e694 / 0x10029e917 / 0x10029e9ef."""
    st.dist = f32(f32(speed(gd, a) * dt) + st.dist)
    if st.curve_idx < len(st.curves):
        pts, ln = st.curves[st.curve_idx]
        t = _div(st.dist, ln)
        if 1.0 > t:
            k = int(f32(299.0 * min(max(t, 0.0), 1.0)))  # GetPointAtValue @0x1007061f0
            px, py = pts[k]
            dx, dy = f32(px - a.x), f32(py - a.y)
            a.x, a.y = px, py
            set_rotation(a, angle_from_dir(dx, dy))
        else:
            st.dist = f32(st.dist - ln)
            st.curve_idx += 1
        return
    tgt = find_target_from_parent_mode(side, gd, ctx, a)
    st.curve_target = tgt
    parent = side.towers.get(a.parent_id) if a.parent_id is not None else None
    if tgt is not None and parent is not None:
        st.dist = 0.0
        st.curve_idx = 0
        generate_curve_to_target(side, gd, a, st, parent, tgt)
    else:
        st.remove = True


def _on_path(gd: "GameData", a: "TowerState", st: AirState, dt: float,
             origin: tuple[float, float] = (0.0, 0.0)) -> None:
    """``CAircraft::UpdateMotionOnPath`` @0x10029f142 (position = centre + r * point, in world coordinates)."""
    path = _path(st)
    assert path is not None
    r, spd = radius(gd, a), speed(gd, a)
    st.dist = f32(f32(_div(spd, r) * dt) + st.dist)
    (dx, dy), (px, py) = path.move(st.dist)
    if st.dist > path.length:
        if st.terminate_at_end:
            st.remove = True
        else:
            st.dist = f32(st.dist - path.length)
            (dx, dy), (px, py) = path.move(st.dist)
    ln = _sqrt(f32(f32(dx * dx) + f32(dy * dy)))
    st.vel = (dx, dy) if ln == 0.0 else (f32(dx / ln), f32(dy / ln))
    cx, cy = st.centre
    a.x, a.y = _wadd(cx, f32(r * px), origin[0]), _wadd(cy, f32(r * py), origin[1])
    ang = _wrap_pm_pi(_wrap_0_2pi(_atan2(dy, dx)))
    set_rotation(a, f32(f32(f32(ang * 180.0) / PI_F) + 90.0))


def _off_path(gd: "GameData", a: "TowerState", st: AirState, dt: float,
              origin: tuple[float, float] = (0.0, 0.0)) -> None:
    """``CAircraft::UpdateMotionOffPath`` @0x10029f35c: fly to the nearest path point ahead (within 45 degrees of
    the heading), turning at most 0.0533 rad per tick, and join the path at d^2 < 1.5 and |angle| < 0.05."""
    path = _path(st)
    assert path is not None
    r, spd = radius(gd, a), speed(gd, a)
    cx, cy = st.centre
    vx, vy = st.vel
    ang = _wrap_0_2pi(_atan2(vy, vx))
    # FindNearestTargetPoint @0x10029fd38 / @0x10029fd96
    lx, ly = _div(f32(a.x - cx), r), _div(f32(a.y - cy), r)
    (qx, qy), dn = path.nearest_by_heading(lx, ly, _rad_to_deg(ang), OFF_SEARCH_DEG)
    px, py = _wadd(cx, f32(r * qx), origin[0]), _wadd(cy, f32(r * qy), origin[1])
    dn2 = f32(f32(f32(px - a.x) ** 2) + f32(f32(py - a.y) ** 2))
    tx, ty = st.join_t
    do2 = f32(f32(f32(tx - a.x) ** 2) + f32(f32(ty - a.y) ** 2))
    if 0.0 >= f32(f32(f32(OFF_NEAR * do2) + dn2) - do2) or (st.join_t == (0.0, 0.0) and st.join_d == (0.0, 0.0)):
        st.join_t, st.join_d = (px, py), dn
    jdx, jdy = st.join_d
    ln = _sqrt(f32(f32(jdx * jdx) + f32(jdy * jdy)))
    if ln != 0.0:
        st.join_d = (f32(jdx / ln), f32(jdy / ln))
    jdx, jdy = st.join_d
    b = _bring_near(_wrap_0_2pi(_atan2(jdy, jdx)), ang)
    tx, ty = st.join_t
    ex, ey = f32(tx - a.x), f32(ty - a.y)
    c = _bring_near(_atan2(ey, ex), ang)
    b = _bring_near(b, c)
    d2 = f32(f32(ex * ex) + f32(ey * ey))
    q = f32(_sqrt(d2) / OFF_SLOW_DIST)
    u = f32(1.0 - (1.0 if q > 1.0 else q))
    w = u if u > OFF_MIN_BLEND else OFF_MIN_BLEND
    h = f32(f32(f32(b - c) * w) + c)
    if h > ang:
        ang = min(f32(ang + OFF_TURN), h)
    elif ang > h:
        ang = max(f32(ang - OFF_TURN), h)
    s = _sqrt(f32(f32(vx * vx) + f32(vy * vy)))
    nvx, nvy = f32(f32(math.cos(ang)) * s), f32(f32(math.sin(ang)) * s)
    st.vel = (nvx, nvy)
    a.x = _wadd(a.x, f32(dt * f32(nvx * spd)), origin[0])
    a.y = _wadd(a.y, f32(dt * f32(spd * nvy)), origin[1])
    set_rotation(a, f32(_rad_to_deg(ang) + 90.0))
    if OFF_JOIN_D2 > d2 and OFF_JOIN_ANGLE > abs(f32(ang - h)):
        st.on_path = True
        st.dist = path.nearest_distance(_div(f32(tx - cx), r), _div(f32(ty - cy), r))


def update_motion(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState", st: AirState) -> None:
    """``CAircraft::Process`` tail + ``UpdateMotion`` @0x10029e2dc."""
    dt = f32(ctx.dt)
    if st.curve_target is not None and _live_row(side, ctx, st.curve_target) is None:
        st.curve_target = None
    if st.pursuit is not None:
        r = _live_row(side, ctx, st.pursuit)
        st.pursuit = None if r is None else int(side.bloons.id[r])
    mode = st.mode
    if mode == FOLLOW_PATH:
        _follow_path(side, gd, ctx, a, st, dt)
        return
    v = (0.0, 0.0)
    if mode in (FOLLOW_PLAYER, LOCK_IN_PLACE):
        v = (f32(st.move_target[0] - a.x), f32(st.move_target[1] - a.y))
        avoid_other_aircraft(side, a, dt)
    elif mode == PATROL:
        idx = st.patrol_idx
        if idx in (0, 1):
            px, py = st.patrol[idx]
            v = (f32(px - a.x), f32(py - a.y))
        if PATROL_REACHED_D2 > f32(f32(v[0] * v[0]) + f32(v[1] * v[1])):
            st.patrol_idx = (idx + 1) % 2
    elif mode == PURSUIT:
        r = _live_row(side, ctx, st.pursuit)
        if r is not None:
            bx, by = float(side.bloons.x[r]), float(side.bloons.y[r])
            vx, vy = f32(bx - a.x), f32(by - a.y)
            ln = _sqrt(f32(f32(vx * vx) + f32(vy * vy)))
            c = min(max(float(f32(PURSUIT_STANDOFF - ln)), PURSUIT_CLAMP_LO), PURSUIT_CLAMP_HI)
            m = f32(f32(1.0 / c) * PURSUIT_FACTOR)
            v = (f32(m + vx), f32(m + vy))
        else:
            st.pursuit = _pursuit_target(side, gd, ctx, a)
        avoid_other_aircraft(side, a, dt)
    elif mode == REDEPLOY:
        v = _redeploy_motion(side, gd, ctx, st, a, dt)
        avoid_other_aircraft(side, a, dt)
        if st.mode == FOLLOW_PATH:  # the drop / fallback restored FollowPath: no generic move (0x10029eb08)
            return
    _generic_move(side, gd, ctx, a, st, v, dt)


#: [redeploy] UpdateMotion 0x10029ec00: the pick-up wait +0x398 = 0x3e99999a (0.3f)
REDEPLOY_WAIT = 0.30000001192092896
#: [redeploy] eMask BLOCK, the drop area modifier's flags (0x10029ec5c / 0x10029ec8a)
MASK_BLOCK = 1


def _redeploy_motion(side: "SideState", gd: "GameData", ctx: "StepContext", st: AirState, a: "TowerState",
                     dt: float) -> tuple[float, float]:
    """UpdateMotion mode 0x10 (0x10029e783-0x10029ec80); returns the goal vector of the generic move.

    * waiting (+0x395): timer -= dt, <= 0 ends the wait; no goal.
    * carrying (+0x394): goal = drop - position; d^2 < 400: carrying off, mode = +0x344; with the carried tower still
      standing: the drop area modifier removed, the tower set at the drop point, +0x120 (enabled) = 1, +0x146
      restored, CTowerMovedEvent (moved flag 1; :func:`tower_moved`); a sold tower leaves the modifier on the map.
    * else, the carried tower gone: no goal (the flight hovers in mode 0x10); else goal = tower - position; d^2 < 400:
      ``CMap::CanPlaceTower`` of the tower at the drop point (mask with the map's modifiers and DoesTowerOverlap
      without the tower itself): placeable -> carrying and waiting on, wait 0.3, a CCircleMapMaskModifier (radius
      +0x218) or CAreaMapMaskModifier (+0x21c x +0x220) with flags BLOCK at the drop point added to the map, +0x120 =
      0 (the tower is not processed until the drop; it stays where it stood); not placeable -> mode = +0x344, +0x146
      restored."""
    from bloonsim.engine.placement import can_place, footprint_of

    if st.waiting:
        st.wait = f32(st.wait - dt)
        if st.wait <= 0.0:
            st.waiting = False
        return 0.0, 0.0
    t = side.towers.get(st.carry_id)
    if st.carrying:
        v = (f32(st.drop[0] - a.x), f32(st.drop[1] - a.y))
        if f32(f32(v[0] * v[0]) + f32(v[1] * v[1])) < PATROL_REACHED_D2:
            st.carrying = False
            st.mode = st.prev_mode
            if t is not None:
                _remove_mask_mod(side, st.mask_mod)
                st.mask_mod = None
                t.x, t.y = st.drop
                t.enabled = True
                t.flags["can_upgrade"] = st.saved_flag
                tower_moved(side, ctx, t)
        return v
    if t is None:
        return 0.0, 0.0
    v = (f32(t.x - a.x), f32(t.y - a.y))
    if f32(f32(v[0] * v[0]) + f32(v[1] * v[1])) < PATROL_REACHED_D2:
        dx, dy = st.drop
        if can_place(side, gd, side.map_name, t.type_name, dx, dy, skip=t.id).ok:
            st.carrying = st.waiting = True
            st.wait = REDEPLOY_WAIT
            fp = footprint_of(gd, t.type_name)
            mod = (("circle", dx, dy, f32(fp.radius), MASK_BLOCK) if fp.use_radius
                   else ("area", dx, dy, f32(fp.w), f32(fp.h), MASK_BLOCK))
            st.mask_mod = mod
            side.mask_mods = tuple(side.mask_mods) + (mod,)
            t.enabled = False
        else:
            st.mode = st.prev_mode
            t.flags["can_upgrade"] = st.saved_flag
    return v


def _remove_mask_mod(side: "SideState", mod: tuple | None) -> None:
    """``CMap::RemoveMaskModifier`` @0x10022825e -> CMapMask::RemoveModifier @0x10022b01a (the first equal entry)."""
    mods = list(side.mask_mods)
    if mod in mods:
        mods.remove(mod)
        side.mask_mods = tuple(mods)


def tower_moved(side: "SideState", ctx: "StepContext", t: "TowerState") -> None:
    """``CTowerMovedEvent`` with the moved flag (+0x10) set (the RedeployTower drop): the modifier tasks with
    ModifyMovingTowers (``modifiers.on_tower_moved``), and ``CBaseTower::HandleEvent(CTowerMovedEvent)`` @0x1002b20e4
    of the tower itself: GeneratePath of each of its aircraft at its new position (centre = the tower, the path of
    the current index; the distance is kept)."""
    from bloonsim.engine.modifiers import on_tower_moved

    on_tower_moved(side, ctx, t)
    for cid in t.children:
        c = side.towers.get(cid)
        st = state(c) if c is not None and c.kind == "aircraft" else None
        if st is not None and st.custom_path is None:
            st.centre = (f32(t.x), f32(t.y))
            st.has_path = True


def on_remove(side: "SideState", a: "TowerState") -> None:
    """``CAircraft::OnRemove`` @0x10029e1ce, RedeployTower branch: in mode 0x10 while carrying, the carried tower (if
    standing) is set at the drop point, enabled (+0x120 = 1), its +0x146 restored, and the drop area modifier is taken
    off the map; no CTowerMovedEvent."""
    st = state(a)
    if st is None or st.mode != REDEPLOY or not st.carrying:
        return
    t = side.towers.get(st.carry_id)
    if t is not None:
        t.x, t.y = st.drop
        t.enabled = True
        t.flags["can_upgrade"] = st.saved_flag
    _remove_mask_mod(side, st.mask_mod)


#: [redeploy] CInGameTowerSelectionScreen::GetValidTowers @0x1004e23be: towers that cannot be picked up (type flag
#: 0x2000 MonkeyVillage, 0x4000 BananaFarm at any level; 0x800 SuperMonkey with path-1 level +0x190 >= 4)
REDEPLOY_EXCLUDED = {"MonkeyVillage": 0, "BananaFarm": 0, "SuperMonkey": 4}


def redeploy_slot(gd: "GameData", a: "TowerState") -> int | None:
    """The aircraft's weapon slot whose root task is RedeployTower (Heli x/4 Support Chinook: slot 7)."""
    from bloonsim.engine.abilities import _redeploy
    from bloonsim.engine.towers import spec

    for i, w in enumerate(spec(gd, a).weapons):
        if w is not None and w.params.get("ManuallyFired") and _redeploy(w):
            return i
    return None


def redeploy(side: "SideState", gd: "GameData", a: "TowerState", st: AirState, target: int | None, x: float,
             y: float, blocked: bool) -> str | None:
    """The owner's pick-up order (``CInGameTowerSelectionScreen::Input`` @0x1004e2b5e, confirmed release; the other
    client and a replay: ``CNetworkGameController::HandleEvent<29>`` @0x10021d55e): returns a rejection name or None.

    The owner's screen opens from the ability button (``CRedeployTowerTask::FireAt`` @0x1004445f6, the IDLE weapon;
    Deactivated Abilities blocks it); it picks a standing tower of the field other than an aircraft (GetValidTowers,
    :data:`REDEPLOY_EXCLUDED`) and confirms only a drop point where ``CMap::CanPlaceTower`` holds for it. Then the
    Redeploy weapon enters cooldown, +0x344 = mode, +0x388 = tower, +0x38c = drop point, +0x394 / +0x395 / +0x398 /
    +0x3a0 = 0, +0x3a8 = 1, ``SetFlightMode(0x10, true)``."""
    from bloonsim.engine.abilities import ability_ready
    from bloonsim.engine.placement import can_place
    from bloonsim.engine.towers import WeaponPhase

    slot = redeploy_slot(gd, a)
    if slot is None:
        return "no_ability"
    if blocked:
        return "blocked"
    if not a.enabled or not ability_ready(a, slot):
        return "not_ready"
    t = side.towers.get(target) if target is not None else None
    if t is None or t.owner != a.owner or t.kind not in ("tower", "subtower"):
        return "target"
    lvl = REDEPLOY_EXCLUDED.get(t.type_name)
    if lvl is not None and t.p1 >= lvl:
        return "target"
    x, y = f32(float(x)), f32(float(y))
    if not can_place(side, gd, side.map_name, t.type_name, x, y, skip=t.id).ok:
        return "drop"
    ws = a.weapons[slot]
    assert ws is not None
    ws.phase = WeaponPhase.COOLDOWN  # CWeapon::EnterCooldown
    ws.timer = 0.0
    st.prev_mode = st.mode
    st.carry_id = int(t.id)
    st.drop = (x, y)
    st.carrying = st.waiting = False
    st.wait = 0.0
    st.mask_mod = None
    st.saved_flag = True
    set_flight_mode(a, st, REDEPLOY, side, gd)
    return None


def command(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState", st: AirState, name: str,
            args: tuple[Any, ...]) -> str | None:
    """Player commands on an aircraft (sim convention for the UI); returns an error string or None.

    * ``flight_mode <name>``: ``CTowerUpgradeScreen_Phone::ChangeFlightMode`` @0x10066b396: patrol points := the
      current position, index 0, ``SetFlightMode(mode, true)``; the mode must be available (+0x460).
    * ``move_target x y``: the movement target +0x380 (``SetMovementTarget`` @0x10029fe76; the game takes it from the
      cursor every frame in FollowPlayer, ``CAircraftManager::Input`` @0x100101ebc).
    * ``patrol ax ay bx by``: ``CAircraftPathScreen::UpdatePoint`` @0x1004ad7b6 (SetFlightMode(Patrol), points,
      index 0).
    * ``flight_path delta``: FollowPath planes (Ace): path = (path + delta) mod 3, ``SwitchToPath(path, false)``.
    """
    try:
        if name == "flight_mode":
            mode = MODE_BITS.get(str(args[0]))
            if mode is None or mode not in available_modes(gd, a):
                return "mode"
            st.patrol = ((a.x, a.y), (a.x, a.y))
            st.patrol_idx = 0
            set_flight_mode(a, st, mode, side, gd)
            return None
        if name == "move_target":
            st.move_target = (f32(float(args[0])), f32(float(args[1])))
            return None
        if name == "patrol":
            if PATROL not in available_modes(gd, a):
                return "mode"
            set_flight_mode(a, st, PATROL, side, gd)
            st.patrol =((f32(float(args[0])), f32(float(args[1]))), (f32(float(args[2])), f32(float(args[3]))))
            st.patrol_idx = 0
            return None
        if name == "flight_path":
            if st.mode != FOLLOW_PATH or st.use_target_path or st.custom_path is not None:
                return "mode"
            switch_to_path(st, (st.path_index + int(args[0])) % len(unit_paths()), False)
            return None
    except (IndexError, TypeError, ValueError):
        return "args"
    return "unknown"
