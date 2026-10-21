"""[spectator] Mirror inputs derived from a spectating trace and the spectator-only rules they rely on:

* [spec-waves] sent waves are told apart by wave id (the game reuses a wave's memory);
* [spec-cash] ``SetCash`` from the recorded cash, and purchases are never cash-gated on a mirror;
* sends skip the sender-side queue check on a mirror;
* [spec-heli] the cursor that makes a FollowPlayer aircraft reach its next recorded position;
* [spec-collect] / [spec-empty] / [spec-power] mirror collections, empty-region removals, late Track powers;
* ``trace.diff`` ``--ignore-label`` / ``--scan``.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame


def _names(tower: str = "?", classes: dict | None = None):
    return lambda: SimpleNamespace(tower=lambda flag: tower, power=lambda key: "?", classes=classes)


def _wave(wid: int, ptr: int) -> dict:
    return {"queue": 0, "id": wid, "ptr": ptr, "bloon_type": 1, "count": 6, "raw_interval": 0.5, "camo": 0, "regen": 0}


# ---- [spec-waves] -------------------------------------------------------------------------------------------------
def test_sent_waves_are_keyed_by_id_not_by_reused_pointer():
    """Trace 163720 tick 3021: wave 109 sits at wave 103's address; keyed by pointer it was dropped."""
    frames = [Frame(slot=0, tick=10, frame={}, waves=[_wave(103, 0xAAA)]),
              Frame(slot=0, tick=11, frame={}, waves=[_wave(103, 0xAAA)]),
              Frame(slot=0, tick=12, frame={}, waves=[]),
              Frame(slot=0, tick=20, frame={}, waves=[_wave(109, 0xAAA)])]
    acts, _ = I.derive_actions(frames, _names(), None)
    sends = [(a.tick, a.player) for a in acts if isinstance(a.action, A.SendBloons)]
    assert sends == [(9, 1), (19, 1)]


def test_sent_waves_without_id_fall_back_to_the_pointer():
    frames = [Frame(slot=1, tick=5, frame={}, waves=[_wave(0, 1)]), Frame(slot=1, tick=6, frame={}, waves=[_wave(0, 1)]),
              Frame(slot=1, tick=7, frame={}, waves=[_wave(0, 1), _wave(0, 2)])]
    acts, _ = I.derive_actions(frames, _names(), None)
    assert [(a.tick, a.player) for a in acts if isinstance(a.action, A.SendBloons)] == [(4, 0), (6, 0)]


# ---- [spec-cash] ----------------------------------------------------------------------------------------------------
def test_cash_changes_become_set_cash_one_tick_later():
    def fr(t, cash, income=250.0):
        return Frame(slot=0, tick=t, frame={}, player={"cash": cash, "income": income, "lives": 150})

    frames = [fr(1, 650.0), fr(2, 650.0), fr(3, 400.0), fr(4, 400.0), fr(5, 400.0, 255.0)]
    acts, _ = I.derive_actions(frames, _names(), None, spectator=True)
    assert [(a.tick, a.action) for a in acts] == [(2, A.SetCash(650.0, 250.0)), (4, A.SetCash(400.0, 250.0)),
                                                 (6, A.SetCash(400.0, 255.0))]
    assert not I.derive_actions(frames, _names(), None)[0]


def _config(spectator: bool, towers=("DartMonkey", "TackTower")):
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(tuple(towers))
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=3, spectator=spectator)


def _spot(gd, side, tower: str) -> tuple[float, float]:
    from bloonsim.engine import placement

    for y in range(40, 300, 20):
        for x in range(20, 230, 20):
            if placement.can_place(side, gd, "park", tower, float(x), float(y)).ok:
                return float(x), float(y)
    raise AssertionError("no placement spot on park")


@pytest.mark.parametrize("spectator", [False, True])
def test_purchases_are_not_cash_gated_on_a_mirror(gd, spectator):
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.match import Match

    m = Match.new(_config(spectator), gd)
    x, y = _spot(gd, m.state.sides[0], "DartMonkey")
    m.state.players[0].cash = 10.0
    m.submit(0, [A.PlaceTower("DartMonkey", x, y)])
    m.step()
    res = m.state.action_results[-1]
    if spectator:
        assert res.accepted and m.state.players[0].cash < 10.0  # debited all the same (SetCash resyncs it)
    else:
        assert res.reason is RejectReason.INSUFFICIENT_CASH


def test_set_cash_and_remove_bloon_need_spectator_mode(gd):
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.match import Match

    m = Match.new(_config(False), gd)
    m.submit(0, [A.SetCash(5.0, 1.0), A.RemoveBloon("Red", 0.0)])
    m.step()
    assert [r.reason for r in m.state.action_results] == [RejectReason.UNSUPPORTED] * 2
    s = Match.new(_config(True), gd)
    s.submit(1, [A.SetCash(1234.5, 321.0)])
    s.step()
    p = s.state.players[1]
    assert s.state.action_results[-1].accepted and p.income == 321.0 and abs(p.cash - 1234.5) < 1e-9


# ---- sends -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("spectator", [False, True])
def test_mirror_sends_skip_the_sender_side_queue_check(gd, spectator):
    from bloonsim.match import sends
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.match import Match

    m = Match.new(_config(spectator), gd)
    m.state.sides[0].round.round = 30  # the sender's round counter: sends unlocked
    name = next((d.name for d in gd.sends if sends.quote(m.state, gd, 0, d.name, False, False).unlocked), None)
    assert name is not None
    m.state.players[0].cash = 1e9
    m.submit(0, [A.SendBloons(name)] * 6)
    m.step()
    reasons = [r.reason for r in m.state.action_results]
    assert reasons == [None] * 6 if spectator else reasons == [None] * 5 + [RejectReason.QUEUE_FULL]


# ---- [spec-heli] ------------------------------------------------------------------------------------------------------
def test_cursor_solver_reproduces_a_follow_player_flight():
    """Fly the offline model with a known cursor, then solve the cursor back from the two end points."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    origin = (16.0, 0.0)
    rect = (16.0, 256.0, 0.0, 320.0)
    for start, cursor, n in [((120.0, 200.0), (125.0, 210.0), 30), ((60.0, 100.0), (200.0, 40.0), 20),
                             ((100.0, 100.0), (100.2, 99.9), 400)]:
        px, py = start
        for _ in range(n):
            px, py = I._follow_step(px, py, cursor[0], cursor[1], f32(85.0), f32(DT), rect)
        cx, cy, reached, err = I.follow_player_cursor(start, (px, py), n, 85.0, origin)
        assert err < 1e-3, (start, cursor, n, err)
        assert abs(reached[0] - px) < 1e-3 and abs(reached[1] - py) < 1e-3


def test_solved_cursor_drives_the_engine_aircraft_to_the_sample(gd):
    """The offline step is the engine's FollowPlayer move: a cursor solved from two positions of a real engine flight
    (HeliPilot aircraft, flown with SetCursor) takes a fresh copy of the match to the same end point."""
    from bloonsim.engine import aircraft as air
    from bloonsim.match.match import Match

    cfg = _config(True, ("DartMonkey", "HeliPilot"))

    def new():
        m = Match.new(cfg, gd)
        x, y = _spot(gd, m.state.sides[0], "HeliPilot")
        m.submit(0, [A.PlaceTower("HeliPilot", x, y)], at_tick=0)
        m.step(5)
        return m

    def heli(m):
        side = m.state.sides[0]
        a = next(t for t in side.towers.values() if t.kind == "aircraft")
        o = air._origin(side)
        return a.x + o[0], a.y + o[1]

    ref = new()
    ref.submit(0, [A.SetCursor(30.0, 250.0)])
    start = heli(ref)
    ref.step(12)
    end = heli(ref)
    assert end != start
    cx, cy, _reached, err = I.follow_player_cursor(start, end, 12, 85.0, air._origin(ref.state.sides[0]))
    assert err < 1e-3
    m = new()
    o = air._origin(m.state.sides[0])
    m.submit(0, [A.SetCursor(cx - o[0], cy - o[1])])
    m.step(12)
    got = heli(m)
    assert abs(got[0] - end[0]) < 1e-3 and abs(got[1] - end[1]) < 1e-3


def test_heli_gap_plan_backdates_the_cursor_from_the_approach_law():
    """[spec-heli] Mine 11000-11363: after a long fire gap the samples creep toward a fixed cursor (slow approach) from a
    direction that does not point back to the gap's first sample. The plan holds a cursor on the arrival ray, then
    sets the fitted cursor at a back-dated tick, reaches the next sample exactly, and (a) avoids bloons in range while
    the weapon is ready."""
    import math

    import numpy as np

    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    origin, rect = (16.0, 0.0), (16.0, 256.0, 0.0, 320.0)
    pos0, park, target = (150.0, 250.0), (40.0, 150.0), (130.0, 120.0)

    def fly(p, cursors, t_from, t_to):
        out = {}
        px, py = p
        for t in range(t_from, t_to):
            cur = [c for c in cursors if c[0] <= t][-1]
            px, py = I._follow_step(px, py, cur[1], cur[2], f32(85.0), f32(DT), rect)
            out[t + 1] = (px, py)
        return out

    truth = fly(pos0, [(0, *park), (120, *target)], 0, 340)
    after = [(t, *truth[t]) for t in (300, 320, 333)]
    assert math.hypot(after[0][1] - target[0], after[0][2] - target[1]) < 1.0  # slow approach at the samples
    plan = I.heli_gap_plan(pos0, 0, after, 85.0, origin)
    assert plan is not None
    cursors, reached, err = plan
    assert len(cursors) == 2 and cursors[0][0] == 0 and 0 < cursors[1][0] < 300 and err < 1e-3
    replay = fly(pos0, cursors, 0, 300)
    assert math.hypot(replay[300][0] - after[0][1], replay[300][1] - after[0][2]) < 1e-3
    assert math.hypot(cursors[1][1] - target[0], cursors[1][2] - target[1]) < 0.2  # ~ the true cursor
    # the hold point is on the arrival ray (target -> park direction)
    hx, hy = cursors[0][1] - target[0], cursors[0][2] - target[1]
    px, py = park[0] - target[0], park[1] - target[1]
    assert (hx * px + hy * py) / (math.hypot(hx, hy) * math.hypot(px, py)) > 0.999
    # (a) a bloon sitting at the far end of the ray (the field edge) keeps the hold point away from it
    far = (cursors[0][1], cursors[0][2])
    blo = np.array([far], dtype=np.float32)
    plan2 = I.heli_gap_plan(pos0, 0, after, 85.0, origin, lambda t: blo, 78.125, 13)
    hold2 = plan2[0][0]
    assert math.hypot(hold2[1] - far[0], hold2[2] - far[1]) > 50.0
    # an arrival straight from the gap's first sample needs no plan (the plain constant cursor is right)
    straight = fly(pos0, [(0, *target)], 0, 340)
    assert I.heli_gap_plan(pos0, 0, [(t, *straight[t]) for t in (300, 320, 333)], 85.0, origin) is None
    # mine 12012-12638: samples after the gap at full speed -> the arrival direction is that of after[0] -> after[1]
    fast = fly(pos0, [(0, 40.0, 300.0), (200, 230.0, 60.0)], 0, 310)
    after = [(t, *fast[t]) for t in (260, 282, 304)]
    cursors, reached, err = I.heli_gap_plan(pos0, 0, after, 85.0, origin)
    assert len(cursors) == 2 and err < 1e-3
    replay = fly(pos0, cursors, 0, 260)
    assert math.hypot(replay[260][0] - after[0][1], replay[260][1] - after[0][2]) < 1e-3
    ux, uy = after[1][1] - after[0][1], after[1][2] - after[0][2]
    hx, hy = cursors[0][1] - after[0][1], cursors[0][2] - after[0][2]
    assert (hx * ux + hy * uy) / (math.hypot(hx, hy) * math.hypot(ux, uy)) < -0.999  # behind after[0] on the ray


# ---- [spec-collect] / [spec-empty] / [spec-power] ---------------------------------------------------------------------
CLASSES = {1: "16CCollectableTask", 2: "15CTextEffectTask", 3: "23CCollectCollectableTask", 4: "11CProjectile"}


def _task(ptr, vt, x, y, dead=0, proj=0, owner=0, hits=0, pierce=0):
    return {"ptr": ptr, "vtable": vt, "x": x, "y": y, "px": x, "py": y, "dead": dead, "is_projectile": proj,
            "owner_tower_id": owner, "hits": hits, "pierce": pierce}


def test_mirror_collection_from_pickup_turning_into_text_effect():
    f1 = Frame(slot=1, tick=40, frame={}, tasks=[_task(10, 1, 300.0, 100.0)])
    f2 = Frame(slot=1, tick=41, frame={}, tasks=[_task(11, 2, 300.5, 100.25)])
    acts, notes = I.derive_actions([f1, f2], _names(classes=CLASSES), None, spectator=True,
                                   xform=lambda s, x, y: (x - 256.0, y))
    assert [(a.tick, a.player, a.action) for a in acts] == [(41, 1, A.CollectAt(44.0, 100.0))]
    assert any("1 mirror collections" in n for n in notes)
    # an owner-side hover pull (CCollectCollectableTask) is not a mirror collection
    f2b = Frame(slot=1, tick=41, frame={}, tasks=[_task(11, 2, 300.5, 100.25), _task(12, 3, 300.0, 100.0)])
    acts, _ = I.derive_actions([f1, f2b], _names(classes=CLASSES), None, spectator=True)
    assert not [a for a in acts if isinstance(a.action, A.CollectAt)]


def _flags():
    from bloonsim.constants import BLOON_TYPE_FLAGS, STATUS_FLAGS

    return BLOON_TYPE_FLAGS, STATUS_FLAGS


RED = _flags()[0]["Red"]
BLUE = _flags()[0]["Blue"]
GLUE = _flags()[1]["Glue"]
REGEN = _flags()[1]["Regen"]


def _bloon(bid, d, status=0, health=1.0, x=0.0, y=0.0, btype=None, popped=False):
    flags = bytearray(8)
    flags[4] = int(popped)
    return {"id": bid, "type": RED if btype is None else btype, "distance": d, "health": health, "removed": 0,
            "flags": bytes(flags), "status_mask": status, "x": x, "y": y}


def _removals(frames, classes=None):
    acts, _ = I.derive_actions(frames, _names(classes=classes), None, spectator=True)
    return [(a.tick, a.action.bloon, a.action.distance) for a in acts if isinstance(a.action, A.RemoveBloon)]


def test_empty_region_removal_of_a_bloon_that_vanished_without_pop_child_or_leak():
    far = _bloon(9, 500.0, x=200.0, y=200.0)
    frames = [Frame(slot=0, tick=1, frame={}, bloons=[_bloon(1, 100.0), _bloon(2, 200.0, status=GLUE), far]),
              Frame(slot=0, tick=2, frame={}, bloons=[far]),  # 1 (no status) and 2 (glued) vanish together
              Frame(slot=0, tick=3, frame={}, bloons=[_bloon(3, 300.0), far]),
              Frame(slot=0, tick=4, frame={}, bloons=[_bloon(4, 300.0), far]),  # 3 -> child 4: a pop
              Frame(slot=0, tick=5, frame={}, bloons=[_bloon(5, 50.0, status=GLUE), _bloon(4, 300.0), far]),
              Frame(slot=0, tick=6, frame={}, bloons=[_bloon(4, 300.0), far])]  # glued 5 alone: damage over time
    assert _removals(frames) == [(2, "Red", 100.0), (2, "Red", 200.0)]
    # a hit nearby (a new projectile that hit something) explains the vanishing of a Red
    hit = Frame(slot=0, tick=2, frame={}, bloons=[far], tasks=[_task(7, 4, 0.0, 0.0, proj=1, hits=1)])
    assert _removals([frames[0], hit]) == []


def test_empty_region_hitter_veto_needs_an_unexplained_hit():
    """[park] 7990: a task within 60 px vetoes only when it hit something that is not a bloon seen newly popped near it;
    pickups / text effects never hit."""
    far = _bloon(9, 500.0, x=200.0, y=200.0)
    f1 = Frame(slot=0, tick=1, frame={}, bloons=[_bloon(1, 100.0), far, _bloon(3, 400.0, x=10.0)],
               tasks=[_task(7, 4, 0.0, 0.0, proj=1, pierce=5)])
    pickup = Frame(slot=0, tick=2, frame={}, bloons=[far, _bloon(3, 400.0, x=10.0)],
                   tasks=[_task(7, 4, 0.0, 0.0, proj=1, pierce=5), _task(8, 1, 1.0, 1.0, hits=3)])
    assert _removals([f1, pickup], CLASSES) == [(2, "Red", 100.0)]
    # the projectile lost one pierce on bloon 3, which shows popped next to it: explained, no veto
    popped3 = Frame(slot=0, tick=2, frame={}, bloons=[far, _bloon(3, 400.0, x=10.0, popped=True)],
                    tasks=[_task(7, 4, 0.0, 0.0, proj=1, pierce=4)])
    assert _removals([f1, popped3], CLASSES) == [(2, "Red", 100.0)]
    # two pierce lost, one popped bloon: one hit unexplained -> veto
    two = Frame(slot=0, tick=2, frame={}, bloons=[far, _bloon(3, 400.0, x=10.0, popped=True)],
                tasks=[_task(7, 4, 0.0, 0.0, proj=1, pierce=3)])
    assert _removals([f1, two], CLASSES) == []


def test_empty_region_dot_guard_only_for_childless_reds_and_benign_statuses():
    """[park] 11015: Regen / Camo cannot kill; 12830 / 15370: a DoT death of a bloon with children leaves children."""
    far = _bloon(9, 500.0, x=200.0, y=200.0)
    for b, want in ((_bloon(1, 100.0, status=REGEN), True), (_bloon(1, 100.0, status=GLUE), False),
                    (_bloon(1, 100.0, status=GLUE, btype=BLUE), True)):
        frames = [Frame(slot=0, tick=1, frame={}, bloons=[b, far]), Frame(slot=0, tick=2, frame={}, bloons=[far])]
        assert bool(_removals(frames)) is want, b


def test_empty_region_removes_a_popped_parent_before_its_children():
    """[park] 12106 / 23116: at a sync tick a popped non-Red bloon that vanished with no new bloon nearby is removed;
    the sim's RemoveBloon then accepts a popped row."""
    far = _bloon(9, 500.0, x=200.0, y=200.0)
    frames = [Frame(slot=0, tick=1, frame={}, bloons=[_bloon(1, 100.0), _bloon(2, 250.0, btype=BLUE, popped=True),
                                                      _bloon(3, 300.0, popped=True), far]),
              Frame(slot=0, tick=2, frame={}, bloons=[far])]
    assert _removals(frames) == [(2, "Red", 100.0), (2, "Blue", 250.0)]


def test_remove_bloon_falls_back_to_a_popped_row(gd):
    from bloonsim.match.match import Match

    m = Match.new(_config(True), gd)
    m.submit(0, [A.HostStartRound(1)], at_tick=0)
    side = m.state.sides[1]
    for _ in range(600):
        m.step()
        if side.bloons.n:
            break
    from bloonsim.engine.bloons import tables

    b = side.bloons
    b.popped[0] = True
    name, d, bid = tables(gd).order[int(b.type_idx[0])], float(b.distance[0]), int(b.id[0])
    m.submit(1, [A.RemoveBloon(name, d)])
    m.step()
    res = m.state.action_results[-1]
    assert res.accepted and res.info["bloon_id"] == bid and res.info.get("popped")


def test_empty_region_cadence_and_child_matching():
    """[park] 14523: a frame with only glued Reds vanishing, 121 ticks after a sync frame, is a sync frame too; 15856:
    a new bloon is the child of the vanished bloon whose predicted distance (+ last step) is nearest."""
    far = _bloon(9, 900.0, x=200.0, y=200.0)

    def fr(t, bloons):
        return Frame(slot=0, tick=t, frame={}, bloons=bloons + [far])

    frames = [fr(9, [_bloon(1, 100.0)]), fr(10, []),  # sync frame at 10
              fr(130, [_bloon(2, 200.0, status=GLUE)]), fr(131, []),  # 121 ticks later: cadence
              fr(200, [_bloon(3, 300.0, status=GLUE)]), fr(201, [])]  # off cadence: a DoT death
    assert _removals(frames) == [(10, "Red", 100.0), (131, "Red", 200.0)]
    # parent 4 moved 5 per tick (predicted 310), parent 5 stood still at 304: the child at 309.5 belongs to 4, so 5
    # (a Blue: no DoT guard) vanished without a child
    kids = [fr(1, [_bloon(4, 300.0, btype=BLUE), _bloon(5, 304.0, btype=BLUE)]),
            fr(2, [_bloon(4, 305.0, btype=BLUE), _bloon(5, 304.0, btype=BLUE)]),
            fr(3, [_bloon(6, 309.5)])]
    assert _removals(kids) == [(3, "Blue", 304.0)]


def test_empty_region_leak_margin_uses_the_bloons_own_route():
    """[fix-tool2] Mine field 1: route 1 ends at 1497.82, route 0 at 1581.45; a route-1 leak is not a removal although
    route 0 holds larger distances."""
    def on(route, b):
        return dict(b, path_index=route)

    far = on(0, _bloon(9, 500.0, x=200.0, y=200.0))
    frames = [Frame(slot=1, tick=1, frame={}, bloons=[far, on(1, _bloon(1, 300.0)), on(1, _bloon(2, 200.0))]),
              Frame(slot=1, tick=2, frame={}, bloons=[far])]
    assert _removals(frames) == [(2, "Red", 200.0)]
    # a leak never makes a sync frame: a leaking Blue next to a glued Red that died of DoT (mine 12222)
    frames = [Frame(slot=1, tick=1, frame={}, bloons=[far, on(1, _bloon(1, 300.0, btype=BLUE)),
                                                     on(1, _bloon(2, 200.0, status=GLUE))]),
              Frame(slot=1, tick=2, frame={}, bloons=[far])]
    assert _removals(frames) == []


def test_remove_bloon_deletes_the_matching_sim_bloon(gd):
    from bloonsim.engine.bloons import tables
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.match import Match

    m = Match.new(_config(True), gd)
    m.submit(0, [A.HostStartRound(1)], at_tick=0)
    side = m.state.sides[1]
    for _ in range(600):
        m.step()
        if side.bloons.n:
            break
    b = side.bloons
    assert b.n == 1
    name = tables(gd).order[int(b.type_idx[0])]
    d = float(b.distance[0])
    bid = int(b.id[0])
    m.submit(1, [A.RemoveBloon(name, d + 0.25), A.RemoveBloon(name, d)])
    m.step()
    res = m.state.action_results[-2:]
    assert res[0].accepted and res[0].info["bloon_id"] == bid
    assert res[1].reason is RejectReason.INVALID_ARGUMENT  # gone after the first
    assert bid not in side.bloons.id[: side.bloons.n].tolist()


def test_track_power_uses_are_late_on_a_mirror(gd):
    """[s-late] A Track power's use is late on a mirror (the network event after CGame::Process) and on the local
    field too (session S Sandbox trace: Lightning Bolts' timer and Juggerlanche's first juggernaut one frame after
    the use); a Tower power's use is not."""
    track = next(n for n, p in gd.powers.items() if p.category == "Track" and p.placement_mode == "Tower")
    tw = {"id": 50, "type": 1, "removed": 0, "x": 100.0, "y": 100.0, "target_mode": 1, "ul0": 0, "ul1": 0,
          "rng": 1, "weapons": []}
    frames = [Frame(slot=0, tick=1, frame={}), Frame(slot=0, tick=2, frame={}, towers=[tw])]
    acts, _ = I.derive_actions(frames, _names(track), gd, spectator=True)
    assert [(a.tick, a.late) for a in acts if isinstance(a.action, A.ActivatePower)] == [(2, True)]
    acts, _ = I.derive_actions(frames, _names(track), gd)
    assert [(a.tick, a.late) for a in acts if isinstance(a.action, A.ActivatePower)] == [(2, True)]
    boost = "TowerPower_Boost"
    frames = [Frame(slot=0, tick=1, frame={}, powers=[{"key": 1, "uses": 0, "elapsed": 30.0}]),
              Frame(slot=0, tick=2, frame={}, powers=[{"key": 1, "uses": 1, "elapsed": 0.0}])]
    names = lambda: SimpleNamespace(tower=lambda flag: "?", power=lambda key: boost, classes=None)  # noqa: E731
    acts, _ = I.derive_actions(frames, names, gd)
    assert [(a.tick, a.late) for a in acts if isinstance(a.action, A.ActivatePower)] == [(2, False)]
    js = I.to_json([I.TimedAction(2, 0, A.ActivatePower(track, 1.0, 2.0), late=True)])
    assert js["actions"][0]["late"] is True and I.from_json(js)[0][0].late


def test_tower_power_missing_from_player_0s_loadout_only_counts_on_the_mirror(gd, tmp_path):
    """[spec-check] Mine trace: player 0's Tower Boost fires on the mirror, player 1's Range Boost (21218, not in player
    0's loadout) changes only its tracker: the spectator's CheckPlayerHasPower reads player 0's power list."""
    from bloonsim.match.match import Match
    from bloonsim.trace.diff import run_diff, use_power_tracker
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.sim_export import export_match
    from bloonsim.trace.view import Names

    keys = {1: "TowerPower_Boost", 2: "TowerPower_RangeBoost"}
    names = lambda: SimpleNamespace(tower=lambda f: "?", power=lambda k: keys[k], classes=None)  # noqa: E731

    def fr(slot, t, key, n):
        return Frame(slot=slot, tick=t, frame={}, powers=[{"key": key, "elapsed": 1.0, "uses": n}])

    frames = [fr(0, 1, 1, 0), fr(1, 1, 2, 0), fr(0, 2, 1, 1), fr(1, 2, 2, 1)]
    acts, notes = I.derive_actions(frames, names, gd, spectator=True)
    got = [(a.tick, a.player, a.action.power, a.tracker_only) for a in acts if isinstance(a.action, A.ActivatePower)]
    assert got == [(2, 0, "TowerPower_Boost", False), (2, 1, "TowerPower_RangeBoost", True)]
    assert any("tracker only" in n for n in notes)
    acts, _ = I.derive_actions(frames, names, gd)  # an authoritative trace: no such gate
    assert not any(a.tracker_only for a in acts)
    js = I.to_json([I.TimedAction(2, 1, A.ActivatePower("TowerPower_RangeBoost"), tracker_only=True)])
    assert js["actions"][0]["tracker_only"] is True and I.from_json(js)[0][0].tracker_only

    # trace.diff: the use counts on the tracker (the step's update adds dt) and fires nothing (the fixture's rules force
    # the Boosts Only powers: player 1's Tower Boost stands in for the refused power)
    cfg = _config(True)
    ta = I.TimedAction(5, 1, A.ActivatePower("TowerPower_Boost"), tracker_only=True)

    def before(match):
        if match.tick == 5:
            use_power_tracker(match.state, ta)

    m = Match.new(cfg, gd)
    export_match(m, tmp_path / "p.btrace", 12, before_step=before)
    t1 = next(p for p in m.state.players[1].powers if p.power == "TowerPower_Boost")
    assert t1.uses == 1 and 0.0 < t1.elapsed < 0.2
    assert not [k for k in m.state.sides[1].tasks.values() if getattr(k, "kind", "") == "tower_modifier"]
    tr = Trace.open(tmp_path / "p.btrace")
    assert not run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, cfg, [ta], tol=0.0).diverged
    fired = dataclasses.replace(ta, tracker_only=False)  # a normal use: refused here (not charged), tracker unchanged
    assert run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, cfg, [fired], tol=0.0).diverged


def test_upgrade_rng_of_a_tower_that_fired_is_set_again_after_the_tick(gd):
    """[park] 18777-19601: farm 731 fired after its upgrade in the same tick; the frame RNG (the upgrade's rng_state) is
    past those draws, so trace.diff sets it again after the tick's phases (the upgrade itself stays at tick start)."""
    from bloonsim.engine.phases import Phase
    from bloonsim.match.match import Match
    from bloonsim.trace.diff import _LateActions, _new_match

    def tw(ul0, shots, rng):
        return {"id": 50, "type": 1, "removed": 0, "x": 100.0, "y": 100.0, "target_mode": 1, "ul0": ul0, "ul1": 0,
                "rng": rng, "weapons": [{"slot": 0, "manual": 0, "shots": shots, "state": 1, "timer": 0.0}]}

    for shots, want in ((3, True), (2, False)):
        frames = [Frame(slot=0, tick=1, frame={}, towers=[tw(0, 2, 11)]),
                  Frame(slot=0, tick=2, frame={}, towers=[tw(1, shots, 22)])]
        acts, _ = I.derive_actions(frames, _names("DartMonkey"), None, spectator=True)
        up = [a for a in acts if isinstance(a.action, A.UpgradeTower)]
        assert [(a.action.rng_state, a.rng_after) for a in up] == [(22, want)]
    js = I.to_json([dataclasses.replace(up[0], rng_after=True)])
    assert js["actions"][0]["rng_after"] is True and I.from_json(js)[0][0].rng_after

    probe = Match.new(_config(True), gd)
    spot = _spot(gd, probe.state.sides[0], "DartMonkey")
    ta = I.TimedAction(3, 0, A.UpgradeTower(I.ordinal_ref(0), 0, rng_state=12345), rng_after=True)
    m, _rr = _new_match(_config(True), gd, I.REF_ORDINAL, (), [ta])
    late = m.phase_overrides[Phase.END_CHECK]
    assert isinstance(late, _LateActions)
    m.submit(0, [A.PlaceTower("DartMonkey", *spot)], at_tick=0)
    m.step(3)
    tower = next(t for t in m.state.sides[0].towers.values())
    tower.rng_state = 777  # as if the tower drew during tick 3 after its upgrade
    late._late_rng(m.state, 3)
    assert tower.rng_state == 12345


def test_late_actions_apply_after_the_tick(gd):
    """``trace.diff`` runs late actions in END_CHECK: the cash set there is not touched by the tick's INCOME phase."""
    from bloonsim.match.match import Match
    from bloonsim.trace.diff import _new_match

    probe = Match.new(_config(True), gd)
    while True:  # the first income payout: the step that starts at state.tick k
        k, before = probe.state.tick, probe.state.players[0].cash
        probe.step()
        if probe.state.players[0].cash > before:
            break
    m, _ = _new_match(_config(True), gd, I.REF_ORDINAL, [I.TimedAction(k, 0, A.SetCash(7.0), late=True)])
    m.step(k + 1)
    early, _ = _new_match(_config(True), gd, I.REF_ORDINAL)
    early.submit(0, [A.SetCash(7.0)], at_tick=k)
    early.step(k + 1)
    assert m.state.players[0].cash == 7.0  # set after the tick's income payout
    assert early.state.players[0].cash > 7.0  # set before it: the payout adds to it
    assert [r.accepted for r in m.state.action_results] == [True]


# ---- --ignore-label / --scan ------------------------------------------------------------------------------------------
def test_scan_and_label_ignore(gd, tmp_path):
    from bloonsim.match.match import Match
    from bloonsim.trace.diff import run_diff
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.sim_export import export_match
    from bloonsim.trace.view import Names

    path = tmp_path / "t.btrace"
    m = Match.new(_config(False), gd)
    spot = _spot(gd, m.state.sides[0], "DartMonkey")

    def before(match):
        if match.tick == 3:
            match.submit(0, [A.PlaceTower("DartMonkey", *spot)])

    export_match(m, path, 40, before_step=before)
    tr = Trace.open(path)
    names = lambda: Names.of_trace(tr)  # noqa: E731
    rep = run_diff(tr.frames(), names, gd, _config(False), [], tol=0.0)  # no inputs: the tower is missing
    assert rep.diverged and rep.tick == 3 and not rep.scan
    rep = run_diff(tr.frames(), names, gd, _config(False), [], tol=0.0, scan=True)
    assert rep.diverged and rep.tick == 3 and rep.frames_compared == 80 and rep.scan
    assert all(e.tick >= 3 for e in rep.scan.values()) and "scan:" in rep.format()
    rep = run_diff(tr.frames(), names, gd, _config(False), [], tol=0.0, label_ignore=[("*", "*")])
    assert not rep.diverged


def test_rng_sync_skips_aircraft(gd, tmp_path):
    """[fix-tool2] The RNG sync matches the frame's towers with the sim's listed towers (no aircraft): a tower placed
    after a Heli (whose aircraft sits in ``side.towers``) gets the recorded RNG (mine trace 13411, BananaFarm 950)."""
    from bloonsim.match.match import Match
    from bloonsim.trace.diff import listed_sim_towers, run_diff
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.sim_export import export_match
    from bloonsim.trace.view import Names

    cfg = _config(True, ("DartMonkey", "HeliPilot"))  # (spectator: purchases are not cash-gated)
    path = tmp_path / "heli.btrace"
    m = Match.new(cfg, gd)
    side = m.state.sides[0]
    heli = _spot(gd, side, "HeliPilot")
    acts = [I.TimedAction(2, 0, A.PlaceTower("HeliPilot", *heli))]

    def before(match):
        if match.tick == 2:
            match.submit(0, [A.PlaceTower("HeliPilot", *heli)])
        if match.tick == 4:
            x, y = _spot(gd, match.state.sides[0], "DartMonkey")
            acts.append(I.TimedAction(4, 0, A.PlaceTower("DartMonkey", x, y)))
            match.submit(0, [A.PlaceTower("DartMonkey", x, y)])

    export_match(m, path, 30, before_step=before)
    kinds = [t.kind for t in side.towers.values()]
    assert kinds[:3] == ["tower", "aircraft", "tower"] and len(listed_sim_towers(side)) == 2
    tr = Trace.open(path)

    def reseeded():  # the game's initial seed of the Dart (not modelled): another value in every frame
        for fr in tr.frames():
            for tw in fr.towers:
                if Names.of_trace(tr).tower(tw["type"]) == "DartMonkey":
                    tw["rng"] = 12345
            yield fr

    rep = run_diff(reseeded(), lambda: Names.of_trace(tr), gd, cfg, acts, tol=0.0)
    assert not rep.diverged, rep.format()
    rep = run_diff(reseeded(), lambda: Names.of_trace(tr), gd, cfg, acts, tol=0.0, sync_rng=False)
    assert rep.diverged and rep.first.path.endswith(".rng")
