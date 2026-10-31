"""The pro spot book (``maps_ai/probook.py``, ``book.py build --pro``; branch ``pro-book``, brief B2 of
``docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`` section 2):

* the placements table is read through one adapter (the two Arena groups pooled); every row of the room-filtered
  pro tables enters by default, the optional rank filter drops rank 150 and unranked rows; the type ordinal of each
  row comes from the player's build order;
* on the synthetic table (two matches, one tower type, both sides, one winner) the cluster centres, order,
  targeting, weights, tiers and kept support are the hand-computed ones; the default threshold (support 2, two
  matches) makes none of them pro and the book is the base book;
* a cluster with data on one side only is mirrored to the other side through route-relative coordinates, within
  2 px of the hand-computed point on a synthetic two-segment route (reflected side: the offset flips; translated
  side: it does not);
* a base spot overlapping a pro spot is dropped; the scorer (a stub, no engine forks) orders two clusters whose
  supports are within 25 %, picks a mirrored spot's best neighbour and gives it the targeting mode; transfers
  to a map without data only with the scorer;
* on the 34 real Default-rules placements of section 1.2 (park, mine; ranks stamped for this plumbing test only)
  the book built against ``book_sim.json`` passes ``validate_book`` with 0 problems and the bot's loadout towers
  resolve on every side.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.maps_ai import probook as PB

CHIP = "Bloonchipper"
LEFT_ROUTE = [(20.0, 40.0), (20.0, 280.0), (220.0, 280.0)]
RIGHT_MIRRORED = [(220.0, 40.0), (220.0, 280.0), (20.0, 280.0)]  # the left side reflected in x


class StubGeometry:
    """Circles of radius ``r`` inside the 240 x 320 side; no mask; routes from polylines."""

    fingerprint = "stub"

    def __init__(self, routes, radius=8.0):
        self._routes = {k: [PB.polyline_route(v)] for k, v in routes.items()}
        self.r = radius

    def radius(self, tower):
        return self.r

    def routes(self, map_name, side):
        return self._routes[(map_name, side)]

    def allows(self, map_name, side, tower, x, y):
        return self.r <= x < 240 - self.r and self.r <= y < 320 - self.r

    def fits(self, map_name, side, tower, x, y, standing):
        return self.allows(map_name, side, tower, x, y) and all(
            math.hypot(x - p[0], y - p[1]) >= 2 * self.r for _, p in standing)


def _geo(maps=("synth",), right=RIGHT_MIRRORED):
    routes = {}
    for m in maps:
        routes[(m, "left")] = LEFT_ROUTE
        routes[(m, "right")] = right
    return StubGeometry(routes)


def _r(match, slot, side, ordinal, x, y, r, w, *, rank=10, tiers=(2, 0), modes=(), kept=True, sold=None):
    return {"match_id": match, "slot": slot, "map": "synth", "side": side, "tower": CHIP, "ordinal": ordinal,
            "x": x, "y": y, "r": r, "dt": 100, "rank": rank, "weight": w, "kept": kept, "sold_round": sold,
            "final_tiers": list(tiers), "targeting_modes": list(modes), "stage_tiers_by_round": {}}


#: m1 has a winner (slot 0: 1.0, slot 1: 0.25), m2 none (0.5 / 0.5); m3 / m4: a rank-150 and an unranked player
TABLE = [
    _r("m1", 0, "left", 0, 100.0, 100.0, 1, 1.0),
    _r("m1", 0, "left", 3, 40.0, 200.0, 5, 1.0, tiers=(0, 2), modes=("Close", "Strong")),
    _r("m2", 0, "left", 1, 106.0, 106.0, 2, 0.5),
    _r("m2", 0, "left", 4, 46.0, 206.0, 6, 0.5, tiers=(1, 0), modes=("Close",), kept=False, sold=9),
    _r("m1", 1, "right", 0, 150.0, 60.0, 1, 0.25),
    _r("m2", 1, "right", 0, 152.0, 62.0, 2, 0.5),
    _r("m3", 0, "left", 0, 100.0, 100.0, 1, 1.0, rank=150),
    _r("m4", 0, "left", 0, 40.0, 200.0, 1, 1.0, rank=None),
]
BASE = {"version": 1, "fingerprint": "base", "strategy": "meta", "params": {}, "priority": "horizon", "refs": [],
        "maps": {"synth": {"left": {CHIP: [[200.0, 40.0], [104.0, 100.0]]}, "right": {CHIP: [[40.0, 40.0]]}},
                 "other": {"left": {CHIP: [[60.0, 60.0]]}, "right": {CHIP: [[60.0, 60.0]]}}}}


def test_adapter_rank_filter_and_type_ordinal():
    rows = PB.placement_rows(TABLE)
    assert len(rows) == 8
    assert PB.pro_rows(rows) == rows  # [pro-rooms] default: the pro tables are room-filtered, every row enters
    top = PB.pro_rows(rows, 100)
    assert {p.match_id for p in top} == {"m1", "m2"} and len(top) == 6
    assert len(PB.pro_rows(rows, 200)) == 7  # rank 150 enters a top-200 filter; the unranked row never does
    k = {(p.match_id, p.slot, p.ordinal): p.type_k for p in rows}
    assert k[("m1", 0, 0)] == 0 and k[("m1", 0, 3)] == 1 and k[("m2", 0, 1)] == 0 and k[("m2", 0, 4)] == 1
    # the tables.json shape (groups -> placements) and the group column
    tables = {"groups": {"Arena/Default": {"placements": TABLE}, "Arena/Speed_Bananza": {"placements": TABLE[:1]}}}
    assert len(PB.placement_rows(tables)) == 8 and len(PB.placement_rows(tables, "Arena/Speed_Bananza")) == 1
    assert PB.placement_rows([dict(TABLE[0], group="Arena/Speed_Bananza")]) == []
    # the default pools both Arena groups (a comma list, or a list)
    boosts = [dict(r, match_id=r["match_id"] + "b") for r in TABLE[:2]]
    tables["groups"]["Arena/FreePowerups_BoostsOnly"] = {"placements": boosts}
    assert len(PB.placement_rows(tables)) == 10
    assert len(PB.placement_rows(tables, "Arena/Default")) == 8
    assert len(PB.placement_rows(tables, ["Arena/FreePowerups_BoostsOnly", "Arena/Speed_Bananza"])) == 3
    assert len(PB.placement_rows([dict(TABLE[0], group="Arena/FreePowerups_BoostsOnly")])) == 1
    # a row without a weight column takes it from the result
    raw = {k: v for k, v in TABLE[0].items() if k != "weight"}
    assert PB._row(dict(raw, won=True)).weight == 1.0 and PB._row(dict(raw, won=False)).weight == 0.25
    assert PB._row(raw).weight == 0.5


def test_synthetic_clusters_are_the_hand_computed_ones():
    geo = _geo()
    cl = PB.clusters_of(geo, PB.pro_rows(PB.placement_rows(TABLE), 100))
    left = sorted(cl[("synth", "left", CHIP)], key=lambda c: c["order_rank"])
    assert len(left) == 2 and len(cl[("synth", "right", CHIP)]) == 1
    a, b = left
    # A: (100, 100) w 1.0 + (106, 106) w 0.5 -> (102, 102); B: (40, 200) w 1.0 + (46, 206) w 0.5 -> (42, 202)
    assert a["mean"] == [102.0, 102.0] and (a["x"], a["y"]) == (102.0, 102.0)
    assert b["mean"] == [42.0, 202.0] and (b["x"], b["y"]) == (42.0, 202.0)
    assert a["support"] == b["support"] == 1.5 and a["n"] == b["n"] == 2 and a["matches"] == b["matches"] == 2
    assert a["order_rank"] == 0.0 and b["order_rank"] == 1.0
    assert a["rounds"] == {"p25": 1.25, "p50": 1.5, "p75": 1.75}
    assert a["targeting"] is None and b["targeting"] == "Strong"  # last modes: Strong (1.0) beats Close (0.5)
    assert a["tiers"] == [2, 0] and b["tiers"] == [0, 2]
    assert a["kept"] == 1.5 and b["kept"] == 1.0  # the sold tower counts 0 for kept
    # route-relative: 82 px off the first segment (right of a downward heading = negative), f = 62 / 440
    assert a["route"] == "sent" and a["f"] == pytest.approx(62.0 / 440.0, abs=1e-6) and a["d"] == pytest.approx(-82.0)
    (r,) = cl[("synth", "right", CHIP)]
    assert r["mean"] == [pytest.approx(113.5 / 0.75, abs=1e-4), pytest.approx(46.0 / 0.75, abs=1e-4)]
    assert r["support"] == 0.75 and not PB.is_pro(r, 1.0, 2)


def test_book_order_mirror_and_fallbacks_without_scorer():
    geo = _geo()
    book = PB.build_pro_book(TABLE, BASE, geo, min_support=1.0, rank_max=100)
    m = book["maps"]["synth"]
    # left: the two pro clusters by order_rank, then the base spot that does not overlap them ((104, 100) dropped)
    assert m["left"][CHIP] == [[102.0, 102.0], [42.0, 202.0], [200.0, 40.0]]
    # right: no pro cluster -> the left clusters mirrored (the right side is the left reflected: d flips)
    (ax, ay), (bx, by) = m["right"][CHIP][0], m["right"][CHIP][1]
    assert math.hypot(ax - 138.0, ay - 102.0) <= 2.0 and math.hypot(bx - 198.0, by - 202.0) <= 2.0
    assert m["right"][CHIP][2] == [40.0, 40.0]
    pro = book["pro"]
    srcs = [c["side_source"] for c in pro["clusters"]["synth"]["right"][CHIP]]
    assert srcs == ["mirror", "mirror", "book"]
    assert [c["side_source"] for c in pro["clusters"]["synth"]["left"][CHIP]] == ["data", "data", "book"]
    assert [c["k"] for c in pro["clusters"]["synth"]["left"][CHIP]] == [0, 1, 2]
    assert [d["x"] for d in pro["dropped"]["synth"]["left"]] == [104.0]
    assert pro["candidates"]["synth"]["right"][CHIP][0]["support"] == 0.75
    assert pro["dataset"]["matches"] == 2 and pro["dataset"]["rows"] == 6 and pro["rank_max"] == 100
    assert pro["dataset"]["groups"] == ["Arena/Default", "Arena/FreePowerups_BoostsOnly"] and pro["pro_rooms"] is None
    assert pro["weights"] == {"winner": 1.0, "loser": 0.25, "unknown": 0.5} and pro["maps"] == ["synth"]
    # targeting picks in assign_targeting's shape: the data mode, carried over by the mirror
    from bloonsim.maps_ai.book import assign_targeting, side_spots

    build = [{"kind": "place", "ref": f"chip{i}", "tower": CHIP} for i in range(3)]
    assert assign_targeting(book, "synth", "left", build) == {"chip1": "Strong"}
    assert assign_targeting(book, "synth", "right", build) == {"chip1": "Strong"}
    assert side_spots(book, "other", "left") == {CHIP: [(60.0, 60.0)]}  # maps without data keep the base
    assert book["strategy"] == "pro" and book["fingerprint"] == "stub"
    assert BASE["maps"]["synth"]["left"][CHIP] == [[200.0, 40.0], [104.0, 100.0]]  # the base is not mutated
    # the default threshold (support >= 2 in >= 2 matches): nothing is pro, the book is the base book's spots
    plain = PB.build_pro_book(TABLE, BASE, geo, rank_max=100)
    assert plain["maps"]["synth"]["left"][CHIP] == [[200.0, 40.0], [104.0, 100.0]]
    assert plain["maps"]["synth"]["right"][CHIP] == [[40.0, 40.0]]
    # [pro-rooms] the default (no rank gate) takes every row: m3 / m4 enter, so the left clusters reach support 2
    # in 3 matches and are pro at the default threshold; the room-filtered tables' pro_rooms is recorded
    every = PB.build_pro_book({"pro_rooms": "zomg", "groups": {"Arena/Default": {"placements": TABLE}}}, BASE, geo)
    assert every["pro"]["dataset"]["rows"] == 8 and every["pro"]["dataset"]["matches"] == 4
    assert every["pro"]["rank_max"] is None and every["pro"]["pro_rooms"] == "zomg"
    # means (101.2, 101.2) / (41.2, 201.2) snapped to the 2 px grid; support 2.5 each from 3 matches
    assert every["maps"]["synth"]["left"][CHIP][:2] == [[102.0, 102.0], [42.0, 202.0]]
    left = every["pro"]["clusters"]["synth"]["left"][CHIP]
    assert [(c["side_source"], c["support"], c["matches"]) for c in left[:2]] == [("data", 2.5, 3), ("data", 2.5, 3)]


def test_mirror_point_translated_side_keeps_the_offset():
    shifted = [(x + 10.0, y) for x, y in LEFT_ROUTE]  # the same shape moved 10 px: no reflection
    geo = StubGeometry({("s", "left"): LEFT_ROUTE, ("s", "right"): shifted})
    rc = PB.route_coords(geo.routes("s", "left"), 102.0, 102.0)
    p = PB.mirror_point(geo, "s", "left", "s", "right", rc)
    assert math.hypot(p[0] - 112.0, p[1] - 102.0) <= 1e-3
    geo2 = _geo(("s",))
    p2 = PB.mirror_point(geo2, "s", "left", "s", "right", rc)
    assert math.hypot(p2[0] - 138.0, p2[1] - 102.0) <= 1e-3
    # on the second segment: 30 px above y = 280 at x = 120 -> the reflected point (120, 250)
    rc2 = PB.route_coords(geo2.routes("s", "left"), 120.0, 250.0)
    assert rc2["f"] == pytest.approx((240.0 + 100.0) / 440.0, abs=1e-6) and rc2["d"] == pytest.approx(-30.0)
    p3 = PB.mirror_point(geo2, "s", "left", "s", "right", rc2)
    assert math.hypot(p3[0] - 120.0, p3[1] - 250.0) <= 1e-3


def test_scorer_breaks_ties_scores_mirrors_and_transfers():
    calls = []

    def scorer(map_name, side, tower, spots, standing):  # stub: lower on the screen is better; mode Close
        calls.append((map_name, side, tuple(spots)))
        return [(float(y), "Close") for _, y in spots]

    geo = _geo(("synth", "other"))
    book = PB.build_pro_book(TABLE, BASE, geo, min_support=1.0, scorer=scorer, maps=["synth", "other"], rank_max=100)
    m = book["maps"]["synth"]
    # supports 1.5 / 1.5 are within 25 %: the scorer orders them (B at y 202 first)
    assert m["left"][CHIP][:2] == [[42.0, 202.0], [102.0, 102.0]]
    left = book["pro"]["clusters"]["synth"]["left"][CHIP]
    assert left[0]["sim_score"] == 202.0 and left[1]["sim_score"] == 102.0
    # mirrored spots: the best of the snapped centre and its 8 px neighbours (y + 8), the scorer's mode
    right = book["pro"]["clusters"]["synth"]["right"][CHIP]
    assert [c["side_source"] for c in right] == ["mirror", "mirror", "book"]
    assert {(c["x"], c["y"]) for c in right[:2]} == {(190.0, 210.0), (130.0, 110.0)}
    assert all(c["targeting"] == "Close" for c in right[:2])
    # a map without data takes the best-supported map's clusters, re-scored there
    other = book["pro"]["clusters"]["other"]["left"][CHIP]
    assert [c["side_source"] for c in other][:2] == ["transfer:synth", "transfer:synth"]
    assert other[-1]["side_source"] == "book"
    assert calls and all(len(c[2]) >= 1 for c in calls)
    # without the scorer there is no transfer: the base book only
    plain = PB.build_pro_book(TABLE, BASE, geo, min_support=1.0, maps=["synth", "other"], rank_max=100)
    assert plain["maps"]["other"]["left"][CHIP] == [[60.0, 60.0]]


# ------------------------------------------------------------------------------------------------------------------
# the 34 real Default-rules placements of section 1.2 (traces mine / park; no winner: weight 0.5). The players are
# unranked in the traces; rank 1 is stamped here only so that the plumbing runs through the top-100 filter.
# ------------------------------------------------------------------------------------------------------------------

def _real(match, slot, side, rows):
    out = []
    for i, (r, tower, x, y, tiers, sold, modes) in enumerate(rows):
        out.append({"match_id": match, "slot": slot, "map": match, "side": side, "tower": tower, "ordinal": i,
                    "x": x, "y": y, "r": r, "dt": 0, "rank": 1, "weight": 0.5, "kept": not sold,
                    "sold_round": None, "final_tiers": tiers, "targeting_modes": modes})
    return out


REAL_34 = (
    _real("mine", 0, "left", [
        (1, "MonkeyApprentice", 66.2, 202.2, [2, 4], False, []), (2, "BananaFarm", 20.0, 299.1, [2, 0], False, []),
        (7, "GlueGunner", 83.6, 168.1, [2, 2], False, []), (9, "HeliPilot", 199.5, 298.2, [2, 2], False, []),
        (12, "BananaFarm", 60.1, 299.9, None, True, []), (13, "BananaFarm", 100.6, 299.6, None, True, [])])
    + _real("mine", 1, "right", [
        (1, "NinjaMonkey", 111.5, 118.9, [3, 1], False, []), (8, "GlueGunner", 149.8, 159.0, None, True, []),
        (10, "TackTower", 193.2, 112.7, None, True, []), (14, "MortarTower", 108.2, 255.6, None, True, []),
        (18, "TackTower", 176.9, 99.2, [0, 4], False, [])])
    + _real("park", 0, "left", [
        (1, "BananaFarm", 213.1, 235.4, None, True, []), (1, "NinjaMonkey", 124.9, 194.4, [4, 2], False, []),
        (5, "MonkeyFarmer", 162.8, 232.3, None, True, []), (5, "BananaFarm", 206.3, 279.6, None, True, []),
        (8, "BoomerangThrower", 116.9, 168.9, [4, 2], False, []), (8, "BananaFarm", 160.0, 285.5, None, True, []),
        (9, "MonkeyFarmer", 166.9, 232.8, None, False, []), (11, "BananaFarm", 77.5, 192.7, [2, 4], False, []),
        (17, "BananaFarm", 210.9, 236.0, [2, 0], False, [])])
    + _real("park", 1, "right", [
        (0, "MonkeyFarmer", 73.9, 83.0, None, False, []), (1, "BananaFarm", 28.7, 75.5, None, True, []),
        (2, "DartlingGun", 22.7, 220.2, [2, 1], False, []), (5, "BananaFarm", 85.0, 37.1, None, True, []),
        (6, "DartlingGun", 15.2, 248.1, [2, 1], False, []), (8, "BananaFarm", 22.8, 21.9, None, True, []),
        (9, "BananaFarm", 106.4, 143.3, [2, 4], False, []), (10, "GlueGunner", 93.4, 82.5, [2, 3], False, ["Strong"]),
        (12, "DartlingGun", 55.6, 305.8, None, True, []),
        (14, "GlueGunner", 106.7, 256.1, [2, 2], False, ["Strong", "Close", "Strong"]),
        (14, "DartlingGun", 136.3, 12.5, [2, 1], False, []), (17, "BananaFarm", 28.8, 77.4, [2, 4], False, []),
        (19, "BananaFarm", 20.3, 32.3, None, False, []), (19, "DartlingGun", 13.6, 273.3, None, False, [])])
)


@pytest.mark.needs_game_data
def test_real_34_placements_book_validates(gd):
    from bloonsim.maps_ai.book import BOOK_SIM_PATH, load_book, side_spots, validate_book

    assert len(REAL_34) == 34
    base = load_book(BOOK_SIM_PATH)
    book = PB.build_pro_book(REAL_34, base, PB.GameGeometry(gd), min_support=0.0, min_matches=1)
    assert book["pro"]["maps"] == ["mine", "park"]
    assert validate_book(gd, book) == []
    for m in ("mine", "park"):
        for side in ("left", "right"):
            spots = side_spots(book, m, side)
            for t in ("Bloonchipper", "MonkeyApprentice", "BananaFarm"):  # the bot's loadout always resolves
                assert spots.get(t), (m, side, t)
            srcs = {c["side_source"] for cs in book["pro"]["clusters"][m][side].values() for c in cs}
            assert "data" in srcs and "mirror" in srcs, (m, side, srcs)
    # the recorded Monkey Apprentice of mine left is that side's first apprentice spot (within the 2 px snap)
    ax, ay = side_spots(book, "mine", "left")["MonkeyApprentice"][0]
    assert math.hypot(ax - 66.2, ay - 202.2) <= 2.0
    # the Glue Gunner targeting of park right comes from the data
    glue = [c for c in book["pro"]["clusters"]["park"]["right"]["GlueGunner"] if c["side_source"] == "data"]
    assert glue and all(c["targeting"] == "Strong" for c in glue)
    # the base book's other maps are untouched
    assert book["maps"]["the_rift"] == base["maps"]["the_rift"]
