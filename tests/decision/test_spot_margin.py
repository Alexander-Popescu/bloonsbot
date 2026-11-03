"""[dec-spot-margin] The margin rule of the scored spots (``players.scripted.SpotPlanner.choose``).

E10 match 1 (``game_data/live_sessions/e10_match1/reading.md``): four ``PlaceTower BombTower`` at (126, 210) x3 and
(138, 102) on patch reached the client and nothing was bought. Both points pass the sim mask but (134, 210) /
(146, 102) do not: the spots sit on the edge of the placeable area. A scored spot now also needs the mask at
(x +- M, y) and (x, y +- M), M = ``SPOT_MARGIN_PX``; with none such the old best spot stays.

[dec-spot-margin-2] The rule is the live bot's only: ``SpotPlanner`` / ``ScriptedPlayer.spot_margin`` default 0 (every
sim player keeps its spots), ``live.run`` builds its player with ``make_search_player(spot_margin=SPOT_MARGIN_PX)``.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.players import scripted as S

OFFSETS = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
TOWERS = ("BombTower", "DartlingGun", "GlueGunner", "BananaFarm", "MonkeyApprentice")
M = S.SPOT_MARGIN_PX


def _geom(gd, side: str = "left") -> S.FieldGeometry:
    return S.FieldGeometry.from_game_data(gd, "patch", side, TOWERS)


def _can_place_all(gd, side: str, tower: str, p, m: float) -> bool:
    from bloonsim.engine.placement import can_place
    from bloonsim.engine.state import SideState

    sd = SideState(index=0, map_name="patch", map_side=side)
    return all(can_place(sd, gd, "patch", tower, p[0] + dx * m, p[1] + dy * m).ok for dx, dy in OFFSETS)


def test_live_margin_is_eight_and_the_sim_default_is_off():
    assert S.SPOT_MARGIN_PX == 8.0
    geom = S.FieldGeometry(routes=(), allows=lambda t, x, y: True, footprints={}, overlaps=lambda *a: False,
                           on_path=lambda x, y: False)
    assert S.SpotPlanner(geom).margin == 0.0 and S.SpotPlanner(geom, margin=M).margin == 8.0
    assert S.ScriptedPlayer.spot_margin == 0.0


def test_make_search_player_sets_the_margin_and_live_run_passes_it():
    """``live.loop.make_search_player(spot_margin=)`` sets the player's margin before its reset (default 0: the
    harness's spots); ``live.run``'s live and replay players pass ``SPOT_MARGIN_PX``."""
    import ast
    import inspect

    from bloonsim.live import loop as L
    from bloonsim.live import run as R

    seen = []

    class _P:
        spot_margin = 0.0

        def reset(self, info):
            seen.append(self.spot_margin)

        def act(self, obs):
            return ()

    def _decider():
        return SimpleNamespace(compute=SimpleNamespace(think_mode="inline"),
                               executor=SimpleNamespace(resolve=lambda *a, **k: None),
                               build=lambda *a, **k: _P())

    info = SimpleNamespace(my_towers=())
    lp = L.make_search_player(None, 0, info, decider=_decider(), echo=None, spot_margin=M)
    assert lp.player.spot_margin == M and seen == [M]
    assert L.make_search_player(None, 0, info, decider=_decider(), echo=None).player.spot_margin == 0.0
    calls = [n for n in ast.walk(ast.parse(inspect.getsource(R)))
             if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "make_search_player"]
    assert len(calls) == 2
    for c in calls:
        kw = {k.arg: k.value for k in c.keywords}
        assert isinstance(kw.get("spot_margin"), ast.Name) and kw["spot_margin"].id == "SPOT_MARGIN_PX"


@pytest.mark.needs_game_data
def test_patch_edge_bomb_spot_is_rejected_and_the_chosen_spot_passes(gd):
    geom = _geom(gd, "left")
    rng = S._tower_range(gd, "BombTower")
    old = S.SpotPlanner(geom, 4.0, margin=0.0)
    new = S.SpotPlanner(geom, 4.0, margin=M)
    for p in ((126.0, 210.0), (138.0, 102.0)):
        assert geom.allows("BombTower", *p)  # the sim mask takes the match-1 spots ...
        from bloonsim.engine.placement import can_place
        from bloonsim.engine.state import SideState

        assert can_place(SideState(index=0, map_name="patch", map_side="left"), gd, "patch", "BombTower", *p).ok
        assert not new.margin_ok("BombTower", p)  # ... but not 8 px to their right
        assert not _can_place_all(gd, "left", "BombTower", p, 8.0)
    assert old.choose("BombTower", "coverage", rng) == (126.0, 210.0)  # the match-1 spot (old rule)
    p = new.choose("BombTower", "coverage", rng)
    assert p is not None and p != (126.0, 210.0)
    assert _can_place_all(gd, "left", "BombTower", p, 8.0) and geom.allows("BombTower", *p)
    # the next-best spot: every better-scoring free valid candidate fails the margin
    score = new.score("coverage", rng)
    i = int(np.nonzero((new.cand[:, 0] == p[0]) & (new.cand[:, 1] == p[1]))[0][0])
    better = np.nonzero((score > score[i]) & new.valid("BombTower"))[0]
    assert len(better) > 0 and not any(new.margin_ok("BombTower", tuple(new.cand[j])) for j in better)


@pytest.mark.needs_game_data
def test_spot_deep_inside_a_region_is_unchanged(gd):
    geom = _geom(gd, "right")
    rng = S._tower_range(gd, "BombTower")
    old = S.SpotPlanner(geom, 4.0, margin=0.0).choose("BombTower", "coverage", rng)
    new = S.SpotPlanner(geom, 4.0, margin=M).choose("BombTower", "coverage", rng)
    assert old == new == (114.0, 110.0)
    assert _can_place_all(gd, "right", "BombTower", new, 8.0)


@pytest.mark.needs_game_data
def test_no_spot_passing_the_margin_falls_back_to_the_old_rule(gd):
    # patch's land is too tight for a 40 x 40 Banana Farm with 8 px to spare in all four directions
    geom = _geom(gd, "left")
    new = S.SpotPlanner(geom, 4.0, margin=M)
    valid = new.valid("BananaFarm")
    assert valid.sum() > 0
    assert not any(new.margin_ok("BananaFarm", tuple(new.cand[i])) for i in np.nonzero(valid)[0])
    old = S.SpotPlanner(geom, 4.0, margin=0.0).choose("BananaFarm", "farm", 0.0)
    assert old is not None and new.choose("BananaFarm", "farm", 0.0) == old


def test_fallback_on_a_synthetic_field_with_a_single_placeable_point():
    only = (50.0, 50.0)
    geom = S.FieldGeometry(routes=(), allows=lambda t, x, y: (x, y) == only, footprints={},
                           overlaps=lambda *a: False, on_path=lambda x, y: False, width=100.0, height=100.0)
    assert S.SpotPlanner(geom, 4.0, margin=M).choose("DartMonkey", "any", 0.0) == only
    # with a margin-passing point available, it wins over a better-ordered edge point
    ok = {(50.0, 50.0), (58.0, 50.0), (42.0, 50.0), (50.0, 58.0), (50.0, 42.0), (10.0, 10.0)}
    geom2 = S.FieldGeometry(routes=(), allows=lambda t, x, y: (x, y) in ok, footprints={},
                            overlaps=lambda *a: False, on_path=lambda x, y: False, width=100.0, height=100.0)
    assert S.SpotPlanner(geom2, 4.0, margin=0.0).choose("DartMonkey", "any", 0.0) == (10.0, 10.0)
    assert S.SpotPlanner(geom2, 4.0, margin=M).choose("DartMonkey", "any", 0.0) == (50.0, 50.0)
    assert S.SpotPlanner(geom2, 4.0, margin=4.0).choose("DartMonkey", "any", 0.0) == (10.0, 10.0)  # fallback


@pytest.mark.needs_game_data
def test_player_spot_order_book_before_scored(gd):
    """``ScriptedPlayer._choose_spot``: a book spot still wins (not margin-tested); a type with no book spot takes
    the SpotPlanner's margin-passing spot with the live margin, the old spot (the match-1 one) in the sim."""
    from bloonsim.players.base import MatchInfo

    cfg = S.ScriptConfig(towers=("BombTower", "MonkeyApprentice"), eco=S.EcoPolicy(enabled=False),
                         build=(S.BuildStep("place", "MonkeyApprentice", "w1"),
                                S.BuildStep("place", "BombTower", "b1")))
    info = MatchInfo(player=0, map_name="patch", my_map_side="left", opponent_map_side="right",
                     my_towers=("BombTower", "MonkeyApprentice"), my_powers=(), opponent_towers=None,
                     opponent_powers=None, mode="Assault", ruleset="FreePowerups_BoostsOnly", dt=S.DT,
                     is_host=True, data_fingerprint="test")
    obs = SimpleNamespace(my_board=SimpleNamespace(towers=()))
    from bloonsim.maps_ai.book import load_book, side_spots

    book = side_spots(load_book(), "patch", "left")
    assert "BombTower" not in book
    sim = S.ScriptedPlayer(cfg, gd=gd)
    sim.reset(info)
    assert sim._choose_spot(obs, cfg.build[1]) == (126.0, 210.0)  # the sim's players keep their spots
    p = S.ScriptedPlayer(cfg, gd=gd)
    p.spot_margin = M  # what live.loop.make_search_player(spot_margin=SPOT_MARGIN_PX) sets
    p.reset(info)
    assert p.planner.margin == M
    assert p._choose_spot(obs, cfg.build[0]) == tuple(book["MonkeyApprentice"][0])
    spot = p._choose_spot(obs, cfg.build[1])
    assert spot is not None and spot != (126.0, 210.0) and _can_place_all(gd, "left", "BombTower", spot, 8.0)
