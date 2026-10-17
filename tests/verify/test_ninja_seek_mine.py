"""Seeking Shuriken (Ninja 3/1) FindTarget on a map with routes of different length.  [fix-seek]

Battles TV trace ``battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace`` (map mine, field 1 = right, world x - 256
= sim x). Route 0 is 1581 px, route 1 is 1497 px. Tick 3838: Ninja 632's two shurikens (1890, 1891, 3/1 so
Target movement, no stored target) turn +15 degrees (the full TurnSpeed step) towards bloon 595 on route 0 (distance
travelled 164.2, 1417 px to go), away from the Reds on route 1 right in front of them (582: travelled 129.9, only
1367 px to go). ``CTargetMovement::FindTarget`` @0x100411d0c mode First keeps the bloon with the greatest raw +0x340
(0x100411f2a / 0x100411f46), not the least distance to the end of its route as tower targeting does
(``BloonCompare_DistanceThenStrength`` @0x100109397 on ``GetDistanceToPathEnd``). The sim keyed First on distance to
the end and turned -6 degrees; the trace diff diverged at 3838 (projectile x/y) and passes it with the fix.

The state at FindTarget time is rebuilt from the trace: the bloons of frame 3838 (BLOONS runs before TASKS; the two
bloons the shurikens pop later in that tick are still listed), the shuriken's position (frame 3837) and direction (the
3836 -> 3837 step)."""

from __future__ import annotations

import math

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace"
OX = 256.0
NINJA, SHURIKEN, WANT = 632, 1890, 595
T = 3838


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.trace.reader import Trace

    out = {}
    for fr in Trace.open(path).frames(1):
        if T - 2 <= fr.tick <= T:
            out[fr.tick] = fr
        if fr.tick > T:
            break
    return out


@pytest.fixture(scope="module")
def agd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Arena", "Default")


def _proj(fr):
    return next(k for k in fr.tasks if k["id"] == SHURIKEN)


def _seek_task(gd, seq):
    """(weapon slot, index path, TaskSpec) of the Ninja's projectile with Target movement."""
    from bloonsim.data.upgrades import ResolutionPolicy
    from bloonsim.unknowns import UnknownsConfig

    rt = gd.resolved("NinjaMonkey", seq, ResolutionPolicy.from_unknowns(UnknownsConfig()))

    def walk(tasks, path):
        for i, t in enumerate(tasks):
            mv = (t.params or {}).get("Movement") or {}
            if t.type == "Projectile" and mv.get("Type") == "Target":
                return path + (i,), t
            hit = walk(t.children, path + (i,))
            if hit:
                return hit
        return None

    for slot, w in enumerate(rt.weapons):
        hit = walk(w.tasks, ()) if w is not None else None
        if hit:
            return slot, hit[0], hit[1]
    raise AssertionError("no Target-movement projectile on NinjaMonkey " + str(seq))


def _state(frames, gd):
    """Side 1 at tick 3838's TASKS phase: the trace's bloons and one seeking shuriken at its 3837 position."""
    import numpy as np

    from bloonsim.engine import bloons as eb
    from bloonsim.engine import tasks
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import bloon_name

    tw = next(t for t in frames[T].towers if t["id"] == NINJA)
    assert (tw["ul0"], tw["ul1"]) == (3, 1)
    seq = (0, 0, 0, 1)
    cfg = MatchConfig(map_name="mine", loadouts=(Loadout(("DartMonkey",)), Loadout(("NinjaMonkey",))),
                      map_sides=("left", "right"), mode="Arena", ruleset=gd.rules.ruleset)
    sc = Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(1e6, 0.0, 100, towers=(
                      TowerSpec("NinjaMonkey", tw["x"] - OX, tw["y"], seq),))))
    ms = build_state(sc, gd)
    side = ms.sides[1]
    st = next(iter(side.towers.values()))
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick, slot=1)
    idmap = {}
    for b in frames[T].bloons:
        if b["removed"]:
            continue
        bid = eb.add_bloon(side, gd, ctx, bloon_name(b["type"]), sent=False,
                           camo=bool(b["status_mask"] & (1 << 11)), regrow=bool(b["status_mask"] & (1 << 10)))
        row = side.bloons.row_of(bid)
        side.bloons.route[row] = int(b["path_index"])
        side.bloons.distance[row] = f32(b["distance"])
        eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
        assert abs(float(side.bloons.x[row]) - (b["x"] - OX)) < 1e-3 and abs(float(side.bloons.y[row]) - b["y"]) < 1e-3
        idmap[b["id"]] = bid
    slot, path, task = _seek_task(gd, seq)
    a, c = _proj(frames[T - 2]), _proj(frames[T - 1])
    heading = math.atan2(c["x"] - a["x"], -(c["y"] - a["y"]))
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick, slot=1)
    before = {t.id for t in list(side.tasks.values()) + side.pending_tasks}
    tasks.run_task(task, TaskContext(side=side, gd=gd, ctx=ctx, owner_player=1, tower=st, weapon_slot=slot,
                                     origin=(f32(c["x"] - OX), f32(c["y"])), ref=("tower", "NinjaMonkey", seq, slot),
                                     path=path, heading=heading, can_hit_camo=False))
    new = [t for t in list(side.tasks.values()) + side.pending_tasks if t.id not in before and t.kind == "projectile"]
    assert len(new) == 1
    p = new[0]
    p.private["mv"]["target"] = None  # the movement's own target is null at 3838 (it turns away from 582)
    return ms, side, ctx, p, task, {v: k for k, v in idmap.items()}


def test_seek_first_is_max_distance_travelled_on_mine(frames, agd):
    from bloonsim.engine import projectiles as P
    from bloonsim.engine.targeting import dist_to_end, row_of

    ms, side, ctx, p, task, inv = _state(frames, agd)
    mv = task.params["Movement"]
    assert mv.get("TargetMode", "First") == "First"
    found = P._seek(side, agd, ctx, p, mv)
    assert inv[found] == WANT
    # the tower rule (least distance to the end of the bloon's route) would pick a Red on the shorter route 1
    import numpy as np

    b = side.bloons
    rows = np.array([r for r in (row_of(side, sid) for sid in inv)
                     if P._angle_off(p, float(b.x[r]), float(b.y[r])) <= float(mv["SeekAngle"])
                     and math.hypot(float(b.x[r]) - p.x, float(b.y[r]) - p.y) <= float(mv["TargetRange"])],
                    dtype=np.int64)
    d2e = dist_to_end(side, agd, ctx, rows)
    old = int(b.id[rows[int(np.argmin(d2e))]])
    assert inv[old] != WANT and int(b.route[row_of(side, old)]) == 1
    assert int(b.route[row_of(side, found)]) == 0


def test_seeking_shuriken_step_matches_tick_3838(frames, agd):
    """One CTargetMovement::Process step from the 3837 state lands on the real 3838 position (the +15 degree turn)."""
    from bloonsim.engine import projectiles as P

    ms, side, ctx, p, task, inv = _state(frames, agd)
    P._move_target(side, agd, ctx, p, task, task.params["Movement"])
    real = _proj(frames[T])
    assert abs(p.x - (real["x"] - OX)) < 2e-3 and abs(p.y - real["y"]) < 2e-3
    a, c = _proj(frames[T - 2]), _proj(frames[T - 1])
    turn = math.degrees(math.atan2(real["y"] - c["y"], real["x"] - c["x"]) - math.atan2(c["y"] - a["y"], c["x"] - a["x"]))
    assert turn == pytest.approx(15.0, abs=0.05)  # TurnSpeed 900 deg/s * dt, clockwise on screen (towards 595)
