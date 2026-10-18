"""[fix-weapons2] First / Last / global-First target picks scan the by-distance grid with live values.

``CBloonManager::RebuildGrid`` @0x10010c1f0 sorts every cell list by ``BloonCompare_DistanceThenStrength``
@0x100109397 (stable list sort 0x10010c538). ``GetFirstBloon(pos, r)`` @0x10010781c then walks the cells x outer /
y inner within ``clamp(floorf((pos -+ r) / cell) -+ 1)``; in each list a node that does not beat the best so far ends
the cell (0x100107a45) BEFORE the popped / range / filter tests, and the first node passing them becomes the best
(next cell). Overflow list last: non-beating nodes are skipped, the first passing node is returned (0x100107bca).
``GetLastBloon(pos, r)`` @0x100107be2 walks each list backwards and ends the cell on a node that beats the best;
``GetFirstBloon()`` @0x10010837a (Any / Manual*) skips a non-beating node instead of ending the cell (0x1001083de).

A bloon whose distance changed after the rebuild (Ninja Distraction: MoveToPath cuts the distance, the pop follows in
the same tick) therefore hides the rest of its cell. Real trace ``battles_tv/btdb_20261017_170603_park_Arena_m1``
slot 0 tick 22265: Green 15701 (first of cell (8, 7) at the rebuild, 250.72) is sent back to 185.61 and popped; the
Boomerang 1095 and Ninja 1081 (First) keep the Blue 15700 (229.61, cell (8, 6)) and never reach the Yellow 15702
(231.04) behind the Green. The sim took the global minimum and picked the Yellow (spectator diff, ticks 22265-22393).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from bloonsim import core as _core
from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace"
SLOT, T0 = 0, 22265
OX = 16.0  # constants.FIELD_ORIGIN["left"]: side-local x = world x - 16
TX, TY = 132.87 - OX, 168.93  # the Boomerang 1095
BLUE, GREEN, YELLOW, YELLOW2 = 15700, 15701, 15702, 15703
CORES = [False] + ([True] if _core.available() else [])


def _state(gd, map_name="park", map_sides=("left", "right"), mode=None, ruleset=None):  # noqa: ANN001, ANN202
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    lo = Loadout(("BoomerangThrower", "NinjaMonkey"), ())
    kw = {k: v for k, v in (("mode", mode), ("ruleset", ruleset)) if v is not None}
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=0, map_sides=map_sides, **kw)
    return build_state(Scenario(config=cfg, round=20, time_into_round=0.0, natural_waves="none",
                                players=(PlayerSpec(0, 0, 100), PlayerSpec(0, 0, 100))), gd)


def _add(side, gd, ctx, kind, x, y, dist, route=0):  # noqa: ANN001, ANN202 - x, y: WORLD (trace) coordinates
    from bloonsim.engine import bloons as eb
    from bloonsim.f32 import f32

    bid = eb.add_bloon(side, gd, ctx, kind, sent=False, camo=False, regrow=False)
    b = side.bloons
    r = b.row_of(bid)
    b.route[r] = route
    b.x[r], b.y[r], b.distance[r] = f32(x - OX), f32(y), f32(dist)
    return bid


def _pop(side, bid, dist=None):  # noqa: ANN001, ANN202
    from bloonsim.engine import bloons as eb
    from bloonsim.f32 import f32

    r = side.bloons.row_of(bid)
    if dist is not None:
        side.bloons.distance[r] = f32(dist)
    eb.mark_damage(side, r, 0.0)


def _ctx(ms, gd, cpp):  # noqa: ANN001, ANN202
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=0, slot=0)
    ctx.scratch["core.cpp"] = cpp
    return ctx


def _pick(side, gd, ctx, x, y, r, mode):  # noqa: ANN001, ANN202
    from bloonsim.engine import targeting as T

    return T.select_target(side, gd, ctx, x, y, r, camo_ok=False, underground_ok=False, targeting_filter=None,
                           mode=mode, origin=(x, y))


def _global_min(side, gd, ctx, x, y, r, mode):  # noqa: ANN001, ANN202 - the pre-fix rule (find_target)
    from bloonsim.engine import targeting as T

    rows = T.rows_in_range(side, gd, ctx, x, y, r, camo_ok=False)
    return T.find_target(side, gd, ctx, rows, mode, (x, y))


# ---------------------------------------------------------------------------------------------------------------
# unit tests (no trace needed)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cpp", CORES)
def test_first_stops_at_a_bloon_sent_back_after_the_rebuild(gd, cpp):
    """The trace case in miniature: cells (8, 6) = [Blue], (8, 7) = [Green, Yellow2, Yellow] at the rebuild."""
    from bloonsim.engine import targeting as T

    ms = _state(gd)
    side = ms.sides[0]
    ctx = _ctx(ms, gd, cpp)
    blue = _add(side, gd, ctx, "Blue", 175.69, 167.23, 229.61)
    green = _add(side, gd, ctx, "Green", 179.42, 187.86, 250.72)
    yellow = _add(side, gd, ctx, "Yellow", 175.82, 168.65, 231.04)
    yellow2 = _add(side, gd, ctx, "Yellow", 176.62, 177.05, 239.47)
    T.build_grid(side, gd, ctx)
    assert _pick(side, gd, ctx, TX, TY, 120.0, "First") == green
    _pop(side, green, 185.61)  # Distraction: sent back, then popped, after the rebuild
    _pop(side, yellow2)
    assert _global_min(side, gd, ctx, TX, TY, 120.0, "First") == yellow
    assert _pick(side, gd, ctx, TX, TY, 120.0, "First") == blue
    # GetFirstBloon() (Any): a non-beating node is only skipped, so the Yellow behind the Green is reached
    assert _pick(side, gd, ctx, TX, TY, math.inf, "Any") == yellow
    # without the stale node the scan equals the global minimum
    ctx2 = _ctx(ms, gd, cpp)
    T.build_grid(side, gd, ctx2)
    assert _pick(side, gd, ctx2, TX, TY, 120.0, "First") == yellow


@pytest.mark.parametrize("cpp", CORES)
def test_last_walks_backwards_and_stops_at_a_bloon_that_beats_the_best(gd, cpp):
    from bloonsim.engine import targeting as T

    ms = _state(gd)
    side = ms.sides[0]
    ctx = _ctx(ms, gd, cpp)
    blue = _add(side, gd, ctx, "Blue", 175.69, 167.23, 229.0)  # cell (8, 6)
    _add(side, gd, ctx, "Red", 176.0, 170.0, 240.0)  # cell (8, 7) ...
    q = _add(side, gd, ctx, "Red", 177.0, 175.0, 200.0)
    s = _add(side, gd, ctx, "Red", 178.0, 180.0, 150.0)  # ... sorted last (smallest distance)
    T.build_grid(side, gd, ctx)
    assert _pick(side, gd, ctx, TX, TY, 120.0, "Last") == s
    _pop(side, s, 260.0)  # moved ahead after the rebuild: beats the Blue -> ends the cell before q
    assert _global_min(side, gd, ctx, TX, TY, 120.0, "Last") == q
    assert _pick(side, gd, ctx, TX, TY, 120.0, "Last") == blue


def test_grid_window_matches_the_getter_bounds():
    from types import SimpleNamespace

    from bloonsim.engine import targeting as T

    side = SimpleNamespace(map_side="left")  # world x = local x + 16
    # x: (148.87 -+ 120) / 21 -> floor 1 / 12 -> 0 / 13; y: (168.93 -+ 120) / 24 -> 2 / 12 -> 1 / 13
    assert T.grid_window(side, 132.87, 168.93, 120.0) == (0, 13, 1, 13)
    assert T.grid_window(side, 10.0, 10.0, 0.0) == (0, 2, 0, 1)
    assert T.grid_window(side, 500.0, 380.0, 50.0) == (21, 23, 12, 15)
    assert T.grid_window(SimpleNamespace(map_side="right"), 10.0, 10.0, 0.0) == (11, 13, 0, 1)  # 266 / 21 = 12.7


# ---------------------------------------------------------------------------------------------------------------
# the real trace
# ---------------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def trace(game_data_root):  # noqa: ANN001, ANN201
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(SLOT):
        if fr.tick > T0:
            break
        if fr.tick >= T0 - 2:
            frames[fr.tick] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


@pytest.mark.parametrize("cpp", CORES)
def test_park_22265_boomerang_and_ninja_keep_the_blue(trace, cpp):
    from bloonsim import constants as C
    from bloonsim.engine import targeting as T
    from bloonsim.engine import towers as TW
    from bloonsim.engine import weapons as W

    F, st, gd = trace
    names = {v: k for k, v in C.BLOON_TYPE_FLAGS.items()}
    real = {b["id"]: b for b in F[T0].bloons if not b["removed"]}
    prev = {b["id"]: b for b in F[T0 - 1].bloons}
    prev2 = {b["id"]: b for b in F[T0 - 2].bloons}
    assert real[GREEN]["health"] == 0.0 and real[GREEN]["status_mask"] == 1 << 4 and real[YELLOW2]["health"] == 0.0
    assert real[GREEN]["distance"] < real[BLUE]["distance"] < real[YELLOW]["distance"]
    ms = _state(gd, st.map_name, st.map_sides, st.mode, st.ruleset)
    side = ms.sides[SLOT]
    ctx = _ctx(ms, gd, cpp)
    sim_id = {}
    for rid, rb in real.items():
        d = rb["distance"]
        if rid == GREEN:  # its distance in the rebuild: one more step along the path before the Distraction
            d = prev[GREEN]["distance"] + (prev[GREEN]["distance"] - prev2[GREEN]["distance"])
        sim_id[rid] = _add(side, gd, ctx, names[rb["type"]], rb["x"], rb["y"], d, int(rb["path_index"]))
    T.build_grid(side, gd, ctx)
    _pop(side, sim_id[GREEN], real[GREEN]["distance"])
    _pop(side, sim_id[YELLOW2])
    rt = {}
    for tid, kind in ((1095, "BoomerangThrower"), (1081, "NinjaMonkey")):
        t = next(t for t in F[T0].towers if t["id"] == tid)
        assert (t["ul0"], t["ul1"], t["target_mode"]) == (4, 2, 1)
        tw = TW.create_tower(side, gd, ctx, kind, t["x"] - OX, t["y"], owner=0, price_paid=0.0)
        for p in (0, 0, 0, 0, 1, 1):
            TW.apply_upgrade(side, gd, ctx, tw, p, 0.0)
        spec = TW.spec(gd, tw, W._policy(ctx)).weapons[0]
        rt[tid] = W.find_weapon_target(side, gd, ctx, tw, spec)
        r = W.weapon_range(tw, spec)
        assert _global_min(side, gd, ctx, tw.x, tw.y, r, "First") == sim_id[YELLOW]  # the old pick
    assert rt == {1095: sim_id[BLUE], 1081: sim_id[BLUE]}
    assert np.all(side.bloons.alive[: side.bloons.n])
