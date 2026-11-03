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
    # the rate cap: more than 2 actions in 2 s
    backend = FakeBackend()
    act = ScreenActuator(WorldFeed(world), _executor(pl, backend, start=False), dry_run=False, guard=OK_GUARD,
                         clock=time.monotonic, max_rate_s=1.0, rate_window_s=2.0, max_actions=100)
    for k in range(3):
        act.submit(SendBloons("GreenGroup1"), decision=k, tick=k, early=False)
    assert act.disarmed and "rate cap" in act.disarmed
    act.close()
    # the action cap
    act = ScreenActuator(WorldFeed(world), _executor(pl, FakeBackend(), start=False), dry_run=False, guard=OK_GUARD,
                         clock=time.monotonic, max_rate_s=None, max_actions=2)
    for k in range(3):
        act.submit(SendBloons("GreenGroup1"), decision=k, tick=k, early=False)
    assert act.disarmed and "action cap" in act.disarmed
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
    assert submitted and len(rows) == len(submitted) == summary["actions"]
    assert act.summary()["plan_error_total"] == 0, act.summary()["plan_error_reasons"]
    for r in rows:
        assert set(ACTUATION_FIELDS) <= set(r), set(ACTUATION_FIELDS) - set(r)
        assert r["ok"] and r["dry_run"] and r["t_first_input"] is not None and r["t_verified"] is None
    lat = {r["seq"]: r for r in map(json.loads, (tmp_path / "lat.jsonl").read_text().splitlines())}
    assert all(r["decision"] in lat and lat[r["decision"]]["decision_id"] == r["decision_id"] for r in rows)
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


def test_guard_allow_online_refuses_spectating_and_changes_nothing_offline(tmp_path):
    from bloonsim.live.actuate import DEFAULT_MODE_FILE, ONLINE_CONFIRM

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
    # this checkout's dylib is the default build (mode file absent or 'default'): --online refuses every online match
    from bloonsim.live.actuate import read_mode_file
    assert read_mode_file(DEFAULT_MODE_FILE) != "matchmaking"
    r = OfflineGuard.check(_hdr(live_online=True), _setups("Arena"), match=_rec(online_flag=1),
                           allow_online=True, online_line=ONLINE_CONFIRM)
    assert not r.ok and "mode file" in r.reason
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


def test_collect_is_a_hover_verified_by_the_pickup_gone_and_the_cash_up():
    """[live-collect] CollectAt: the pointer rests on each own pickup within 40 of the point (nearest first, at its
    plan-time position, the window point of ``field_pt``), no click; the check passes once a hovered pickup left the
    Observation before its expiry in a frame whose cash rose, and not on the plan's own frame, an untouched pickup, an
    expiry, a pickup gone with no cash rise, or a pickup that is not hovered. No pickup near: no input, the row says
    so (a mismatch: not ok)."""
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
                            "cash_after": 560.0, "collected": 1, "pickups": 2}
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
    # gone with no cash rise: not this pickup's collection; the next one gone with the cash up is
    chk = _check_of(planner.plan(CollectAt(62.0, 91.0), est(100, (a, b), 500.0)))
    assert not chk(est(101, (b,), 500.0))
    assert chk(est(102, (), 560.0)) and chk.effect()["pickup_id"] == 12
    # nothing within 40 at plan time (collected or expired since the decision): no input, not ok
    steps = planner.plan(CollectAt(10.0, 10.0), est(100, (a, far), 500.0))
    assert [s.kind for s in steps] == ["verify"]
    chk = _check_of(steps)
    assert chk(est(100, (a, far), 500.0)) and "nothing to collect" in chk.effect()["mismatch"]
