"""Placement layer: legal grids, coverage scores, layouts and the opening book.  [MAPS]"""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import combinations

import numpy as np
import pytest

from bloonsim.data.mask import footprints_overlap, mask_allows
from bloonsim.maps_ai.book import SIDES, assign_refs, load_book, side_spots, validate_book
from bloonsim.maps_ai.layout import overlap_grid, plan_layout
from bloonsim.maps_ai.spots import SpotField, footprint_key, spot_field, tower_footprint
from bloonsim.players.scripted import load_strategy

pytestmark = pytest.mark.needs_game_data

META_TOWERS = ("Bloonchipper", "MonkeyApprentice", "BananaFarm")
SAMPLE_MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam", "ice_flow", "mondrian", "interchange")


# ---------------------------------------------------------------------------------------------- book

def test_book_covers_every_map_and_side(gd):
    book = load_book()
    assert book["fingerprint"] == gd.fingerprint, "book.json is stale: python -m bloonsim.maps_ai.book build"
    maps = {r[0] for r in gd.map_list}
    assert len(maps) == 66 and set(book["maps"]) == maps
    meta = load_strategy("meta")
    wanted = {t: sum(1 for s in meta.build if s.kind == "place" and s.tower == t) for t in META_TOWERS}
    for m in maps:
        for side in SIDES:
            spots = side_spots(book, m, side)
            # every defence tower of the meta build has a spot on every side (farms may not fit on tiny land)
            assert len(spots.get("Bloonchipper", ())) == wanted["Bloonchipper"], (m, side)
            assert len(spots.get("MonkeyApprentice", ())) == wanted["MonkeyApprentice"], (m, side)
            assert len(spots.get("BananaFarm", ())) <= wanted["BananaFarm"]


def test_every_book_spot_is_legal(gd):
    """Each spot through the engine's own placement test, with all earlier book towers of its side standing."""
    assert validate_book(gd, load_book()) == []


def test_every_book_spot_passes_mask_and_pairwise_overlap(gd):
    book = load_book()
    for m, sides in book["maps"].items():
        for side in SIDES:
            mask = gd.map(m).sides[side].mask
            towers = [(t, tuple(p)) for t, pts in sides[side].items() for p in pts]
            for t, p in towers:
                assert mask_allows(mask, tower_footprint(gd, t), *p), (m, side, t, p)
            for (ta, pa), (tb, pb) in combinations(towers, 2):
                assert not footprints_overlap(tower_footprint(gd, ta), pa, tower_footprint(gd, tb), pb), \
                    (m, side, ta, pa, tb, pb)


def test_assign_refs_maps_the_kth_place_step_of_a_type_to_its_kth_spot(gd):
    book = load_book()
    meta = load_strategy("meta")
    refs = assign_refs(book, "park", "left", meta.build)
    spots = side_spots(book, "park", "left")
    assert refs["chip1"] == spots["Bloonchipper"][0]
    assert refs["chip2"] == spots["Bloonchipper"][1]
    assert refs["wiz3"] == spots["MonkeyApprentice"][2]
    assert refs["farm1"] == spots["BananaFarm"][0]


# ---------------------------------------------------------------------------------------------- spots

@pytest.mark.parametrize("map_name", SAMPLE_MAPS[:5])
def test_legal_grid_matches_mask_allows(gd, map_name):
    rng = np.random.default_rng(1)
    fps = {}
    for t in gd.player_towers:
        fp = tower_footprint(gd, t)
        fps.setdefault(footprint_key(fp), fp)
    for side in SIDES:
        f = SpotField(gd, map_name, side, use_cache=False)
        mask = f.msd.mask
        for fp in fps.values():
            legal = f.legal_fp(fp)
            idx = rng.choice(legal.size, 400, replace=False)
            legal_idx = np.flatnonzero(legal.ravel())
            if len(legal_idx):
                idx = np.concatenate([idx, rng.choice(legal_idx, min(200, len(legal_idx)), replace=False)])
            for k in idx:
                iy, ix = divmod(int(k), legal.shape[1])
                x, y = f.point(iy, ix)
                assert bool(mask_allows(mask, fp, x, y)) == bool(legal[iy, ix]), (map_name, side, fp, x, y)


def test_known_spot_covers_more_than_a_far_one(gd):
    """Park left: the inside of the loop sees most of the track; the top-left corner sees little of it."""
    f = spot_field(gd, "park", "left")
    legal = f.legal("Bloonchipper")
    score = f.score(110.0)
    inside = f.index_of(128, 152)  # between the two arms of the loop
    corner = f.index_of(16, 16)  # top-left grass, far from the loop
    assert legal[inside] and legal[corner]
    assert score[inside] > 2 * score[corner]
    # the coverage length is bounded by the route lengths
    comp = f.components(110.0)
    total = sum(len(r.points) * r.step for r in f.routes)
    assert comp[:, 0].sum(axis=0).max() <= total + 1e-6
    # the best legal spot is near the loop's middle, not at an edge
    iy, ix = np.unravel_index(np.argmax(np.where(legal, score, -np.inf)), score.shape)
    x, y = f.point(iy, ix)
    assert 60 < x < 180 and 80 < y < 240


def test_tier_and_weapon_reach(gd):
    from bloonsim.maps_ai.spots import tier_ranges, weapon_reach_profile

    # [merge] world units (ES §1.5): file ranges x 0.625 (110 -> 68.75, 140 -> 87.5), MOAB HitAddon 45 -> 28.125
    assert tier_ranges(gd, "Bloonchipper")[(0, 0)] == 68.75 and tier_ranges(gd, "Bloonchipper")[(0, 1)] == 87.5
    # base Apprentice bolt: TargetRange 75 (+28.125 MOAB HitAddon, rounded), the bolt flies 150
    assert {(n, m) for n, m, _ in weapon_reach_profile(gd, "MonkeyApprentice", ())} == {(75.0, 103.0)}
    # Dragon's Breath flames live 0.4 s at 115.625 u/s: 46.25 + projectile + bloon radius, below the 75 range
    dragon = [(n, m, w) for n, m, w in weapon_reach_profile(gd, "MonkeyApprentice", (1, 1, 1)) if n < 75]
    assert len(dragon) == 1 and 46 < dragon[0][0] < 75 and dragon[0][0] < dragon[0][1] < 103
    assert dragon[0][2] == max(w for _, _, w in weapon_reach_profile(gd, "MonkeyApprentice", (1, 1, 1)))


def test_cache_roundtrip_is_keyed_by_fingerprint(gd, tmp_path, monkeypatch):
    from bloonsim.maps_ai.spots import CACHE_ENV, cache_dir

    monkeypatch.setenv(CACHE_ENV, str(tmp_path))
    a = SpotField(gd, "offside", "right")
    legal = a.legal("Bloonchipper").copy()
    comp = a.components(120.0).copy()
    a.save()
    assert cache_dir(gd).name == gd.fingerprint[:16] and list(cache_dir(gd).glob("offside_right_*.npz"))
    b = SpotField(gd, "offside", "right")
    assert 120.0 in b._cov and footprint_key(tower_footprint(gd, "Bloonchipper")) in b._legal
    assert (b.legal("Bloonchipper") == legal).all()
    assert (b.components(120.0) == comp).all()  # cold and warm caches give identical scores


def test_earliness_is_per_route(gd):
    """Park: the natural route (node 0) and the sent route (node 1) are one track walked in opposite directions,
    so a spot near the natural entrance is early for natural bloons and late for sends."""
    from bloonsim.maps_ai.spots import ScoreParams

    f = spot_field(gd, "park", "left")
    assert len(f.routes) == 2 and f.routes[0].sent and f.routes[1].natural == 1.0
    p = f.index_of(178, 60)  # near the top-right entrance of node 0
    assert f.legal("Bloonchipper")[p]
    natural_only = ScoreParams(sent_share=0.0, earliness=0.5, bend=0.0)
    sent_only = ScoreParams(sent_share=1.0, earliness=0.5, bend=0.0)
    flat_nat = ScoreParams(sent_share=0.0, earliness=0.0, bend=0.0)
    flat_sent = ScoreParams(sent_share=1.0, earliness=0.0, bend=0.0)
    s = {k: f.score_range(110.0, v)[p] for k, v in
         (("nat", natural_only), ("sent", sent_only), ("fn", flat_nat), ("fs", flat_sent))}
    assert s["nat"] > s["fn"]  # early for natural bloons: boosted
    assert s["sent"] < s["fs"]  # late for sends: discounted


# ---------------------------------------------------------------------------------------------- layout

@pytest.mark.parametrize("map_name", SAMPLE_MAPS)
def test_layout_never_overlaps_and_is_legal(gd, map_name):
    meta = load_strategy("meta")
    for side in SIDES:
        lay = plan_layout(gd, map_name, side, meta.build)
        mask = gd.map(map_name).sides[side].mask
        towers = [(lay.towers[r], lay.spots[r]) for r in lay.spots]
        assert towers
        for t, p in towers:
            assert mask_allows(mask, tower_footprint(gd, t), *p)
        for (ta, pa), (tb, pb) in combinations(towers, 2):
            assert not footprints_overlap(tower_footprint(gd, ta), pa, tower_footprint(gd, tb), pb)
        assert not [r for r in lay.missing if lay.towers.get(r) != "BananaFarm" and r.startswith(("chip", "wiz"))]


def test_layout_respects_towers_already_standing(gd):
    meta = load_strategy("meta")
    free = plan_layout(gd, "park", "left", meta.build)
    best = free.spots["chip1"]
    lay = plan_layout(gd, "park", "left", meta.build, occupied=[("BananaFarm", best)])
    farm = tower_footprint(gd, "BananaFarm")
    for r, p in lay.spots.items():
        assert not footprints_overlap(tower_footprint(gd, lay.towers[r]), p, farm, best)


def test_layout_reserves_premium_spots_by_horizon_investment(gd):
    """chip1 is bought first and upgraded most before round 20: it gets the best chipper spot; the round-22 and
    round-26 Chippers come after every early tower; farms stay off the path."""
    from bloonsim.maps_ai.layout import HORIZON_ROUND, placements_from_build

    meta = load_strategy("meta")
    plan = {p.ref: p for p in placements_from_build(gd, meta.build)}
    assert plan["chip3"].early_investment == 0 and plan["chip4"].early_investment == 0  # bought after round 20
    assert plan["chip1"].early_investment > plan["wiz1"].early_investment > 0
    assert plan["chip3"].investment > plan["wiz1"].investment  # whole-build investment would rank chip3 first
    assert HORIZON_ROUND < 22
    lay = plan_layout(gd, "park", "left", meta.build)
    f = spot_field(gd, "park", "left")
    for r, p in lay.spots.items():
        if lay.towers[r] == "BananaFarm":
            assert f.path_distance()[f.index_of(*p)] >= 30.0, (r, p)
    assert lay.scores["chip1"] >= max(v for r, v in lay.scores.items() if r.startswith("chip"))


def test_overlap_grid_matches_pairwise_rule(gd):
    rng = np.random.default_rng(3)
    fps = [tower_footprint(gd, t) for t in ("Bloonchipper", "BananaFarm", "MonkeyAce", "SuperMonkey", "HeliPilot")]
    X = rng.uniform(0, 240, 300)
    Y = rng.uniform(0, 320, 300)
    for a in fps:
        for b in fps:
            old = (120.0, 160.0)
            got = overlap_grid(X, Y, a, b, old)
            want = np.array([footprints_overlap(a, (x, y), b, old) for x, y in zip(X, Y)])
            assert (got == want).all()


# ---------------------------------------------------------------------------------------------- player

def _first_chipper(gd, opening_book: bool):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.players.scripted import ScriptedPlayer

    cfg = replace(load_strategy("meta"), opening_book=opening_book)
    config = MatchConfig(map_name="park", loadouts=(Loadout(cfg.towers), Loadout(cfg.towers)), seed=1)
    slots = (PlayerSlot(player=ScriptedPlayer(cfg, gd=gd), decision_period_ticks=6),
             PlayerSlot(player=IdlePlayer(), decision_period_ticks=6))
    m = run_headless_match(config, slots, gd, max_ticks=120, tolerate_unimplemented=False)
    towers = m.observe(0).my_board.towers
    assert towers and towers[0].type_name == "Bloonchipper"
    return towers[0].x, towers[0].y


def test_scripted_player_places_on_the_book_spot_behind_the_flag(gd):
    spot = side_spots(load_book(), "park", "left")["Bloonchipper"][0]
    # on in meta since the 0.625 range scale (strategy2, 2026-10-16): beat the SpotPlanner meta in the harness
    assert load_strategy("meta").opening_book is True
    on = _first_chipper(gd, True)
    assert math.hypot(on[0] - spot[0], on[1] - spot[1]) < 1e-3
    off = _first_chipper(gd, False)
    assert math.hypot(off[0] - spot[0], off[1] - spot[1]) > 1e-3 or off == on
