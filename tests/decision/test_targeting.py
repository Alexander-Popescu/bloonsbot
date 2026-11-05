"""[T11] Targeting modes and flight paths by the engine's forks (``bloonsim.decision.targeting``; owner 2026-11-05:
"you take into account best targeting modes for each tower in its placement / type / upgrades right including
pathing for ace?")."""

from __future__ import annotations

import numpy as np
import pytest

from bloonsim.decision import targeting as TG
from bloonsim.match.actions import PlaceTower, SetTargeting, TowerCommand
from bloonsim.players import scripted as S
from tests.decision._live_positions import position, requires

TOWERS = ("MonkeyAce", "BananaFarm", "Bloonchipper", "DartMonkey")


# ---------------------------------------------------------------------------------------------------- pure rules

def test_path_offsets_reproduce_the_default_pattern(gd):
    from bloonsim.maps_ai.spots import aircraft_reach

    ar = aircraft_reach(gd, "MonkeyAce")
    paths = TG.path_offsets(ar)
    assert [i for i, _ in paths] == [0, 1, 2]
    assert np.allclose(paths[0][1], ar.offsets)  # DefaultFlightPath 0 = the T8 pattern
    # 1 = the horizontal figure-8 (x spans +-120), 2 = the circle of radius 0.75 x 120
    assert paths[1][1][:, 0].max() == pytest.approx(120.0, abs=0.5)
    assert np.hypot(paths[2][1][:, 0], paths[2][1][:, 1]).max() == pytest.approx(90.0, abs=0.5)
    heli = aircraft_reach(gd, "HeliPilot")
    assert [i for i, _ in TG.path_offsets(heli)] == [-1]  # FollowPlayer: no path to choose


def test_cycle_and_actions():
    ch = TG.ModeChoice(tower_id=7, type_name="Bloonchipper", cur_mode="First", cur_path=None, mode="Strong",
                       path=None, modes=("First", "Last", "Close", "Strong"))
    assert ch.changed and ch.cycle() == ("prev", 1)
    assert ch.actions() == [SetTargeting(7, "Strong")]
    ace = TG.ModeChoice(tower_id=9, type_name="MonkeyAce", cur_mode="Any", cur_path=0, mode="Any", path=2)
    assert ace.actions() == [TowerCommand(9, "flight_path", (2,))]
    assert ace.actions(paths=False) == []
    keep = TG.ModeChoice(tower_id=9, type_name="X", cur_mode="First", cur_path=None, mode="First", path=None)
    assert not keep.changed and keep.actions() == []


@pytest.mark.parametrize("side", ["left", "right"])
def test_spot_planner_scores_the_best_path(gd, side):
    """The Ace's spot score is the max over its three paths; the path is recorded per spot; >= the default."""
    geom = S.FieldGeometry.from_game_data(gd, "glacier", side, TOWERS)
    sp = S.SpotPlanner(geom, 4.0, margin=S.SPOT_MARGIN_PX)
    ar = geom.aircraft["MonkeyAce"]
    best = sp.pattern_coverage("MonkeyAce")
    default = sp._offsets_coverage(ar.offsets, float(ar.reach), "coverage")
    assert np.all(best >= default - 1e-9)
    p = sp.choose("MonkeyAce", "coverage", S._tower_range(gd, "MonkeyAce"))
    path = sp.best_path("MonkeyAce", p)
    assert path in (0, 1, 2)
    i = int(np.argmin((sp.cand[:, 0] - p[0]) ** 2 + (sp.cand[:, 1] - p[1]) ** 2))
    per = [sp._offsets_coverage(o, float(ar.reach), "coverage")[i] for _, o in TG.path_offsets(ar)]
    assert best[i] == pytest.approx(max(per)) and per[path] == pytest.approx(max(per))
    assert best[i] >= default[i]
    print(f"glacier {side}: Ace spot {p} path {path}; coverage per path {[round(v) for v in per]}")
    assert sp.best_path("DartMonkey", p) is None


# ------------------------------------------------------------------------------------- real positions (match 6)

def _with_ace_at_the_new_spot(pos):
    """Match 6 at the position with a second Ace on glacier's new spot (``SpotPlanner.choose``; T8), placed in a
    fork with the cash granted; returns (state, the new Ace's id, the spot planner's path for it)."""
    from bloonsim.fast.rollout import Rollout

    gd, me = pos.gd, pos.player
    st = pos.fork()
    side = st.sides[me].map_side
    geom = S.FieldGeometry.from_game_data(gd, "glacier", side, TOWERS)
    sp = S.SpotPlanner(geom, 4.0, margin=S.SPOT_MARGIN_PX)
    occupied = [(S.footprint_for(gd, t.type_name), (t.x, t.y)) for t in st.sides[me].towers.values()
                if t.kind == "tower"]
    p = sp.choose("MonkeyAce", "coverage", S._tower_range(gd, "MonkeyAce"), occupied)
    st.players[me].cash = float(st.players[me].cash) + 5000.0
    before = set(st.sides[me].towers)
    r = Rollout(st, gd, require_native=False)
    r.submit(me, PlaceTower("MonkeyAce", float(p[0]), float(p[1])))
    r.step(2)
    ms = r.state
    new = [tid for tid, t in ms.sides[me].towers.items() if tid not in before and t.type_name == "MonkeyAce"]
    assert new, ("Ace not placed", p, r.poll_results())
    return ms, new[0], sp.best_path("MonkeyAce", p), p, sp


#: positions with bloons on our field (r18: his MOAB queued / about to leak)
FIELD_POSITIONS = ("m6:t19209", "m6:t19838")


@requires(*FIELD_POSITIONS)
@pytest.mark.parametrize("name", FIELD_POSITIONS)
def test_m6_ace_at_the_new_spot_picks_a_path(name):
    pos = position(name)
    ms, ace, prefer, p, sp = _with_ace_at_the_new_spot(pos)
    modes, cur = TG.tower_options(ms, pos.gd, ace)
    assert cur == 0 and modes == ()  # MonkeyAce: one targeting mode ("Any"); the plane's DefaultFlightPath 0
    ch = TG.best_mode(ms, ace, gd=pos.gd, prefer_path=prefer)
    print(f"{name} Ace at {p} (spot path {prefer}): {ch.line()}")
    assert ch.path in (0, 1, 2) and ch.forks == 3 and ch.mode == "Any"
    rows = {lb.split(" ")[0]: (lost, left) for lb, lost, left in ch.table}
    chosen = rows[f"Any/p{ch.path}"]
    assert chosen[0] <= rows["Any/p0"][0]  # lives lost: never worse than the default path
    assert chosen[0] < rows["Any/p0"][0] or chosen[1] <= rows["Any/p0"][1] + TG.TIE_RBE  # pops: no fewer
    ar = sp.geom.aircraft["MonkeyAce"]
    i = int(np.argmin((sp.cand[:, 0] - p[0]) ** 2 + (sp.cand[:, 1] - p[1]) ** 2))
    covs = [sp._offsets_coverage(o, float(ar.reach), "coverage")[i] for _, o in TG.path_offsets(ar)]
    assert covs[prefer] >= covs[0]  # the spot's recorded path covers at least the default
    assert ch.wall_ms < 1000.0


@requires(*FIELD_POSITIONS)
@pytest.mark.parametrize("name", FIELD_POSITIONS)
def test_live_ranks_no_flight_path(name):
    """E10 match 11 (t3487 / t14911 / t15436): the Ace's path change won 3 times live and had no input; live
    (``paths=False``) no path is forked, so no path change can win and no TowerCommand is emitted."""
    pos = position(name)
    ms, ace, prefer, p, sp = _with_ace_at_the_new_spot(pos)
    ch = TG.best_mode(ms, ace, gd=pos.gd, prefer_path=prefer, paths=False)
    assert ch.forks == 0 and ch.path == ch.cur_path == 0 and ch.reason == "no choice"
    assert not ch.changed and ch.actions(paths=True) == [] and ch.actions(paths=False) == []
    assert "->" not in ch.line().split("[")[0]  # no path change in the logged choice


@requires(*FIELD_POSITIONS)
@pytest.mark.parametrize("name", FIELD_POSITIONS)
def test_m6_chipper_best_mode_against_the_lines_strong(name):
    """The Chipper the line set to Strong (id 1246 at (135.6, 228.3)): the engine's best mode on the real round-18
    field, with the reason (equal to Strong or not)."""
    pos = position(name)
    st, gd = pos.state, pos.gd
    t = st.sides[pos.player].towers[1246]
    assert t.type_name == "Bloonchipper" and t.targeting == "Strong"
    ch = TG.best_mode(st, 1246, gd=gd)
    print(f"{name} {ch.line()}")
    assert ch.cur_mode == "Strong" and ch.mode in ("First", "Last", "Close", "Strong")
    assert ch.forks == 4 and len(ch.table) == 4
    assert ch.reason
    if ch.mode != "Strong":
        assert f"{ch.mode} beats Strong" in ch.reason
    assert ch.wall_ms < 1000.0


@requires("m6:t9804")
def test_m6_cost_per_tower_under_a_second():
    pos = position("m6:t9804")
    st, gd = pos.state, pos.gd
    total = 0
    for tid, t in st.sides[pos.player].towers.items():
        if t.kind != "tower":
            continue
        ch = TG.best_mode(st, tid, gd=gd)
        print(f"m6:t9804 {ch.line()}")
        assert ch.forks <= TG.MAX_FORKS and ch.wall_ms < 1000.0
        total += ch.forks
    assert total > 0
