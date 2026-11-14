"""Input on the memory feed (``bloonsim.live.actuate``, docs/live/G3_PLAN_2026-10-21.md §3.9, branch ``live-inputs``).

* The offline guard: the planted matrix (Training ok; Assault / Arena online refused; spectating refused; private
  without ``allow_private`` refused; unknown mode refused) and every recorded trace under ``game_data/traces``
  (each online / spectator / private / Sandbox trace refused, the Training traces accepted).
* The memory predicates on synthetic frame pairs: a headless match (the park board of ``test_loop.py``) stepped and
  imported frame by frame through the importer, as the live feed does; each action's predicate is true once the
  action's effect is in a later frame, false without it and false when the opponent does the same thing.
* ``ToggleTracker``; the input gate (stop file, caps, the armed check); an armed actuator with a fake backend and a
  "game" that applies the action after its last input: verified by memory, the row and ``note_results``.
* ``ScreenActuator`` with ``DryRunBackend`` over the synthetic trace in lockstep: every submitted action planned,
  actuation rows with every §4.4 field.
"""

from __future__ import annotations

import json
import math
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.live.actuate import (ACTUATION_FIELDS, EventLog, GuardResult, MemCheck, MemEstimateShim,
                                   MemoryActionPlanner, OfflineGuard, ScreenActuator, ToggleTracker)
from bloonsim.match.actions import (ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower,
                                    UseAbility)
from bloonsim.trace import format as F

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tests.conftest import traces_root  # noqa: E402

TRAINING_RULES = ["Default/Default.mode", "Difficulty/Medium.mode", "Modes/Training.mode", "Modes/Assault.mode"]
PRIVATE_RULES = ["Default/Default.mode", "Difficulty/Medium.mode", "Modes/Assault.mode", "Modes/Private.mode"]


# ------------------------------------------------------------------------------------------------------------------
# the guard
# ------------------------------------------------------------------------------------------------------------------
def _setups(mode="Training", rules=TRAINING_RULES):
    return [{"slot": s, "game_mode_name": mode, "rules": list(rules)} for s in (0, 1)]


def _hdr(live_online=False, spectating=False, local_slot=0):
    return {"match": {"index": 1, "local_slot": local_slot, "spectating": spectating, "live_online": live_online}}


def _rec(online_flag=0, skip=0, spectating=0, local_slot=0):
    return {"local_slot": local_slot, "spectating": spectating, "online_flag": online_flag, "skip_connection": skip}


OFFLINE_NOTE = ["offline/local match"]
PRIVATE_NOTES = ["live online private match (BTDB_TRACE_ALLOW_ONLINE=private); read-only recording"]


def test_guard_accepts_an_offline_training_match():
    r = OfflineGuard.check(_hdr(), _setups(), match=_rec(), notes=OFFLINE_NOTE)
    assert r.ok and r.mode == "Training" and not r.private, r
    # Private.mode alone (the offline Training practice lobby carries it) is not a refusal
    r = OfflineGuard.check(_hdr(), _setups(rules=TRAINING_RULES + ["Modes/Private.mode"]), match=_rec(),
                           notes=OFFLINE_NOTE)
    assert r.ok, r


@pytest.mark.parametrize("mode", ["Assault", "Arena", "Defense", "CardBattle"])
def test_guard_refuses_online_matches(mode):
    for kw in ({"header": _hdr(live_online=True), "match": _rec(online_flag=1)},
               {"header": _hdr(live_online=False), "match": _rec(online_flag=1)},  # the record says online
               {"header": _hdr(live_online=True), "match": None}):
        r = OfflineGuard.check(kw["header"], _setups(mode), match=kw["match"], notes=OFFLINE_NOTE,
                               allow_modes=(mode, "Training"))
        assert not r.ok and "online" in r.reason, (kw, r)


def test_guard_refuses_spectating():
    assert not OfflineGuard.check(_hdr(spectating=True, local_slot=-1), _setups(), notes=OFFLINE_NOTE).ok
    assert not OfflineGuard.check(_hdr(), _setups(), match=_rec(spectating=1), notes=OFFLINE_NOTE).ok
    assert not OfflineGuard.check(_hdr(local_slot=-1), _setups(), notes=OFFLINE_NOTE).ok
    r = OfflineGuard.check({"match": {"index": 1, "local_slot": 0, "live_online": False}}, _setups())
    assert not r.ok and "spectating" in r.reason  # spectating must be stated false


def test_guard_private_needs_allow_private_and_the_note_and_the_rule():
    hdr, rec, setups = _hdr(live_online=True, local_slot=1), _rec(online_flag=1, local_slot=1), _setups(
        "Assault", PRIVATE_RULES)
    r = OfflineGuard.check(hdr, setups, match=rec, notes=PRIVATE_NOTES, allow_modes=("Assault",))
    assert not r.ok and "online" in r.reason
    r = OfflineGuard.check(hdr, setups, match=rec, notes=PRIVATE_NOTES, allow_modes=("Assault",), allow_private=True)
    assert r.ok and r.private, r
    assert not OfflineGuard.check(hdr, setups, match=rec, notes=OFFLINE_NOTE, allow_modes=("Assault",),
                                  allow_private=True).ok  # no private note
    assert not OfflineGuard.check(hdr, _setups("Assault", TRAINING_RULES), match=rec, notes=PRIVATE_NOTES,
                                  allow_modes=("Assault",), allow_private=True).ok  # no Private.mode
    # allow_private never widens the modes: the private Assault match still needs Assault in allow_modes
    assert not OfflineGuard.check(hdr, setups, match=rec, notes=PRIVATE_NOTES, allow_private=True).ok


def test_guard_refuses_unknown_modes_and_missing_records():
    assert not OfflineGuard.check(_hdr(), [], match=_rec()).ok  # no setup
    assert not OfflineGuard.check(_hdr(), _setups("?7"), match=_rec(), allow_modes=("?7",)).ok
    assert not OfflineGuard.check(_hdr(), _setups("Sandbox"), match=_rec()).ok
    mixed = [{"slot": 0, "game_mode_name": "Training"}, {"slot": 1, "game_mode_name": "Assault"}]
    assert not OfflineGuard.check(_hdr(), mixed, match=_rec(), allow_modes=("Training", "Assault")).ok
    assert not OfflineGuard.check(None, _setups()).ok
    assert not OfflineGuard.check({"format": "btdb-trace"}, _setups()).ok
    assert not OfflineGuard.check({"match": {"index": 1, "local_slot": 0, "spectating": False}}, _setups()).ok


def _plant(path, *, live_online=False, spectating=False, local_slot=0, online_flag=0, skip=0, mode="Training",
           rules=TRAINING_RULES, note="offline/local match", setups=True):
    from bloonsim.trace.writer import TraceWriter

    hdr = {"match": {"index": 1, "local_slot": local_slot, "spectating": spectating, "live_online": live_online}}
    with TraceWriter(path, header_extra=hdr) as w:
        w.record(F.R_MATCH, {"match_index": 1, "local_slot": local_slot, "spectating": int(spectating),
                             "online_flag": online_flag, "skip_connection": skip})
        w.record(F.R_NOTE, {"text": note})
        if setups:
            for s in (0, 1):
                w.record(F.R_SETUP, {"slot": s, "game_mode": F.GAME_MODES.index(mode), "map": "park",
                                     "rules": list(rules), "towers": ["DartMonkey"], "powers": []})
    return path


def test_guard_on_planted_trace_files(tmp_path):
    ok = OfflineGuard.check_trace(_plant(tmp_path / "training.btrace"))
    assert ok.ok, ok
    for name, kw in {"online": dict(live_online=True, online_flag=1, mode="Assault"),
                     "online_record_only": dict(online_flag=1),
                     "spectating": dict(spectating=True, local_slot=-1, online_flag=1, mode="Arena"),
                     "private": dict(live_online=True, online_flag=1, mode="Assault", rules=PRIVATE_RULES,
                                     note=PRIVATE_NOTES[0]),
                     "sandbox": dict(mode="Sandbox"), "no_setup": dict(setups=False)}.items():
        r = OfflineGuard.check_trace(_plant(tmp_path / f"{name}.btrace", **kw))
        assert not r.ok, (name, r)
    r = OfflineGuard.check_trace(tmp_path / "missing.btrace")
    assert not r.ok and r.reason.startswith("cannot read")


def _recorded():
    root = traces_root()
    return sorted(root.rglob("*.btrace")) if root.is_dir() else []


def _expected(path: Path) -> bool:
    """The guard's decision a recorded trace must get: only the offline Training matches are accepted."""
    return path.parent.name == "validation" and "_Training_" in path.name


@pytest.mark.parametrize("path", _recorded(), ids=lambda p: p.name)
def test_guard_on_every_recorded_trace(path):
    from bloonsim.trace.reader import Trace

    r = OfflineGuard.check_trace(path)
    assert r.ok == _expected(path), (path.name, r.reason)
    tr = Trace.open(path)
    if not r.ok:
        hm = tr.header.get("match") or {}
        modes = {s.get("game_mode_name") for ss in tr.setups.values() for s in ss}
        # each refusal for the right reason: watching, online, no mode, or not Training
        if hm.get("spectating"):
            assert "spectating" in r.reason
        elif hm.get("live_online"):
            assert "online" in r.reason
            assert OfflineGuard.check_trace(path, allow_private=True, allow_modes=tuple(modes)).ok, \
                "the recorded private match passes only with allow_private and its mode"
        elif not modes:
            assert "setup" in r.reason
        else:
            assert "not in" in r.reason


def test_the_recorded_traces_cover_every_refusal_kind():
    paths = _recorded()
    if not paths:
        pytest.skip("no recorded traces (game_data/traces is git-ignored)")
    names = " ".join(p.name for p in paths)
    assert "_Training_" in names and "_Sandbox_" in names and "_Arena_" in names and "_Assault_" in names
    assert sum(1 for p in paths if OfflineGuard.check_trace(p).ok) == sum(1 for p in paths if _expected(p))


# ------------------------------------------------------------------------------------------------------------------
# a headless match imported frame by frame (the synthetic frame pairs)
# ------------------------------------------------------------------------------------------------------------------
class World:
    """The park board of ``test_loop.py`` stepped tick by tick; every tick's frames (the recorder's encoding) go
    through the importer as the live feed's would; ``obs`` is our (slot 0) Observation built with ``since`` = the
    previous frame; ``events`` the actuator's event log (the importer's events, each once)."""

    def __init__(self, gd):
        import test_loop as tl

        from bloonsim.live.importer import Importer, LiveContext
        from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
        from bloonsim.trace.view import Names

        self.gd = gd
        self.m = tl._match(gd)
        for p in self.m.state.players:  # every action of the tests affordable
            p.cash = 20000.0
        self.ex = SimExporter(gd, dead=install_dead_task_recorder(self.m))
        ctx = LiveContext(gd=gd, config=self.m.state.config, names=Names(self.ex.tower_names, self.ex.power_names,
                                                                         0, 1),
                          local_slot=0, offset=0, rects=None, path_index_is_route=True)
        self.imp = Importer(ctx)
        self.events = EventLog()
        self.cursor = 0
        self.since = None
        self.t = 0.0
        self.obs = self.step()

    def step(self, n: int = 1, a0=(), a1=()):
        from bloonsim.live.memobs import memory_visibility
        from bloonsim.live.memstate import LiveSnapshot
        from bloonsim.match.observation import build_observation
        from bloonsim.trace.sim_export import sim_frames

        if a0:
            self.m.submit(0, list(a0), at_tick=self.m.state.tick)
        if a1:
            self.m.submit(1, list(a1), at_tick=self.m.state.tick)
        for _ in range(n):
            self.m.step()
            frs = sim_frames(self.ex, self.m.state)
            self.imp.update(LiveSnapshot(tick=int(frs[0].tick), frames={f.slot: f for f in frs}))
            evs = self.imp.ms.events.events
            self.events.extend(evs[self.cursor:])
            self.cursor = len(evs)
            ms = self.imp.ms
            since = self.since if self.since is not None else max(0, ms.tick - 1)
            self.obs = build_observation(ms, self.gd, 0, memory_visibility(), since)
            self.since = self.obs.tick
            self.t += 1 / 60
        return self.obs

    def stamped(self, t=None):
        est = SimpleNamespace(observation=self.obs)
        tt = self.t if t is None else t
        return SimpleNamespace(seq=int(self.obs.tick), estimate=est, observation=self.obs, t_capture_start=tt,
                               t_capture_end=tt, t_perceived=tt, t_built=tt, game_t=tt)

    def shim(self, tracker=None):
        return MemEstimateShim(self.stamped(), tracker or ToggleTracker(), self.events, gd=self.gd)

    def match_tower(self, slot, tv):
        """The match's own id of the importer's tower ``tv`` (same type, same place)."""
        side = self.m.state.sides[slot]
        return next(t.id for t in side.towers.values() if t.type_name == tv.type_name
                    and abs(t.x - tv.x) < 0.01 and abs(t.y - tv.y) < 0.01)

    def opp_tower(self, type_name):
        return next(t for t in self.m.state.sides[1].towers.values() if t.type_name == type_name)


def _calib(side="left", map_name="park"):
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.geometry import sim_ui_geometry
    from bloonsim.screen.layout import sim_ui_layout

    return Calibration(sim_ui_geometry(), sim_ui_layout(), map_name, side)


def _planner(world, tracker=None):
    obs = world.obs
    powers = tuple(p.power for p in obs.me.powers or ())
    return MemoryActionPlanner(_calib(obs.my_board.map_side), world.gd, tuple(obs.me.loadout_towers), powers,
                               tracker=tracker or ToggleTracker(), events=world.events)


def _check_of(steps) -> MemCheck:
    v = [s for s in steps if s.kind == "verify"]
    assert len(v) == 1 and isinstance(v[0].check, MemCheck), steps
    return v[0].check


def _legal_spot(world, slot, tower):
    from bloonsim.engine.placement import can_place

    side = world.m.state.sides[slot]
    for y in range(30, 300, 10):
        for x in range(20, 230, 10):
            if can_place(side, world.gd, "park", tower, float(x), float(y)).ok:
                return float(x), float(y)
    raise AssertionError("no legal spot")


def _run_until(world, chk, tracker=None, ticks=90):
    for _ in range(ticks):
        world.step()
        if chk(world.shim(tracker)):
            return True
    return False


@pytest.fixture()
def world(gd):
    return World(gd)


pytestmark = pytest.mark.needs_game_data


def test_place_predicate(world):
    pl = _planner(world)
    x, y = _legal_spot(world, 0, "BananaFarm")
    a = PlaceTower("BananaFarm", x, y)
    chk = _check_of(pl.plan(a, world.shim()))
    assert not _run_until(world, chk, ticks=20), "no effect, no verification"
    ox, oy = _legal_spot(world, 1, "BananaFarm")
    world.step(a1=[PlaceTower("BananaFarm", ox, oy)])
    assert not _run_until(world, chk, ticks=20), "the opponent's placement does not verify ours"
    world.step(a0=[a])
    assert chk(world.shim()) or _run_until(world, chk)
    assert chk.info["type"] == "BananaFarm" and chk.info["tower_id"] in {t.id for t in world.obs.my_board.towers}
    assert chk.effect()["cost"] > 0
    # a placement of the same type elsewhere does not verify
    chk2 = _check_of(pl.plan(PlaceTower("BananaFarm", (x + 60) % 220 + 10, y), world.shim()))
    assert not chk2(world.shim())


# ------------------------------------------------------------------------------------------------------------------
# the placement point: an edge spot is moved inward (bench_1 row 1, game_data/live_sessions/bench_1)
# ------------------------------------------------------------------------------------------------------------------
#: bench_1's Training match on bloon_circles, our slot 0 on the left side; the shop order of its setup record
BENCH1_LOADOUT = ("BombTower", "BananaFarm", "GlueGunner", "DartMonkey")
#: asked point -> the trace's tower record of the click (rows 2 / 3: GlueGunner and BombTower; row 1's BananaFarm
#: clicked the same field point as row 3's BombTower and no tower record appeared)
BENCH1_LANDED = {(220.0, 300.0): (220.08920288085938, 300.3543701171875),
                 (90.0, 170.0): (89.99267578125, 170.25784301757812)}


def _edge_setup(gd, *, importer=True):
    from bloonsim.engine.state import SideState

    sides = [SideState(index=0, map_name="bloon_circles", map_side="left"),
             SideState(index=1, map_name="bloon_circles", map_side="right")]
    imp = SimpleNamespace(ms=SimpleNamespace(sides=sides),
                          ctx=SimpleNamespace(config=SimpleNamespace(map_name="bloon_circles"))) if importer else None
    # the edge move alone (the jitter on top of it: test_jittered_farm_spots_keep_the_big_room)
    pl = MemoryActionPlanner(_calib("left", "bloon_circles"), gd, BENCH1_LOADOUT, (), importer=imp, place_jitter=False)
    # the planted frame of row 1: tick 2187, cash 1100 (= the BananaFarm's price; the client's checks are cash >=
    # price: CanAffordTower @0x100576e96 and tower_placement::can_place @0x10053bcce both setae)
    obs = SimpleNamespace(player=0, tick=2187, me=SimpleNamespace(cash=1100.0), events=())
    return pl, SimpleNamespace(observation=obs), sides[0]


def test_bench1_farm_spot_is_on_the_side_rect_edge(gd):
    """The cause of bench_1 row 1: the book's BananaFarm spot (220, 300) leaves 0.05 units to the side rect's right
    and bottom edges (39.9 x 39.9 footprint); the click landed 0.09 / 0.35 units off, out of the rect."""
    from bloonsim.engine.placement import can_place
    from bloonsim.maps_ai.book import load_book, side_spots

    _pl, _est, side = _edge_setup(gd)
    assert side_spots(load_book(), "bloon_circles", "left")["BananaFarm"][0] == (220.0, 300.0)
    lx, ly = BENCH1_LANDED[(220.0, 300.0)]
    assert can_place(side, gd, "bloon_circles", "BananaFarm", 220.0, 300.0).ok
    assert can_place(side, gd, "bloon_circles", "BananaFarm", lx, ly).reason == "bounds"
    assert can_place(side, gd, "bloon_circles", "BombTower", lx, ly).ok  # row 3 landed there


def test_an_edge_spot_is_moved_inward_before_the_clicks(gd):
    from bloonsim.engine.placement import can_place

    pl, est, side = _edge_setup(gd)
    lx, ly = BENCH1_LANDED[(220.0, 300.0)]
    x, y = pl.place_point(PlaceTower("BananaFarm", 220.0, 300.0), est)
    assert (x, y) != (220.0, 300.0) and x <= 220.0 and y <= 300.0
    assert math.hypot(x - 220.0, y - 300.0) <= pl.place_move_max
    # the same click error now lands inside, and so does one twice as large
    for k in (1.0, 2.0):
        assert can_place(side, gd, "bloon_circles", "BananaFarm", x + k * (lx - 220.0), y + k * (ly - 300.0)).ok
    steps = pl.plan(PlaceTower("BananaFarm", 220.0, 300.0), est)
    fields = [s.pt for s in steps if s.kind in ("move", "click") and s.pt == pl.field_pt(x, y)]
    assert len(fields) == 2  # the hover and the placing click both at the moved point
    assert not any(s.pt == pl.field_pt(220.0, 300.0) for s in steps if s.pt is not None)
    assert "moved from the edge spot 220.0,300.0" in _check_of(steps).note
    # points with room are clicked as asked: row 3's bomb, a farm 20 units inside the edge
    for tower, p in (("BombTower", (220.0, 300.0)), ("BananaFarm", (200.0, 220.0))):
        assert pl.place_point(PlaceTower(tower, *p), est) == p, tower
    # row 2's glue sat 0.3 units from the mask edge below it (its click erred +0.26 in y, away from it): moved too
    gx, gy = pl.place_point(PlaceTower("GlueGunner", 90.0, 170.0), est)
    assert (gx, gy) != (90.0, 170.0) and math.hypot(gx - 90.0, gy - 170.0) <= pl.place_move_max
    assert not can_place(side, gd, "bloon_circles", "GlueGunner", 90.0, 169.7).ok
    assert all(can_place(side, gd, "bloon_circles", "GlueGunner", gx + dx, gy + dy).ok
               for dx in (-1.0, 0.0, 1.0) for dy in (-1.0, 0.0, 1.0))
    # no importer (no side state to test on): as asked
    pl0, est0, _ = _edge_setup(gd, importer=False)
    assert pl0.place_point(PlaceTower("BananaFarm", 220.0, 300.0), est0) == (220.0, 300.0)


#: bench_3's Training match on park (game_data/live_sessions/bench_3, trace btdb_20261103_174810_park_Training_m1):
#: row 7's BananaFarm at the book spot (22, 20): shop touch at game point (102.55, 341.31) tick 6489, field touch at
#: (37.94, 20.15) tick 6500 (= ours + 16, the left rect starts at x 16), cash 1112 >= 1100, no tower record; the
#: guard BombTower clicked at the same point landed at (21.94, 20.15)
BENCH3_FARM_CLICK = (21.94217681884766, 20.146438598632812)
#: a pro's BananaFarm on park's left side near the spot (pro_tables.json placements): the client takes it
PARK_PRO_FARM = (23.94, 20.96)
#: bench_2 (shapes): the farm asked at (220, 20) landed at (219.09, 21.15) from the 1-unit move to (219, 21)
BENCH2_FARM = ((220.0, 20.0), (219.0, 21.0), (219.08999633789062, 21.149999618530273))


def _side_setup(gd, map_name, loadout, *, jitter=False):
    from bloonsim.engine.state import SideState

    sides = [SideState(index=0, map_name=map_name, map_side="left"),
             SideState(index=1, map_name=map_name, map_side="right")]
    imp = SimpleNamespace(ms=SimpleNamespace(sides=sides), ctx=SimpleNamespace(config=SimpleNamespace(map_name=map_name)))
    pl = MemoryActionPlanner(_calib("left", map_name), gd, loadout, (), importer=imp, place_jitter=jitter)
    obs = SimpleNamespace(player=0, tick=6485, me=SimpleNamespace(cash=1112.0), events=())
    return pl, SimpleNamespace(observation=obs), sides[0]


def _room(side, gd, map_name, tower, x, y, r, n=16):
    """Whether ``tower``'s footprint is legal at (x, y) and at n points of the circle of radius r around it."""
    from bloonsim.engine.placement import can_place

    pts = [(x, y)] + [(x + r * math.cos(2 * math.pi * k / n), y + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    return all(can_place(side, gd, map_name, tower, px, py).ok for px, py in pts)


def test_bench3_park_farm_spot_is_in_the_rect_and_mask_corner(gd):
    """The cause of bench_3 row 7: the sim and the client agree (the click point is mask-illegal in the sim, a pro's
    farm 2.2 units away is legal in both); the spot had no 1-unit room within the old 3-unit search, so it was
    clicked as asked and the click error (-0.06, +0.15) put the footprint across the 45-degree mask edge."""
    from bloonsim.engine.placement import can_place
    from bloonsim.maps_ai.book import load_book, side_spots

    pl, est, side = _side_setup(gd, "park", ("BombTower", "BananaFarm", "GlueGunner", "MonkeyVillage"))
    assert side_spots(load_book(), "park", "left")["BananaFarm"][0] == (22.0, 20.0)
    assert can_place(side, gd, "park", "BananaFarm", 22.0, 20.0).ok
    assert can_place(side, gd, "park", "BananaFarm", *BENCH3_FARM_CLICK).reason == "mask"
    assert can_place(side, gd, "park", "BananaFarm", 22.0, 19.0).reason == "bounds"  # the top rect edge
    assert can_place(side, gd, "park", "BananaFarm", *PARK_PRO_FARM).ok
    assert can_place(side, gd, "park", "BombTower", *BENCH3_FARM_CLICK).ok  # the guard bomb landed there
    # the old rule (1-unit square, 3 units of search) found no point and fell back to the ask
    old = MemoryActionPlanner(pl.calib, gd, pl.loadout, (), importer=pl.importer, place_margin_big=0.0,
                              place_move_max=3.0)
    assert old.place_point(PlaceTower("BananaFarm", 22.0, 20.0), est) == (22.0, 20.0)


def test_big_footprints_keep_the_big_margin_and_small_ones_are_unchanged(gd):
    from bloonsim.live.actuate import PLACE_MARGIN_BIG

    pl, est, side = _side_setup(gd, "park", ("BombTower", "BananaFarm", "GlueGunner", "MonkeyVillage"))
    assert pl.place_margin_big == PLACE_MARGIN_BIG == 2.0 and pl.place_move_max == 6.0
    x, y = pl.place_point(PlaceTower("BananaFarm", 22.0, 20.0), est)
    assert (x, y) != (22.0, 20.0) and x > 22.0 and y > 20.0  # inward: right of the mask edge, below the top edge
    assert math.hypot(x - 22.0, y - 20.0) <= pl.place_move_max
    assert _room(side, gd, "park", "BananaFarm", x, y, PLACE_MARGIN_BIG - 0.05)
    # bench_3's click error at the moved point, and three times it, still land inside
    ex, ey = BENCH3_FARM_CLICK[0] - 22.0, BENCH3_FARM_CLICK[1] - 20.0
    for k in (1.0, 3.0):
        assert _room(side, gd, "park", "BananaFarm", x + k * ex, y + k * ey, 0.0)
    steps = pl.plan(PlaceTower("BananaFarm", 22.0, 20.0), est)
    assert [s.pt for s in steps if s.kind == "move"] == [pl.field_pt(x, y)]
    assert "moved from the edge spot 22.0,20.0" in _check_of(steps).note
    # the other farm spots of park's book keep the big room too (moved inward when they sit on an edge)
    for p in ((62.0, 20.0), (20.0, 258.0), (220.0, 272.0)):
        mx, my = pl.place_point(PlaceTower("BananaFarm", *p), est)
        assert _room(side, gd, "park", "BananaFarm", mx, my, PLACE_MARGIN_BIG - 0.05), p
    # small footprints: as before (the bomb at the farm spot and at the defence spot clicked as asked)
    for tower, p in (("BombTower", (22.0, 20.0)), ("BombTower", (126.0, 146.0)), ("GlueGunner", (122.0, 128.0))):
        q = pl.place_point(PlaceTower(tower, *p), est)
        if tower == "BombTower":
            assert q == p, tower
        else:  # bench_3 row 8 moved it 1 unit (the bomb standing); here on the empty side the same 1-unit rule
            assert math.hypot(q[0] - p[0], q[1] - p[1]) <= 1.5 and _room(side, gd, "park", tower, *q, 0.99)


def test_jittered_farm_spots_keep_the_big_room(gd):
    """The placement jitter (owner 2026-11-04) on park's real side state: every jittered point of the book's farm
    spots (the corner spot after its edge move included) keeps the big footprint's room, the points differ, and a
    small tower's keep the small room; each placement's record is logged."""
    from bloonsim.live.actuate import PLACE_MARGIN_BIG

    pl, est, side = _side_setup(gd, "park", ("BombTower", "BananaFarm", "GlueGunner", "MonkeyVillage"), jitter=True)
    for p in ((22.0, 20.0), (62.0, 20.0), (20.0, 258.0)):
        pts = [pl.place_point(PlaceTower("BananaFarm", *p), est) for _ in range(25)]
        # the corner spot (22, 20) has room on one side only: some draws fall back to its moved point
        assert len(set(pts)) >= (15 if p == (22.0, 20.0) else 20), p
        for q in pts:
            assert _room(side, gd, "park", "BananaFarm", *q, PLACE_MARGIN_BIG - 0.05), (p, q)
        assert pl.last_jitter["size"] == "big" and pl.last_jitter["bound"] > 0
    for _ in range(25):
        q = pl.place_point(PlaceTower("BombTower", 126.0, 146.0), est)
        assert _room(side, gd, "park", "BombTower", *q, 0.99) and q != (126.0, 146.0)
    assert pl.last_jitter["size"] == "small" and pl.last_jitter.get("offset")


def test_bench1_and_bench2_farm_spots_with_the_big_margin(gd):
    # bench_1 (bloon_circles (220, 300)): moved inward with 2 units of room, the click error lands inside
    pl, est, side = _edge_setup(gd)
    lx, ly = BENCH1_LANDED[(220.0, 300.0)]
    x, y = pl.place_point(PlaceTower("BananaFarm", 220.0, 300.0), est)
    assert x < 220.0 and y < 300.0 and _room(side, gd, "bloon_circles", "BananaFarm", x, y, 1.95)
    assert _room(side, gd, "bloon_circles", "BananaFarm", x + 3 * (lx - 220.0), y + 3 * (ly - 300.0), 0.0)
    # bench_2 (shapes (220, 20)): the 1-unit move landed; the big margin moves it further in the same direction
    (ax, ay), (ox, oy), (lx2, ly2) = BENCH2_FARM
    pl2, est2, side2 = _side_setup(gd, "shapes", ("BombTower", "BananaFarm", "GlueGunner", "DartMonkey"))
    x2, y2 = pl2.place_point(PlaceTower("BananaFarm", ax, ay), est2)
    assert x2 <= ox and y2 >= oy and _room(side2, gd, "shapes", "BananaFarm", x2, y2, 1.95)
    assert _room(side2, gd, "shapes", "BananaFarm", x2 + (lx2 - ox), y2 + (ly2 - oy), 0.0)
    eff_chk = _check_of(pl2.plan(PlaceTower("BananaFarm", ax, ay), est2))
    ev = SimpleNamespace(kind="tower_placed", player=0, side=0, tick=6490,
                         data={"type": "BananaFarm", "x": x2 + 0.09, "y": y2 + 0.15, "tower_id": 7, "cost": 1100.0})
    assert eff_chk(SimpleNamespace(observation=SimpleNamespace(tick=6500, events=[ev])))
    assert (eff_chk.effect()["asked_x"], eff_chk.effect()["asked_y"]) == (ax, ay)


def test_the_moved_placement_verifies_at_the_moved_point_and_names_the_ask(gd):
    pl, est, _ = _edge_setup(gd)
    x, y = pl.place_point(PlaceTower("BananaFarm", 220.0, 300.0), est)
    chk = _check_of(pl.plan(PlaceTower("BananaFarm", 220.0, 300.0), est))

    def later(*evs):
        return SimpleNamespace(observation=SimpleNamespace(tick=2210, events=list(evs)))

    def placed(px, py, player=0, tick=2200):
        return SimpleNamespace(kind="tower_placed", player=player, side=player, tick=tick,
                               data={"type": "BananaFarm", "x": px, "y": py, "tower_id": 61, "cost": 1100.0})

    assert not chk(later(placed(x + 0.09, y + 0.35, player=1)))  # the opponent's
    assert not chk(later(placed(x + 0.09, y + 0.35, tick=2100)))  # before the plan
    assert chk(later(placed(x + 0.09, y + 0.35)))
    eff = chk.effect()
    assert eff["tower_id"] == 61 and (eff["asked_x"], eff["asked_y"]) == (220.0, 300.0)
    # an unmoved placement's effect has no asked point
    chk2 = _check_of(pl.plan(PlaceTower("BombTower", 220.0, 300.0), est))
    ev = placed(220.09, 300.35)
    ev.data["type"] = "BombTower"
    assert chk2(later(ev)) and "asked_x" not in chk2.effect() and "moved" not in chk2.note


def test_upgrade_sell_and_targeting_predicates(world):
    pl = _planner(world)
    chip = next(t for t in world.obs.my_board.towers if t.type_name == "Bloonchipper")
    appr = next(t for t in world.obs.my_board.towers if t.type_name == "MonkeyApprentice")
    # upgrade: our Bloonchipper path 1
    up = UpgradeTower(chip.id, 0)
    chk = _check_of(pl.plan(up, world.shim()))
    assert not _run_until(world, chk, ticks=10)
    world.step(a1=[UpgradeTower(world.opp_tower("Bloonchipper").id, 0)])
    assert not _run_until(world, chk, ticks=10), "the opponent's upgrade"
    world.step(a0=[UpgradeTower(world.match_tower(0, chip), 0)])
    assert chk(world.shim()) or _run_until(world, chk)
    assert chk.info["tier"] == chip.p1 + 1 and chk.info["path"] == 0
    # targeting: the next mode of the cycle
    modes = pl._cycle(chip.type_name)
    cur = next(t for t in world.obs.my_board.towers if t.id == chip.id).targeting
    mode = next(m for m in modes if m != cur)
    st = SetTargeting(chip.id, mode)
    steps = pl.plan(st, world.shim())
    chk = _check_of(steps)
    assert steps[-1].note == "deselect" or steps[-2].note == "deselect", "verify before the deselect"
    assert not _run_until(world, chk, ticks=10)
    world.step(a1=[SetTargeting(world.opp_tower("Bloonchipper").id, mode)])
    assert not _run_until(world, chk, ticks=10), "the opponent's targeting"
    world.step(a0=[SetTargeting(world.match_tower(0, chip), mode)])
    assert chk(world.shim()) or _run_until(world, chk)
    already = _check_of(pl.plan(SetTargeting(chip.id, mode), world.shim()))
    assert already(world.shim()), "already in that mode: nothing to see, nothing to wait for"
    # sell: our Apprentice
    sell = SellTower(appr.id)
    chk = _check_of(pl.plan(sell, world.shim()))
    world.step(a1=[SellTower(world.opp_tower("MonkeyApprentice").id)])
    assert not _run_until(world, chk, ticks=10), "the opponent's sale"
    world.step(a0=[SellTower(world.match_tower(0, appr))])
    assert chk(world.shim()) or _run_until(world, chk)
    assert chk.info["tower_id"] == appr.id


def test_send_predicate_and_its_modifiers(world):
    tracker = ToggleTracker()
    pl = _planner(world, tracker)
    a = SendBloons("GreenGroup1")
    chk = _check_of(pl.plan(a, world.shim(tracker)))
    world.step(a1=[SendBloons("GreenGroup1")])
    assert not _run_until(world, chk, tracker, ticks=30), "the opponent's send on our field"
    world.step(a0=[a])
    assert chk(world.shim(tracker)) or _run_until(world, chk, tracker, ticks=200)
    assert chk.event.player == 0 and chk.event.side == 1 and chk.mismatch is None
    # two equal sends need two events: the claimed one does not verify the second
    chk2 = _check_of(pl.plan(a, world.shim(tracker)))
    assert not chk2(world.shim(tracker))
    world.step(a0=[a])
    assert chk2(world.shim(tracker)) or _run_until(world, chk2, tracker, ticks=200)
    assert chk2.event is not chk.event


def test_send_modifier_mismatch_corrects_the_tracker():
    from bloonsim.match.events import Event, EventKind

    log = EventLog()
    tracker = ToggleTracker("off")
    obs = SimpleNamespace(player=0, tick=100, events=())
    est = SimpleNamespace(observation=obs, events=log, hud=SimpleNamespace(toggles=tracker.toggles()))
    gd = SimpleNamespace(send=lambda name: SimpleNamespace(bloon="Green"))
    pl = SimpleNamespace(tracker=tracker, gd=gd, _moab_class=lambda bs: False)
    chk = MemoryActionPlanner.memory_check(pl, SendBloons("GreenGroup1"), est)
    # the client sent it camo: the toggle was on although the bot believed it off
    log.extend([Event(EventKind.SEND_QUEUED, 100, 0, 1, {"bloonset": "GreenGroup1", "camo": True, "regrow": False})])
    assert chk(SimpleNamespace(observation=SimpleNamespace(player=0, tick=101), events=log))
    assert chk.mismatch and "camo=True" in chk.mismatch
    assert tracker.toggles() == {"camo": True, "regrow": False} and tracker.corrections
    # the opponent's camo wave on our field corrects nothing
    t2 = ToggleTracker("off")
    pl.tracker = t2
    chk = MemoryActionPlanner.memory_check(pl, SendBloons("GreenGroup1"), est)
    log.extend([Event(EventKind.SEND_QUEUED, 101, 1, 0, {"bloonset": "GreenGroup1", "camo": True, "regrow": False})])
    assert not chk(SimpleNamespace(observation=SimpleNamespace(player=0, tick=102), events=log))
    assert t2.toggles() == {"camo": False, "regrow": False}


def _ready_powers(world):
    for p in world.m.state.players:  # the boosts start on their 30 s cooldown: make them ready
        for t in p.powers:
            t.elapsed = 60.0
    world.step(2)


def test_power_predicate(world):
    _ready_powers(world)
    pl = _planner(world)
    ready = [p for p in world.obs.me.powers if p.uses_left > 0 and p.ready_in <= 0 and "Bloon" in p.power]
    if not ready:
        pytest.skip("no ready Bloon power on the board")
    pw = ready[0].power
    chk = _check_of(pl.plan(ActivatePower(pw), world.shim()))
    world.step(a1=[ActivatePower(pw)])
    assert not _run_until(world, chk, ticks=10), "the opponent's power"
    world.step(a0=[ActivatePower(pw)])
    assert chk(world.shim()) or _run_until(world, chk, ticks=20)
    assert chk.event.player == 0


def test_ability_predicate_reads_the_timer():
    def obs(left, tick, tid=5):
        tv = SimpleNamespace(id=tid, type_name="X", ability_ready=((0, left),))
        return SimpleNamespace(player=0, tick=tick, my_board=SimpleNamespace(towers=(tv,)))

    est = SimpleNamespace(observation=obs(0.0, 10))
    pl = SimpleNamespace(_tower=lambda e, i: next(t for t in e.observation.my_board.towers if t.id == i),
                         ability_rise_s=0.5)
    chk = MemoryActionPlanner.memory_check(pl, UseAbility(5), est)
    assert not chk(SimpleNamespace(observation=obs(0.0, 11)))
    assert not chk(SimpleNamespace(observation=obs(0.0, 12, tid=6))), "another tower"
    assert chk(SimpleNamespace(observation=obs(44.9, 13))) and chk.frame_tick == 13


def test_planner_steps_replace_every_screen_check(world):
    """No screen predicate is left: the select step's panel check is a fixed wait, every action kind with an effect
    in memory has exactly one memory verify, CollectAt included ([live-collect]: the pickup gone, the cash up)."""
    from bloonsim.match.actions import CollectAt

    _ready_powers(world)
    pl = _planner(world)
    sh = world.shim()
    chip = next(t for t in world.obs.my_board.towers if t.type_name == "Bloonchipper")
    x, y = _legal_spot(world, 0, "BananaFarm")
    cases = [PlaceTower("BananaFarm", x, y), UpgradeTower(chip.id, 1), SellTower(chip.id),
             SetTargeting(chip.id, "Last"), SendBloons("GreenGroup1"), UseAbility(chip.id)]
    ready = [p for p in world.obs.me.powers if p.uses_left > 0 and p.ready_in <= 0 and "Bloon" in p.power]
    assert ready
    cases.append(ActivatePower(ready[0].power))
    for a in cases:
        steps = pl.plan(a, sh)
        assert all(isinstance(s.check, MemCheck) for s in steps if s.kind == "verify"), a
        assert len([s for s in steps if s.kind == "verify"]) == 1, a
        assert not any(s.note == "upgrade panel open" for s in steps), a
    v = [s for s in pl.plan(CollectAt(100.0, 100.0), sh) if s.kind == "verify"]
    assert len(v) == 1 and isinstance(v[0].check, MemCheck)
    panel = [s for s in pl.plan(UpgradeTower(chip.id, 1), sh) if s.kind == "wait" and "panel" in s.note]
    assert panel and panel[0].seconds == pl.panel_wait_s


# ------------------------------------------------------------------------------------------------------------------
# toggles, the shim
# ------------------------------------------------------------------------------------------------------------------
def test_toggle_tracker():
    t = ToggleTracker()
    assert t.toggles() == {"camo": False, "regrow": False}
    t.clicked("camo")
    assert t.toggles()["camo"] is True and t.clicks == 1
    # the planner leaves the state it wanted (clicks when known and different, or unknown and wanted on)
    assert ToggleTracker.believed_after({"camo": True, "regrow": False}, False, True) == {"camo": False,
                                                                                           "regrow": True}
    assert ToggleTracker.believed_after({"camo": None, "regrow": None}, False, True) == {"camo": None,
                                                                                         "regrow": True}
    # the XOR correction survives clicks made after the corrected send
    t = ToggleTracker()
    believed = {"camo": False, "regrow": False}
    t.clicked("regrow")  # a later send turned regrow on
    assert t.correct(believed, {"camo": True, "regrow": False})  # the earlier wave came out camo: camo was on
    assert t.toggles() == {"camo": True, "regrow": True}
    assert not t.correct({"camo": True, "regrow": True}, {"camo": True, "regrow": True})
    u = ToggleTracker("unknown")
    assert u.toggles() == {"camo": None, "regrow": None}
    u.clicked("camo")
    assert u.toggles()["camo"] is None
    u.correct({"camo": None, "regrow": None}, {"camo": False, "regrow": True})
    assert u.toggles() == {"camo": False, "regrow": True}
    u.reset()
    assert u.toggles() == {"camo": None, "regrow": None}


def test_shim_powers_and_toggles_are_live(world):
    tracker = ToggleTracker()
    sh = world.shim(tracker)
    assert sh.hud.upgrade is None and sh.hud.toggles == {"camo": False, "regrow": False}
    tracker.clicked("camo")
    assert sh.hud.toggles["camo"] is True, "read at access time (the executor plans from a shim made earlier)"
    pw = sh.hud.powers
    assert len(pw) == len(world.obs.me.powers) and [p.index for p in pw] == list(range(len(pw)))
    for p, v in zip(pw, world.obs.me.powers):
        assert p.enabled == (v.uses_left > 0 and v.ready_in <= 0) and p.uses_left == v.uses_left
        assert p.cooldown_frac is not None and 0.0 <= p.cooldown_frac <= 1.0


# ------------------------------------------------------------------------------------------------------------------
# the actuator: arming, the gate, an armed run against the world
# ------------------------------------------------------------------------------------------------------------------
class FakeBackend:
    """Records every event (an armed backend's stand-in: never posts anything)."""

    def __init__(self):
        self.events = []
        self.lock = threading.Lock()

    def _w(self, *e):
        with self.lock:
            self.events.append(e)

    def move(self, x, y):
        self._w("move", x, y)

    def click(self, x, y, button="left"):
        self._w("click", x, y)

    def down(self, x, y):
        self._w("down", x, y)

    def up(self, x, y):
        self._w("up", x, y)

    def key(self, name):
        self._w("key", name)

    def sleep(self, s):
        pass


class WorldFeed:
    """The feed side the actuator uses: the world's importer and ``note_results``."""

    def __init__(self, world):
        self.importer = world.imp
        self.results = []

    def note_results(self, results):
        self.results.extend(results)


def _executor(planner, backend, **kw):
    from bloonsim.screen.actuator import AsyncExecutor

    return AsyncExecutor(backend, planner, retries=0, **kw)


OK_GUARD = GuardResult(True, "planted offline Training match", mode="Training")


def test_arming_needs_a_passed_guard_and_dry_runs_a_dry_backend(world):
    from bloonsim.screen.actuator import DryRunBackend

    pl = _planner(world)
    with pytest.raises(ValueError, match="refusing to arm"):
        ScreenActuator(WorldFeed(world), _executor(pl, FakeBackend(), start=False), dry_run=False)
    with pytest.raises(ValueError, match="refusing to arm"):
        ScreenActuator(WorldFeed(world), _executor(pl, FakeBackend(), start=False), dry_run=False,
                       guard=GuardResult(False, "online"))
    with pytest.raises(ValueError, match="DryRunBackend"):
        ScreenActuator(WorldFeed(world), _executor(pl, FakeBackend(), start=False), dry_run=True)
    a = ScreenActuator(WorldFeed(world), _executor(pl, DryRunBackend(), start=False), dry_run=True)
    a.close()


def _drive(world, act, until, *, apply=None, seconds=8.0):
    """Frames at about 60 Hz on the wall clock until ``until()``; ``apply(world)`` is called every frame (the
    "game" applying a clicked action)."""
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end and not until():
        if apply is not None:
            apply(world)
        world.step()
        act.observe(world.stamped(time.monotonic()))
        time.sleep(1 / 120)
    act.observe(world.stamped(time.monotonic()))


def test_armed_actuator_verifies_by_memory(world, tmp_path):
    backend = FakeBackend()
    pl = _planner(world)
    feed = WorldFeed(world)
    log = tmp_path / "act.jsonl"
    act = ScreenActuator(feed, _executor(pl, backend), dry_run=False, guard=OK_GUARD, log_path=log,
                         clock=time.monotonic)
    act.observe(world.stamped(time.monotonic()))
    x, y = _legal_spot(world, 0, "BananaFarm")
    a = PlaceTower("BananaFarm", x, y)
    t = act.submit(a, decision=3, tick=int(world.obs.tick), early=False)
    applied = []

    def game(w):  # the client applies the placement once the last click was posted
        if not applied and t.t_last_input is not None and len(backend.events) >= 3:
            w.step(a0=[a])
            applied.append(w.obs.tick)

    _drive(world, act, lambda: t.done.is_set() and act.rows, apply=game)
    act.close()
    assert applied and t.ok, (t.result, act.rows)
    row = json.loads(log.read_text().splitlines()[0])
    assert set(ACTUATION_FIELDS) <= set(row)
    assert row["ok"] and not row["dry_run"] and row["decision"] == 3 and row["kind"] == "PlaceTower"
    assert row["verify_tick"] is not None and row["verify_tick"] > row["tick"]
    assert row["t_first_input"] <= row["t_last_input"] <= row["t_verified"]
    assert row["verify_source_t"] is not None and row["effect"]["type"] == "BananaFarm"
    assert backend.events[0][0] == "click" and any(e[0] == "click" for e in backend.events[1:])
    assert feed.results and feed.results[0].accepted and feed.results[0].info["tower_id"] == row["effect"]["tower_id"]


def test_unverified_action_fails_without_retry(world, tmp_path):
    backend = FakeBackend()
    pl = _planner(world)
    pl.verify_timeout_s = 0.3
    act = ScreenActuator(WorldFeed(world), _executor(pl, backend, publish_slack=0.1), dry_run=False, guard=OK_GUARD,
                         clock=time.monotonic)
    act.observe(world.stamped(time.monotonic()))
    x, y = _legal_spot(world, 0, "BananaFarm")
    t = act.submit(PlaceTower("BananaFarm", x, y), decision=1, tick=int(world.obs.tick), early=False)
    _drive(world, act, lambda: t.done.is_set() and act.rows)
    act.close()
    row = act.rows[0]
    assert not row["ok"] and row["reason"].startswith("verify failed") and row["attempts"] == 1
    clicks = [e for e in backend.events if e[0] == "click"]
    assert len(clicks) == 2, "shop + field, once: no retry of an action that may have happened"


def test_stop_file_and_caps_disarm(world, tmp_path):
    backend = FakeBackend()
    pl = _planner(world)
    stop = tmp_path / "STOP"
    act = ScreenActuator(WorldFeed(world), _executor(pl, backend), dry_run=False, guard=OK_GUARD,
                         clock=time.monotonic, stop_file=stop, max_rate_s=1.0, rate_window_s=2.0, max_actions=4)
    act.observe(world.stamped(time.monotonic()))
    stop.write_text("")
    assert act.disarm_reason() and "stop file" in act.disarmed
    assert act.submit(SendBloons("GreenGroup1"), decision=1, tick=1, early=False) is None
    act.close()
    assert not backend.events and act.rows[0]["reason"].startswith("disarmed")
    # the rate cap (live-caps-pro: an order counts at its first input): more than 2 orders in 2 s; the third
    # order's first input is refused, nothing of it reaches the backend
    def sync(backend, **kw):
        a = ScreenActuator(WorldFeed(world), _executor(pl, backend, start=False, verify=False), dry_run=False,
                           guard=OK_GUARD, clock=time.monotonic, synchronous=True, **kw)
        a.observe(world.stamped(time.monotonic()))
        return a

    backend = FakeBackend()
    act = sync(backend, max_rate_s=1.0, rate_window_s=2.0, max_actions=100)
    n = []
    for k in range(3):
        act.submit(SendBloons("GreenGroup1"), decision=1, tick=k, early=False)
        n.append(len(backend.events))
    assert act.disarmed and "rate cap: 3 orders in 2 s (cap 2: 1/s over 2 s (set by the caller))" in act.disarmed
    assert n[0] > 0 and n[1] > n[0] and n[2] == n[1], n
    assert "rate cap" in act.rows[-1]["reason"] and not act.rows[-1]["ok"]
    act.close()
    # the action cap
    backend = FakeBackend()
    act = sync(backend, max_rate_s=None, max_actions=2)
    for k in range(3):
        act.submit(SendBloons("GreenGroup1"), decision=1, tick=k, early=False)
    assert act.disarmed and "action cap: order 3 of the match (cap 2: set by the caller)" in act.disarmed
    act.close()


def test_the_gate_refuses_every_event_once_disarmed(world):
    from bloonsim.live.actuate import Disarmed

    backend = FakeBackend()
    act = ScreenActuator(WorldFeed(world), _executor(_planner(world), backend, start=False), dry_run=False,
                         guard=OK_GUARD, clock=time.monotonic)
    g = act.gate
    g.click(1.0, 2.0)
    act.disarm("test")
    for call in (lambda: g.click(1, 2), lambda: g.move(1, 2), lambda: g.key("1"), lambda: g.down(1, 2),
                 lambda: g.up(1, 2)):
        with pytest.raises(Disarmed):
            call()
    assert backend.events == [("click", 1.0, 2.0)]
    act.close()


def test_the_gate_tracks_toggle_clicks(world):
    from bloonsim.screen.actuator import DryRunBackend

    tracker = ToggleTracker()
    pl = _planner(world, tracker)
    act = ScreenActuator(WorldFeed(world), _executor(pl, DryRunBackend(), start=False, verify=False,
                                                     sleep=lambda s: None), dry_run=True,
                         clock=time.monotonic, synchronous=True)
    world.obs = replace(world.obs, round=12)  # the camo toggle unlocks at round 12
    act.observe(world.stamped(0.0))
    act.submit(SendBloons("GreenGroup1", camo=True), decision=1, tick=1, early=False)
    assert tracker.toggles()["camo"] is True and tracker.clicks == 1
    act.submit(SendBloons("GreenGroup1", camo=True), decision=2, tick=2, early=False)
    assert tracker.clicks == 1, "already on: no click"
    act.submit(SendBloons("GreenGroup1"), decision=3, tick=3, early=False)
    assert tracker.toggles()["camo"] is False and tracker.clicks == 2
    act.close()
    assert [r["ok"] for r in act.rows] == [True, True, True] and all(r["dry_run"] for r in act.rows)


# ------------------------------------------------------------------------------------------------------------------
# the dry-run chain over the synthetic trace (lockstep)
# ------------------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def export(gd, tmp_path_factory):
    import test_loop as tl

    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = tl._match(gd)
    path = tmp_path_factory.mktemp("actuate") / "synthetic.btrace"
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "source": "bloonsim"}}, chunk_bytes=16384) as w:
        w.records(ex.header_records(m.state))
        for k in range(tl.TICKS):
            if k in tl.SENDS:
                m.submit(1, [SendBloons(tl.SENDS[k])], at_tick=m.state.tick)
            m.step()
            for slot in (0, 1):
                w.records(ex.frame_records(m.state, slot))
    return path, m.state.config, (ex.tower_names, ex.power_names)


def test_dry_run_chain_plans_every_action(gd, export, tmp_path):
    import test_loop as tl

    from bloonsim.live.loop import LiveLoop, make_search_player
    from bloonsim.live.run import build_actuator, planner_for
    from bloonsim.match.match import match_info
    from bloonsim.screen.actuator import DryRunBackend

    feed, clock = tl._feed(gd, export, fast=True)
    imp = feed.importer
    lp = make_search_player(gd, 0, match_info(imp.ms, gd, 0), workers=0, clock=clock,
                            overrides=dict(tl.SMALL, react_stamp_ticks=11))
    backend = DryRunBackend()
    act = build_actuator(feed, planner_for(_calib(imp.ms.sides[0].map_side), gd, imp, 0), backend, dry_run=True,
                         guard=None, log_path=str(tmp_path / "act.jsonl"), stop_file=None, clock=clock,
                         max_rate_s=None, max_actions=None, synchronous=True, verify=False, sleep=lambda s: None)
    submitted = []
    inner_submit = act.submit

    def submit(a, **kw):
        submitted.append(a)
        return inner_submit(a, **kw)

    act.submit = submit
    loop = LiveLoop(feed, lp, act, clock, realtime=False, log_path=str(tmp_path / "lat.jsonl"))
    try:
        summary = loop.run()
    finally:
        act.close()
        lp.forks.close()
    assert summary["errors"] == 0, summary.get("first_errors")
    rows = [json.loads(x) for x in (tmp_path / "act.jsonl").read_text().splitlines()]
    # [W8 / W10] the steps go out through the transaction Runner (one transaction per started decision, a later one
    # held while it runs): every submitted step has its row; the decisions' returned action count is not the count
    assert submitted and len(rows) == len(submitted)
    assert act.summary()["plan_error_total"] == 0, act.summary()["plan_error_reasons"]
    for r in rows:
        assert set(ACTUATION_FIELDS) <= set(r), set(ACTUATION_FIELDS) - set(r)
        assert r["ok"] and r["dry_run"] and r["t_first_input"] is not None and r["t_verified"] is None
    lat = {r["seq"]: r for r in map(json.loads, (tmp_path / "lat.jsonl").read_text().splitlines())}
    # every row joins the latency row of the decision that started its transaction; a paced later step carries the
    # frame tick it went out on (``t<tick>``, at or after the decision's)
    assert all(r["decision"] in lat and int(r["decision_id"][1:]) >= lat[r["decision"]]["tick"] for r in rows)
    assert backend.log, "the clicks were planned and 'posted' to the dry-run backend"


# ------------------------------------------------------------------------------------------------------------------
# [live-aim-act] --online, the aim gesture on the in-process ring, the aim predicate
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["Arena", "Training", "Assault"])
@pytest.mark.parametrize("line", ["I accept the ban risk", "yes", None])
@pytest.mark.parametrize("word", ["matchmaking", "recording", None])
def test_guard_allow_online_matrix(tmp_path, mode, line, word):
    """A live online match is accepted with ``allow_online`` only when the mode file says matchmaking, the typed
    line was given and the match is an Arena match; without ``allow_online`` it is refused as before."""
    from bloonsim.live.actuate import ONLINE_CONFIRM

    mf = tmp_path / "btdb_recorder.mode"
    if word is not None:
        mf.write_text(word + "\n")
    kw = dict(match=_rec(online_flag=1), notes=OFFLINE_NOTE, online_line=line, mode_file=mf)
    r = OfflineGuard.check(_hdr(live_online=True), _setups(mode), allow_online=True, **kw)
    want = word == "matchmaking" and line == ONLINE_CONFIRM and mode == "Arena"
    assert r.ok == want, r
    if want:
        assert r.mode == "Arena" and "Arena" in r.reason and r.facts["mode_file"]["mode"] == "matchmaking"
    elif word != "matchmaking":
        assert "mode file" in r.reason, r
    r0 = OfflineGuard.check(_hdr(live_online=True), _setups(mode), allow_online=False, **kw)
    assert not r0.ok and "online" in r0.reason


def test_guard_allow_online_refuses_spectating_and_changes_nothing_offline(tmp_path, monkeypatch):
    import bloonsim.live.actuate as actuate
    from bloonsim.live.actuate import ONLINE_CONFIRM, read_mode_file

    mf = tmp_path / "btdb_recorder.mode"
    mf.write_text("matchmaking")
    on = dict(allow_online=True, online_line=ONLINE_CONFIRM, mode_file=mf)
    r = OfflineGuard.check(_hdr(live_online=True, spectating=True, local_slot=-1), _setups("Arena"), notes=OFFLINE_NOTE,
                           **on)
    assert not r.ok and "spectating" in r.reason
    assert not OfflineGuard.check(_hdr(live_online=True), _setups("Arena"), match=_rec(online_flag=1, spectating=1),
                                  **on).ok
    assert OfflineGuard.check(_hdr(), _setups(), match=_rec(), notes=OFFLINE_NOTE, **on).ok  # offline Training: as today
    r = OfflineGuard.check(_hdr(), _setups("Arena"), match=_rec(), notes=OFFLINE_NOTE, **on)
    assert not r.ok and "not in" in r.reason  # allow_online is for a live online match only
    # no mode_file given: the default path is read; a default build ('default' or no file) refuses every online
    # match, a matchmaking build takes the Arena one (a temp file stands in for the build's)
    default_mf = tmp_path / "default_build.mode"
    monkeypatch.setattr(actuate, "DEFAULT_MODE_FILE", default_mf)
    for word in (None, "default", "matchmaking"):
        if word is not None:
            default_mf.write_text(word + "\n")
        assert read_mode_file() == word
        r = OfflineGuard.check(_hdr(live_online=True), _setups("Arena"), match=_rec(online_flag=1),
                               allow_online=True, online_line=ONLINE_CONFIRM)
        if word == "matchmaking":
            assert r.ok and r.facts["mode_file"]["path"] == str(default_mf), r
        else:
            assert not r.ok and "mode file" in r.reason and str(default_mf) in r.reason, r
    # the recorded private match still needs allow_private (allow_online does not take Assault)
    hdr, rec = _hdr(live_online=True, local_slot=1), _rec(online_flag=1, local_slot=1)
    assert not OfflineGuard.check(hdr, _setups("Assault", PRIVATE_RULES), match=rec, notes=PRIVATE_NOTES,
                                  allow_modes=("Assault",), **on).ok
    assert OfflineGuard.check(hdr, _setups("Assault", PRIVATE_RULES), match=rec, notes=PRIVATE_NOTES,
                              allow_modes=("Assault",), allow_private=True, **on).ok


def _aim_setup(*, aim_button=True, pending=False, importer=None):
    from dataclasses import replace

    from bloonsim.match.observation import TowerView
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.geometry import WindowInfo, sim_ui_geometry
    from bloonsim.screen.layout import sim_ui_layout

    lay = sim_ui_layout()
    buttons = dict(lay.buttons)
    if aim_button:
        buttons["aim"] = buttons["target"]  # a stand-in rect (the real one comes from the owner's screenshot)
    lay = replace(lay, buttons=buttons, options=dict(lay.options, pending_buttons=["aim"] if pending else []))
    fw, fh = sim_ui_geometry().frame_size
    cal = Calibration(sim_ui_geometry(window=WindowInfo(10.0, 20.0, float(fw), float(fh), 1.0, 1, "BTDB", "")), lay,
                      "park", "left")
    towers = (TowerView(1, "DartlingGun", 100.0, 100.0, 0, 0, "tower", "ManualPassive", (), 0),
              TowerView(2, "MortarTower", 60.0, 250.0, 0, 0, "tower", "ManualActive", (), 0),
              TowerView(3, "DartMonkey", 30.0, 30.0, 0, 0, "tower", "First", (), 0))

    def obs(tick=100):
        return SimpleNamespace(tick=tick, player=0, my_board=SimpleNamespace(towers=towers, map_side="left"))

    planner = MemoryActionPlanner(cal, None, ("DartlingGun", "MortarTower", "DartMonkey"), (), importer=importer)
    return cal, planner, obs


def _through_the_ring(steps, cal):
    """Run ``steps`` through ``WindowInput`` -> ``InProcBackend`` -> the drain's Python mirror; the handler events."""
    from bloonsim.btv.inproc import InProcBackend, InputDrain, InputSeg
    from bloonsim.live.run import WindowInput
    from bloonsim.screen.actuator import Executor

    drain = InputDrain()
    inner = InProcBackend(seg=InputSeg(drain.buf), hold_ms=0, sleep=lambda s: drain.tick(), poll_s=0.0)
    ex = Executor(WindowInput(inner, lambda: cal.geometry.window), None)
    for s in steps:
        ex._do(s)
    return drain.delivered


def test_dartling_aim_is_one_pointer_move_at_the_window_point():
    from bloonsim.match.actions import SetAimPoint

    cal, planner, obs = _aim_setup()
    steps = planner.plan(SetAimPoint(1, 150.0, 200.0), SimpleNamespace(observation=obs()))
    assert [s.kind for s in steps] == ["move"], steps  # no importer: no predicate; no click, no selection
    ev = _through_the_ring(steps, cal)
    wx, wy = cal.geometry.side_to_frame("left", 150.0, 200.0)  # window points = frame px at backing scale 1
    assert [e[0] for e in ev] == ["mouseMoved"]
    assert (ev[0][1], ev[0][2]) == pytest.approx((wx, wy), abs=1e-3)
    sx, sy = cal.geometry.side_to_screen("left", 150.0, 200.0)
    assert (sx - 10.0, sy - 20.0) == pytest.approx((wx, wy))  # the screen point minus the window origin
    # a point outside the map is clamped into it (the client ignores the pointer there)
    ev = _through_the_ring(planner.plan(SetAimPoint(1, 152.0, 368.0), SimpleNamespace(observation=obs())), cal)
    assert (ev[0][1], ev[0][2]) == pytest.approx(cal.geometry.side_to_frame("left", 152.0, 319.5), abs=1e-3)


def test_mortar_aim_selects_clicks_the_target_button_then_the_field_point():
    from bloonsim.match.actions import SetAimPoint

    cal, planner, obs = _aim_setup()
    ev = _through_the_ring(planner.plan(SetAimPoint(2, 120.0, 90.0), SimpleNamespace(observation=obs())), cal)
    names = [e[0] for e in ev]
    click = ["mouseMoved", "mouseDown", "mouseUp"]
    assert names == click * 3 + ["keyDown", "keyUp"], names  # select, target button, field point, Escape
    g = cal.geometry
    want = [g.side_to_frame("left", 60.0, 250.0), g.canon_to_frame(*cal.resolved.button_centre("aim")),
            g.side_to_frame("left", 120.0, 90.0)]
    for k, (wx, wy) in enumerate(want):
        for e in ev[3 * k:3 * k + 3]:
            assert (e[1], e[2]) == pytest.approx((wx, wy), abs=1e-3), (k, e)


def test_mortar_aim_is_refused_until_the_layout_has_the_target_button():
    from bloonsim.match.actions import SetAimPoint
    from bloonsim.screen.actuator import PlanError
    from bloonsim.screen.layout import live_guess_layout

    assert _aim_setup()[1].can_aim_mortar()
    for kw in ({"aim_button": False}, {"pending": True}):
        _cal, planner, obs = _aim_setup(**kw)
        assert not planner.can_aim_mortar()
        with pytest.raises(PlanError, match="target button"):
            planner.plan(SetAimPoint(2, 120.0, 90.0), SimpleNamespace(observation=obs()))
        assert planner.plan(SetAimPoint(1, 120.0, 90.0), SimpleNamespace(observation=obs()))  # the Dartling: a move
    assert "aim" in live_guess_layout().options["pending_buttons"] and "aim" not in live_guess_layout().buttons
    _cal, planner, obs = _aim_setup()
    with pytest.raises(PlanError, match="not a manual mode"):
        planner.plan(SetAimPoint(3, 120.0, 90.0), SimpleNamespace(observation=obs()))


def test_aim_predicate_reads_the_manual_aim_point():
    """True once a later frame's tower record carries ``manual_x/y`` within 8 units of the target; false on the plan's
    own frame, without the move, on a v2 record (NaN) and on the opponent's frame."""
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.actions import SetAimPoint

    nan = float("nan")
    imp = SimpleNamespace(tower_ids=[{901: 1, 902: 2}, {901: 7}], ctx=SimpleNamespace(xy=lambda s, x, y: (x, y)))
    _cal, planner, obs = _aim_setup(importer=imp)

    def est(tick, mx, my, other=(40.0, 40.0)):
        recs = [{"id": 901, "manual_x": mx, "manual_y": my}, {"id": 902, "manual_x": 5.0, "manual_y": 5.0}]
        frames = {0: SimpleNamespace(towers=recs),
                  1: SimpleNamespace(towers=[{"id": 901, "manual_x": other[0], "manual_y": other[1]}])}
        return SimpleNamespace(observation=obs(tick), snapshot=LiveSnapshot(tick=tick, frames=frames))

    steps = planner.plan(SetAimPoint(1, 150.0, 200.0), est(100, 40.0, 40.0))
    assert [s.kind for s in steps] == ["move", "verify"]
    chk = _check_of(steps)
    assert not chk(est(100, 150.0, 200.0)), "the plan's own frame is not an effect"
    assert not chk(est(101, 40.0, 40.0)), "not moved"
    assert not chk(est(102, nan, nan)), "no aim field (v2)"
    assert not chk(est(103, 40.0, 40.0, other=(150.0, 200.0))), "the opponent's tower 901 (slot 1's frame)"
    assert not chk(est(104, 158.1, 200.0)), "8.1 units off"
    assert chk(est(105, 155.0, 204.0)) and chk.frame_tick == 105
    assert chk.effect() == {"tower_id": 1, "manual_x": 155.0, "manual_y": 204.0}
    # the Mortar's predicate is the same field, on its own tower record
    m = _check_of(planner.plan(SetAimPoint(2, 5.0, 5.0), est(100, 40.0, 40.0)))
    assert m(est(101, 40.0, 40.0))


def test_aims_do_not_count_towards_the_caps():
    from bloonsim.match.actions import SetAimPoint

    assert not ScreenActuator._counts(SetAimPoint(1, 1.0, 1.0)) and ScreenActuator._counts(SellTower(3))


# ------------------------------------------------------------------------------------------------------------------
# [live-actuator-queue] the executor's queue rules (E10 match 2: 100 of 115 sends failed verification, each held the
# queue ~2 s, frame -> first input p50 3.3 s / p90 9.3 s; 131 submitted, 130 rows)
# ------------------------------------------------------------------------------------------------------------------
SHOP_PT = (5.0, 5.0)


class QueueGame:
    """A fake client on the wall clock: a click on a send cell queues that send on the opponent's field (unless the
    cell is ``broken``: the click lands, nothing happens), a shop click then a field click places a BananaFarm.
    ``frame()`` is one engine tick: the effects clicked since the last tick become the importer's events."""

    def __init__(self, planner, broken=()):
        from bloonsim.match.events import Event, EventKind

        self._E, self._K = Event, EventKind
        self.planner = planner
        self.broken = set(broken)
        self.lock = threading.Lock()
        self.clicks = []  # (t, x, y)
        self._new = []
        self._armed = False
        self.tick = 100
        self.round = 3

    # the backend side (the executor's thread)
    def move(self, x, y):
        pass

    def click(self, x, y, button="left"):
        with self.lock:
            self.clicks.append((time.monotonic(), x, y))
            bs = self.planner.set_at.get((x, y))
            if bs is not None:
                if bs not in self.broken:
                    self._new.append(("send", bs))
            elif (x, y) == SHOP_PT:
                self._armed = True
            elif self._armed:
                self._armed = False
                self._new.append(("place", (x, y)))

    def down(self, x, y):
        pass

    def up(self, x, y):
        pass

    def key(self, name):
        pass

    def sleep(self, s):
        time.sleep(s)

    def clicks_on(self, pt):
        with self.lock:
            return [c for c in self.clicks if (c[1], c[2]) == pt]

    # the frame side (the test's loop thread)
    def frame(self):
        self.tick += 1
        with self.lock:
            new, self._new = self._new, []
        evs = []
        for what, v in new:
            if what == "send":
                evs.append(self._E(self._K.SEND_QUEUED, self.tick, 0, 1, {"bloonset": v, "camo": False,
                                                                          "regrow": False}))
            else:
                evs.append(self._E(self._K.TOWER_PLACED, self.tick, 0, 0, {"type": "BananaFarm", "x": v[0],
                                                                           "y": v[1], "tower_id": self.tick}))
        obs = SimpleNamespace(tick=self.tick, round=self.round, player=0, events=tuple(evs), match_over=False,
                              me=SimpleNamespace(cash=5000.0, powers=()),
                              my_board=SimpleNamespace(map_side="left", towers=()))
        t = time.monotonic()
        return SimpleNamespace(seq=self.tick, observation=obs, estimate=SimpleNamespace(observation=obs),
                               t_capture_start=t, t_capture_end=t, t_built=t, t_perceived=t, game_t=t)


class QueuePlanner:
    """Clicks only (a send: its cell; a placement: shop, ``place_wait_s``, field) and the real memory predicates
    (``MemoryActionPlanner.memory_check``) as the order's one ``verify`` step."""

    def __init__(self, place_wait_s=0.0):
        from bloonsim.screen.actuator import Timing

        self.timing = Timing()
        self.place_wait_s = place_wait_s
        self.set_at = {}
        self._mem = SimpleNamespace(tracker=None, gd=None, _moab_class=lambda bs: False, place_tol=2.0,
                                    locked_toggles=lambda o: {})

    def cell(self, bs):
        for pt, name in self.set_at.items():
            if name == bs:
                return pt
        pt = (1000.0 + len(self.set_at), 0.0)
        self.set_at[pt] = bs
        return pt

    def _deselect(self):
        return []

    def plan(self, action, est):
        from bloonsim.screen.actuator import Step

        chk = MemoryActionPlanner.memory_check(self._mem, action, est)
        if isinstance(action, SendBloons):
            steps = [Step("click", self.cell(action.bloonset), note=f"send {action.bloonset}"), Step("wait", seconds=0.02)]
        else:
            steps = [Step("click", SHOP_PT, note="shop"), Step("wait", seconds=self.place_wait_s),
                     Step("click", (float(action.x), float(action.y)), note="place"), Step("wait", seconds=0.02)]
        return steps + [Step("verify", note=chk.note, timeout=1.0, check=chk)]


def _queue_actuator(broken=(), *, detach=True, place_wait_s=0.0, **kw):
    from bloonsim.screen.actuator import AsyncExecutor

    planner = QueuePlanner(place_wait_s)
    game = QueueGame(planner, broken)
    ex = AsyncExecutor(game, planner, retries=0, publish_slack=0.1)
    act = ScreenActuator(SimpleNamespace(importer=None, note_results=lambda r: None), ex, dry_run=False,
                         guard=OK_GUARD, clock=time.monotonic, max_rate_s=None, max_actions=None,
                         detach_verify=detach, **kw)
    return act, game, planner


class _Frames:
    """The loop thread: ``game.frame()`` -> ``act.observe`` at about 60 Hz until stopped."""

    def __init__(self, act, game):
        self.act, self.game = act, game
        self._stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            with self.lock:
                self.act.observe(self.game.frame())
            time.sleep(1 / 60)

    def __enter__(self):
        with self.lock:
            self.act.observe(self.game.frame())
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self.thread.join(2.0)

    def submit(self, action, decision):
        """Submit on the newest frame (the decision's frame: its tick and source time)."""
        with self.lock:
            st = self.game.frame()
            self.act.observe(st)
            return self.act.submit(action, decision=decision, tick=int(st.observation.tick), early=False)

    def wait_rows(self, n, seconds=10.0):
        t_end = time.monotonic() + seconds
        while time.monotonic() < t_end and len(self.act.rows) < n:
            time.sleep(0.01)
        return len(self.act.rows) >= n


def _row_of(act, t):
    return next(r for r in act.rows if r["seq"] == t.seq)


def test_a_failing_send_does_not_delay_the_next_placement():
    """The send's cell is broken: its verification runs its 2 s window, but the placement submitted right after it
    is clicked at once and verified while the send is still open; the old blocking executor held it ~2 s."""
    act, game, planner = _queue_actuator(broken={"BlueGroup1"})
    with _Frames(act, game) as fr:
        ts = fr.submit(SendBloons("BlueGroup1"), 1)
        _until(lambda: ts.t_last_input is not None)  # [e10_match11] a queued purchase would go ahead of the send
        tp = fr.submit(PlaceTower("BananaFarm", 40.0, 50.0), 2)
        assert tp.wait(1.5), "the placement is verified long before the send's window ends"
        assert not ts.done.is_set(), "the send is still being verified"
        assert act.idle(), "an open send verification does not hold LiveLoop's aims"
        assert fr.wait_rows(2)
    act.close()
    rs, rp = _row_of(act, ts), _row_of(act, tp)
    assert rs["reason"] == "verify failed: send_queued BlueGroup1 on the opponent's field"
    assert rs["t_done"] - rs["t_last_input"] >= 1.9, "the send's window is its bound (2 s), not the 1 s step timeout"
    assert rp["ok"] and rp["effect"]["event"] == "tower_placed"
    issue = rp["t_first_input"] - rp["t_submit"]
    assert issue < 0.5, f"the placement waited {issue:.2f} s behind the failing send"
    assert rs["t_inputs_done"] <= rp["t_first_input"], "the send's clicks went out before the placement's"
    # the old rule (verification blocks the queue): the same placement waits the send's whole verification
    act, game, planner = _queue_actuator(broken={"BlueGroup1"}, detach=False)
    with _Frames(act, game) as fr:
        ts = fr.submit(SendBloons("BlueGroup1"), 1)
        _until(lambda: ts.t_last_input is not None)
        tp = fr.submit(PlaceTower("BananaFarm", 40.0, 50.0), 2)
        assert fr.wait_rows(2)
    act.close()
    rp = _row_of(act, tp)
    assert rp["t_first_input"] - rp["t_submit"] > 0.9


def _until(cond, timeout: float = 2.0) -> None:
    t_end = time.monotonic() + timeout
    while not cond() and time.monotonic() < t_end:
        time.sleep(0.002)
    assert cond()


def test_a_broken_cell_is_replanned_once_then_refused_until_the_next_round():
    act, game, planner = _queue_actuator(broken={"PinkGroup1"}, verify_bounds={"SendBloons": 0.3})
    a = SendBloons("PinkGroup1")
    with _Frames(act, game) as fr:
        t1 = fr.submit(a, 1)
        assert t1.wait(2.0) and fr.wait_rows(1)
        assert act.rows[-1]["reason"].startswith("verify failed")
        t2 = fr.submit(a, 2)  # the one re-plan
        assert t2 is not None
        assert fr.submit(a, 3) is None, "refused while the re-plan is open"
        assert "re-plan" in act.rows[-1]["reason"] and act.rows[-1]["reason"].startswith("refused: ")
        assert t2.wait(2.0) and fr.wait_rows(3)
        assert fr.submit(a, 4) is None and fr.submit(a, 5) is None
        assert "refused until round 4" in act.rows[-1]["reason"], act.rows[-1]["reason"]
        # another set is not touched by PinkGroup1's strikes
        tr = fr.submit(SendBloons("RedGroup1"), 6)
        assert tr is not None and tr.wait(2.0)
        assert tr.ok
        game.round = 4  # the next round: one more try of the broken cell
        t6 = fr.submit(a, 7)
        assert t6 is not None and t6.wait(2.0)
        assert fr.wait_rows(7)
    act.close()
    assert len(game.clicks_on(planner.cell("PinkGroup1"))) == 3, "d1, the re-plan d2, round 4's try: no more"
    s = act.summary()
    assert s["send_refused"] == {"PinkGroup1": 3} and s["refused_reasons"] == {"send_strikes": 3}
    assert s["rows"] == s["submitted"] == 7


def test_send_strikes_expire_after_the_retry_window():
    """One failure, then no re-send for more than ``send_retry_decisions`` decisions: the strike is forgotten (a
    later failure starts over at one)."""
    act, game, planner = _queue_actuator(send_retry_decisions=5)
    act.observe(game.frame())
    a = SendBloons("PinkGroup1")
    t = SimpleNamespace(action=a, seq=1, done=threading.Event(), ok=False)
    act._strike(t, {"decision": 10, "reason": "verify failed: x", "ok": False, "verify_tick": None})
    assert act.send_refusal(a, 12) is None  # the re-plan is allowed
    act._strike(t, {"decision": 12, "reason": "verify failed: x", "ok": False, "verify_tick": None})
    assert act.send_refusal(a, 30) is not None, "failed twice: refused for the round, whatever the decision"
    game.round += 1
    act.observe(game.frame())
    assert act.send_refusal(a, 31) is None, "a new round"
    act._strike(t, {"decision": 31, "reason": "verify failed: x", "ok": False, "verify_tick": None})
    act._strike(t, {"decision": 40, "reason": "verify failed: x", "ok": False, "verify_tick": None})
    assert act._send_strikes[("PinkGroup1", False, False)]["fails"] == 1, "the old strike expired (40 - 31 > 5)"
    assert act.send_refusal(a, 41) is None, "one failure: the re-plan"
    assert act.send_refusal(a, 47) is None and ("PinkGroup1", False, False) not in act._send_strikes, \
        "no re-send within 5 decisions: forgotten"
    # a verified send of the set clears its strikes; a modifier mismatch (verified) is not a broken cell either
    act._strike(t, {"decision": 50, "reason": "verify failed: x", "ok": False, "verify_tick": None})
    act._strike(t, {"decision": 51, "reason": "modifiers camo=True ...", "ok": False, "verify_tick": 999})
    assert ("PinkGroup1", False, False) not in act._send_strikes
    act.close()


def test_stale_and_superseded_orders_are_dropped_with_their_reason():
    # a placement whose clicks take 0.6 s holds the next orders: one goes stale, one is superseded
    act, game, planner = _queue_actuator(place_wait_s=0.6, max_order_age_s=0.4)
    with _Frames(act, game) as fr:
        slow = fr.submit(PlaceTower("BananaFarm", 40.0, 50.0), 1)
        stale = fr.submit(SendBloons("RedGroup1"), 2)
        assert fr.wait_rows(2, seconds=5.0)
        assert slow.wait(3.0)
    act.close()
    row = _row_of(act, stale)
    # [live-caps-pro] stale = behind its paced time (the slow placement's clicks), not the decision's age
    assert row["dropped"] and row["reason"].startswith("dropped: stale: "), row["reason"]
    assert "behind its paced time (> 0.4 s" in row["reason"], row["reason"]
    assert row["t_first_input"] is None and not game.clicks_on(planner.cell("RedGroup1")), "nothing clicked"
    assert act.summary()["dropped"] == 1 and act.summary()["refused_reasons"] == {"dropped": 1}
    act, game, planner = _queue_actuator(place_wait_s=0.6, max_order_age_s=None)
    with _Frames(act, game) as fr:
        fr.submit(PlaceTower("BananaFarm", 40.0, 50.0), 1)
        old = fr.submit(SendBloons("RedGroup1"), 2)
        new = fr.submit(SendBloons("RedGroup1"), 3)
        assert fr.wait_rows(3, seconds=5.0)
    act.close()
    # [live-priority] dropped at the newer order's submit, never waiting in the queue
    assert _row_of(act, old)["reason"] == \
        "dropped: superseded by decision 3 at submit (SendBloons RedGroup1 False False)"
    assert _row_of(act, new)["ok"] and len(game.clicks_on(planner.cell("RedGroup1"))) == 1


def test_same_tower_orders_wait_for_the_first_ones_verification():
    """Two orders on one tower conflict (the second one's plan reads the tier the first one changes): serialised on
    the first one's detached verification; an order on another tower is not held."""
    from bloonsim.screen.actuator import AsyncExecutor, Step, conflict_key

    assert conflict_key(UpgradeTower(7, 0)) == conflict_key(SellTower(7)) == 7 and conflict_key(SendBloons("X")) is None

    class P(QueuePlanner):
        def plan(self, action, est):
            pt = (float(action.tower_id), 9.0)
            return [Step("click", pt), Step("verify", note=f"tower {action.tower_id}", timeout=0.5,
                                            check=lambda e: False)]

    planner = P()
    game = QueueGame(planner)
    ex = AsyncExecutor(game, planner, retries=0, publish_slack=0.05, async_verify=True, verify_bounds={"*": 0.5})
    with _Frames(SimpleNamespace(observe=ex.observe), game):
        t0 = time.monotonic()
        a, b, c = ex.submit(UpgradeTower(7, 0)), ex.submit(UpgradeTower(8, 0)), ex.submit(UpgradeTower(7, 1))
        for t in (a, b, c):
            assert t.wait(5.0)
    ex.close()
    assert b.t_last_input - t0 < 0.4, "another tower: clicked at once"
    assert c.t_last_input >= a.t_done - 0.02, "tower 7's second order waited for the first one's verification"
    assert ex.conflict_wait_s > 0.2


def test_close_writes_a_row_for_every_submitted_order():
    """``close`` while the worker is busy and orders are queued: every one gets its row (match 2 lost one)."""
    act, game, planner = _queue_actuator(place_wait_s=0.5)
    with _Frames(act, game) as fr:
        ts = [fr.submit(PlaceTower("BananaFarm", 40.0, 50.0), 1)]
        ts += [fr.submit(SendBloons(f"Set{k}"), k + 2) for k in range(5)]
    act.close()
    assert len(act.rows) == act.submitted == 6
    assert {r["seq"] for r in act.rows} == {t.seq for t in ts}
    closed = [r for r in act.rows if r["reason"].startswith("executor closed")]
    assert len(closed) >= 4, [r["reason"] for r in act.rows]


def test_match2_shape_twenty_failing_sends_then_a_placement():
    """E10 match 2's shape (act.jsonl seqs 27-46: 20 BlueGroup1 / PinkGroup1 sends that never verified, one per
    decision, then the next placement): the placement is clicked within 0.5 s of its submit (match 2: 7.2 s), every
    send has its row, and each broken cell is clicked at most 4 of its 10 times (time scaled by 10: a decision
    every 0.1 s, the send window 0.2 s; match 2: 1 s and 2 s)."""
    act, game, planner = _queue_actuator(broken={"BlueGroup1", "PinkGroup1"}, verify_bounds={"SendBloons": 0.2})
    sets = ["BlueGroup1", "PinkGroup1"] * 10
    with _Frames(act, game) as fr:
        for k, bs in enumerate(sets):
            fr.submit(SendBloons(bs), k + 1)
            time.sleep(0.1)
        tp = fr.submit(PlaceTower("BananaFarm", 40.0, 50.0), 21)
        assert tp.wait(2.0) and tp.ok
        assert fr.wait_rows(21, seconds=6.0)
    act.close()
    rp = _row_of(act, tp)
    assert rp["t_first_input"] - rp["t_submit"] < 0.5
    assert len(act.rows) == act.submitted == 21
    sends = [r for r in act.rows if r["kind"] == "SendBloons"]
    assert all(r["reason"].startswith(("verify failed", "refused: ")) for r in sends)
    for bs in ("BlueGroup1", "PinkGroup1"):
        n = len(game.clicks_on(planner.cell(bs)))
        assert 2 <= n <= 4, (bs, n)  # the first, those in flight before its failure came back, the one re-plan
    assert sum(1 for r in sends if r["reason"].startswith("refused: ")) >= 12


def test_collect_is_a_hover_verified_by_the_pickup_gone_before_expiry():
    """[live-collect] CollectAt: the pointer rests on each own pickup within 40 of the point (nearest first, at its
    plan-time position, the window point of ``field_pt``), no click; the check passes once a hovered pickup left the
    Observation before its expiry (the cash rise is recorded as ``paid``, not required: e10_match11), and not on the
    plan's own frame, an untouched pickup, an expiry, or a pickup that is not hovered. No pickup near: no input, the
    row says so (a mismatch: not ok)."""
    from bloonsim.match.actions import CollectAt
    from bloonsim.match.observation import CollectableView as CV

    cal, planner, _obs = _aim_setup()
    a, b, far = CV(11, 60.0, 90.0, 60.0, 12.0), CV(12, 75.0, 100.0, 60.0, 12.0), CV(13, 160.0, 200.0, 60.0, 12.0)

    def est(tick, cols, cash):
        return SimpleNamespace(observation=SimpleNamespace(
            tick=tick, player=0, me=SimpleNamespace(cash=cash),
            my_board=SimpleNamespace(towers=(), map_side="left", collectables=tuple(cols))))

    steps = planner.plan(CollectAt(62.0, 91.0), est(100, (b, far, a), 500.0))
    assert [s.kind for s in steps] == ["move", "wait", "move", "wait", "verify"], steps
    ev = _through_the_ring([s for s in steps if s.kind == "move"], cal)
    assert [e[0] for e in ev] == ["mouseMoved", "mouseMoved"]  # a hover: no mouseDown / mouseUp
    for e, c in zip(ev, (a, b)):  # nearest first
        assert (e[1], e[2]) == pytest.approx(cal.geometry.side_to_frame("left", c.x, c.y), abs=1e-3)
    chk = _check_of(steps)
    assert not chk(est(100, (b, far), 560.0)), "the plan's own frame is not an effect"
    assert not chk(est(101, (a, b, far), 500.0)), "untouched"
    assert not chk(est(102, (a, b), 500.0)), "the far pickup is not hovered"
    assert chk(est(103, (b,), 560.0)) and chk.frame_tick == 103
    assert chk.effect() == {"pickup_id": 11, "x": 60.0, "y": 90.0, "expires_in": 12.0, "cash_before": 500.0,
                            "cash_after": 560.0, "paid": True, "collected": 1, "pickups": 2}
    # [e10_match11] the hovers are counted as they are planned (go time), per pickup id
    assert planner.collect_hovers == {11: 1, 12: 1}
    # an untouched pair never verifies (the actuator's timeout then fails it: no retry)
    chk = _check_of(planner.plan(CollectAt(62.0, 91.0), est(100, (a, b), 500.0)))
    assert not any(chk(est(t, (a, b), 500.0 + t)) for t in range(101, 160))
    # an expiry (last seen 0.1 s left) with an income payout in the same frame is not a collection
    soon = CV(11, 60.0, 90.0, 60.0, 0.1)
    chk = _check_of(planner.plan(CollectAt(60.0, 90.0), est(100, (soon,), 500.0)))
    assert not chk(est(101, (soon,), 500.0)) and not chk(est(102, (), 750.0))
    # a pickup that never expires (Duration -1: expires_in 0 from the start) gone with the cash up is collected
    ever = CV(14, 60.0, 90.0, 60.0, 0.0)
    chk = _check_of(planner.plan(CollectAt(60.0, 90.0), est(100, (ever,), 500.0)))
    assert chk(est(101, (), 560.0)) and chk.effect()["pickup_id"] == 14
    # [e10_match11] gone before expiry with no cash rise in that frame (a detached check: the next order's send
    # spent in the same frame, or the payout landed a frame apart) is still collected: the cash is evidence only
    chk = _check_of(planner.plan(CollectAt(62.0, 91.0), est(100, (a, b), 500.0)))
    assert chk(est(101, (b,), 475.0))
    e = chk.effect()
    assert e["pickup_id"] == 11 and e["paid"] is False and e["cash_before"] == 500.0 and e["cash_after"] == 475.0
    # the payout a frame before the pickup left the list: paid
    chk = _check_of(planner.plan(CollectAt(62.0, 91.0), est(100, (a, b), 500.0)))
    assert not chk(est(101, (a, b), 560.0))
    assert chk(est(102, (b,), 560.0)) and chk.effect()["paid"] is True
    # nothing within 40 at plan time (collected or expired since the decision): no input, not ok
    steps = planner.plan(CollectAt(10.0, 10.0), est(100, (a, far), 500.0))
    assert [s.kind for s in steps] == ["verify"]
    chk = _check_of(steps)
    assert chk(est(100, (a, far), 500.0)) and "nothing to collect" in chk.effect()["mismatch"]


# ------------------------------------------------------------------------------------------------------------------
# [live-collect-caps] CollectAt is a pointer-only hover: not counted towards max_actions / the rate cap, bounded per
# pickup instead (the sim's collect policy re-issues one for an uncollected pickup every 30 ticks)
# ------------------------------------------------------------------------------------------------------------------
def _collect_frame(act, *pickups):
    """The actuator's newest frame lists these own pickups (id, x, y)."""
    from bloonsim.match.observation import CollectableView as CV

    cols = tuple(CV(i, x, y, 20.0, 10.0) for i, x, y in pickups)
    act._last = SimpleNamespace(observation=SimpleNamespace(
        tick=100, player=0, me=SimpleNamespace(cash=500.0),
        my_board=SimpleNamespace(collectables=cols, towers=(), map_side="left")))


def _collect_actuator(world, **kw):
    return ScreenActuator(WorldFeed(world), _executor(_planner(world), FakeBackend(), start=False), dry_run=False,
                          guard=OK_GUARD, clock=time.monotonic, **kw)


def test_collects_do_not_count_towards_the_caps(world):
    from bloonsim.match.actions import CollectAt

    assert not ScreenActuator._counts(CollectAt(1.0, 1.0))
    # 2 actions in all, 1/s over 2 s: twelve collects (fresh pickups) in a burst leave both caps untouched
    act = _collect_actuator(world, max_rate_s=1.0, rate_window_s=2.0, max_actions=2)
    ex = act.executor

    def goes_out(t):  # the worker takes ``t`` and posts its first input (the gate counts it there)
        ex._current = t
        return act.note_order_input()

    for k in range(12):  # 50 apart: no collect covers another (``collect_cover``)
        _collect_frame(act, (k, 100.0 + 50.0 * k, 100.0))
        t = act.submit(CollectAt(100.0 + 50.0 * k, 100.0), decision=k, tick=k, early=False)
        assert t is not None and goes_out(t) is None
    assert act.disarmed is None and act._counted == 0
    for k in range(2):
        t = act.submit(SendBloons("GreenGroup1"), decision=20 + k, tick=20 + k, early=False)
        assert t is not None and goes_out(t) is None and goes_out(t) is None, "one order counts once"
    assert act.disarmed is None, "the two sends are the only counted actions"
    t = act.submit(SendBloons("GreenGroup1"), decision=30, tick=30, early=False)
    assert goes_out(t) is not None
    assert act.disarmed and ("rate cap" in act.disarmed or "action cap" in act.disarmed)
    assert act.summary()["collect_attempts"] == 12
    act.close()


def test_a_fourth_hover_on_the_same_pickup_is_refused_and_a_new_pickup_starts_fresh(world):
    from bloonsim.match.actions import CollectAt

    act = _collect_actuator(world, max_rate_s=None, max_actions=None)
    assert act.planner.collect_hovers is act._hovers, "the planner counts the hovers as they go out"
    _collect_frame(act, (7, 100.0, 100.0))
    for k in range(3):
        t = act.submit(CollectAt(101.0, 100.0), decision=k, tick=k, early=False)
        assert t is not None
        _hover_out(act, t)
        assert act._hovers[7] == k + 1
    assert act.submit(CollectAt(100.0, 101.0), decision=3, tick=3, early=False) is None
    row = act.rows[-1]
    assert row["reason"] == "refused: collect: pickup 7 not taken after 3 hovers", row
    assert act.refused_reasons == {"collect_cap": 1} and act.disarmed is None
    # still listed: still refused; a new pickup next to it starts fresh (its hover is let through)
    assert act.submit(CollectAt(100.0, 100.0), decision=4, tick=4, early=False) is None
    _collect_frame(act, (7, 100.0, 100.0), (8, 110.0, 100.0))
    t = act.submit(CollectAt(105.0, 100.0), decision=5, tick=5, early=False)
    assert t is not None
    _hover_out(act, t)
    # pickup 7 gone from the frame: its hovers are forgotten at the next collect; pickup 8 has one of its three
    _collect_frame(act, (8, 110.0, 100.0))
    for k in range(2):
        t = act.submit(CollectAt(110.0, 100.0), decision=6 + k, tick=6 + k, early=False)
        assert t is not None
        _hover_out(act, t)
    assert 7 not in act._hovers and act._hovers[8] == 3
    assert act.submit(CollectAt(110.0, 100.0), decision=8, tick=8, early=False) is None
    assert act.rows[-1]["reason"].endswith("pickup 8 not taken after 3 hovers")
    s = act.summary()
    assert s["collect_attempts"] == 6 and s["refused_reasons"] == {"collect_cap": 3} and s["refused"] == 3
    act.close()


def _hover_out(act, t):
    """The worker takes collect ``t`` out of the queue and plans its hovers (go time), then it is done."""
    ex = act.executor
    with ex._q.mutex:
        ex._q.queue.remove(t)
        ex._q.unfinished_tasks -= 1
    act.planner.plan(t.action, act._last)
    t.done.set()


def test_collects_queued_for_the_same_pickup_are_not_hovers(world):
    """[e10_match11] t11190-t11286: collects for pickup 355 at decisions 265 / 266 / 267 counted three hovers at
    submit while the first waited in the queue; decision 268 was refused "not taken after 3 hovers" and the spot
    blocked, though 355 was then taken. Now: a re-issued collect while one is queued is a no-op (no row, counted),
    and only planned hovers count towards the cap."""
    from bloonsim.match.actions import CollectAt

    act = _collect_actuator(world, max_rate_s=None, max_actions=None)
    _collect_frame(act, (355, 73.5, 305.8))
    first = act.submit(CollectAt(73.5, 305.8), decision=265, tick=11190, early=False)
    assert first is not None
    n_rows = len(act.rows)
    for k in range(5):
        assert act.submit(CollectAt(73.58, 305.84), decision=266 + k, tick=11217 + k, early=False) is None
    assert act.collect_deduped == 5 and len(act.rows) == n_rows, "no-ops: no rows, no refusal"
    assert act.refused == 0 and act._hovers.get(355, 0) == 0
    queued = [o for o in list(act.executor._q.queue) if o is not None]
    assert queued == [first]
    # a pickup far from the queued collect is its own order
    _collect_frame(act, (355, 73.5, 305.8), (356, 160.0, 200.0))
    assert act.submit(CollectAt(160.0, 200.0), decision=271, tick=11300, early=False) is not None
    # the first goes out (one hover); a later collect for 355 is a real second attempt
    _hover_out(act, first)
    assert act._hovers[355] == 1
    assert act.submit(CollectAt(73.5, 305.8), decision=272, tick=11320, early=False) is not None
    assert act.summary()["collect_deduped"] == 5
    act.close()
