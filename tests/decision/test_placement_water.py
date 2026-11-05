"""[dec-placement-water] Tower placement types and the client's ghost refusals (E10 match 5, ying_yang).

Match 5 (``game_data/live_sessions/e10_match5``): 13 PlaceTower refused by the client's placement ghost; the owner
saw "the bot kept trying to place towers in the water". Pinned here:

* the sim's mask test knows each tower's placement type (TowerDef CanBePlacedInWater / OnLand): the water-only
  MonkeySub is only ever chosen on water (every footprint pixel WATER), the land towers never on a water pixel;
  a map without water gives no MonkeySub spot (skipped). Match 5's refused Sub spots are water, its refused
  Chipper / Ace spots land (the decision did not pick water for a land tower);
* a ghost refusal bans the spot and its footprint neighbourhood (one footprint diameter, at least ``spot_px``) for
  that tower this match, so the next candidate is well away (match 5 retried 16 px away), and ``ghost_ban`` ghost
  refusals of one tower make it unplaceable for ``ban_decisions`` decisions.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.match.actions import PlaceTower

pytestmark = pytest.mark.needs_game_data

MAP = "ying_yang"
TOWERS = ("BananaFarm", "Bloonchipper", "MonkeyAce", "MonkeySub")
#: match 5's ghost refusals (decided spots, our side = left)
SUB_REFUSED = ((158, 74), (174, 98), (182, 58), (194, 54), (190, 82))
LAND_REFUSED = (("MonkeyAce", 58, 146), ("MonkeyAce", 74, 146), ("Bloonchipper", 74, 86), ("Bloonchipper", 74, 102),
                ("Bloonchipper", 62, 98), ("Bloonchipper", 126, 106), ("Bloonchipper", 142, 114),
                ("Bloonchipper", 154, 122))
GHOST = ("ui: place {t} at {x:.1f},{y:.1f}: the client's placement ghost is red at game {gx:.1f},{y:.1f} (track / "
         "mask / another tower / cash): not clicked, Escape pressed")


def _geom(gd, map_name=MAP, side="left"):
    from bloonsim.players.scripted import FieldGeometry

    return FieldGeometry.from_game_data(gd, map_name, side, TOWERS)


def _pixels(gd, tower, x, y, map_name=MAP, side="left"):
    from bloonsim.data import mask as M
    from bloonsim.players.scripted import footprint_for

    fp = footprint_for(gd, tower)
    mk = gd.map(map_name).sides[side].mask
    sh = M.footprint_shape(fp, x, y)
    return M._circle_region(mk, x, y, sh[1]) if sh[0] == "circle" else M._rect_region(mk, *sh[1:])


def test_placement_types_from_the_game_data(gd):
    from bloonsim.players.scripted import footprint_for

    sub = footprint_for(gd, "MonkeySub")
    assert sub.in_water and not sub.on_land, "the Sub is water-only"
    for t in ("BananaFarm", "Bloonchipper", "MonkeyAce"):
        fp = footprint_for(gd, t)
        assert fp.on_land and not fp.in_water, t


def test_water_tower_only_on_water_land_towers_never(gd):
    """Every candidate the SpotPlanner deems valid for the Sub on ying_yang is all-water, every land tower's has no
    water pixel; its choices follow (the Sub's coverage pick is water); match 5's spots: Sub water, the rest land."""
    from bloonsim.players.scripted import SpotPlanner

    planner = SpotPlanner(_geom(gd), margin=8.0)
    valid = planner.valid("MonkeySub")
    assert valid.any(), "ying_yang has water"
    for i in np.nonzero(valid)[0]:
        v = _pixels(gd, "MonkeySub", *planner.cand[i])
        assert v is not None and bool(np.all(v & 4)), planner.cand[i]
    for t in ("BananaFarm", "Bloonchipper", "MonkeyAce"):
        for i in np.nonzero(planner.valid(t))[0]:
            v = _pixels(gd, t, *planner.cand[i])
            assert v is not None and not bool(np.any(v & 4)), (t, planner.cand[i])
    p = planner.choose("MonkeySub", "coverage", 120.0)
    assert p is not None and bool(np.all(_pixels(gd, "MonkeySub", *p) & 4)), p
    for x, y in SUB_REFUSED:
        assert bool(np.all(_pixels(gd, "MonkeySub", x, y) & 4)), (x, y)
    for t, x, y in LAND_REFUSED:
        v = _pixels(gd, t, x, y)
        assert not bool(np.any(v & 7)), (t, x, y)  # no water, no block, no path under the footprint


def test_a_map_without_water_gives_no_sub_spot(gd):
    """A water tower on a map with no water in our side's mask: no candidate, so the step / fix is skipped."""
    from bloonsim.players.scripted import SpotPlanner

    for name in ["concrete_alley"] + [row[0] for row in gd.map_list]:
        try:
            mk = gd.map(name).sides["left"].mask
        except Exception:  # noqa: BLE001 - not in this data version
            continue
        if bool(np.any(mk.px & 4)):
            continue
        planner = SpotPlanner(_geom(gd, name), margin=8.0)
        assert not planner.valid("MonkeySub").any()
        assert planner.choose("MonkeySub", "coverage", 120.0) is None
        return
    pytest.skip("no water-free map among the candidates")


def _memory(gd):
    from bloonsim.decision.player import EnactMemory

    m = EnactMemory()
    m.live = True
    m.footprints = dict(_geom(gd).footprints)
    return m


def _ghost(m, t, x, y, tick=100):
    a = PlaceTower(t, float(x), float(y))
    m.record(SimpleNamespace(action=a, status="failed", detail={},
                             reason=GHOST.format(t=t, x=x, y=y, gx=x + 16.0)), tick)
    return a


def test_ghost_refusal_bans_the_footprint_neighbourhood(gd):
    """Match 5: Chipper refused at (74,86), retried at (74,102) (16 px); Ace refused at (58,146), retried at (74,146)
    (16 px). After one ghost refusal neither retry is legal for that tower; a verify failure keeps spot_px."""
    m = _memory(gd)
    _ghost(m, "Bloonchipper", 74, 86)
    assert m.ghost_radius("Bloonchipper") == pytest.approx(16.0)
    assert m.near_failed("Bloonchipper", (74, 102)) and m.near_failed("Bloonchipper", (84, 96))
    assert not m.near_failed("Bloonchipper", (74, 110))
    assert not m.near_failed("BananaFarm", (74, 86)), "per tower type"
    _ghost(m, "MonkeyAce", 58, 146)
    assert m.ghost_radius("MonkeyAce") == pytest.approx(41.0)
    assert m.near_failed("MonkeyAce", (74, 146))
    assert "ghost refusal 1" in "\n".join(m.log)
    a = PlaceTower("BananaFarm", 100.0, 200.0)
    m.record(SimpleNamespace(action=a, status="failed", detail={}, reason="verify failed: tower_placed"), 120)
    assert m.near_failed("BananaFarm", (100.0, 211.0)) and not m.near_failed("BananaFarm", (100.0, 213.0))


def test_two_ghost_refusals_make_the_tower_unplaceable(gd):
    m = _memory(gd)
    _ghost(m, "MonkeySub", 158, 74)
    assert not m.banned_now("MonkeySub") and m.near_failed("MonkeySub", (170, 78))
    _ghost(m, "MonkeySub", 190, 82)
    assert m.banned_now("MonkeySub"), m.summary()
    assert "MonkeySub unplaceable until decision" in "\n".join(m.log)


def test_live_player_moves_well_away_after_ghost_refusals(gd):
    """The live player on ying_yang (match 5's loadout, the Sub from the lottery): every placement is refused by the
    ghost; each next placement of a tower is outside the refused neighbourhoods of that tower, a Sub is only on
    water, and no tower is tried a third time after its second ghost refusal (banned)."""
    from tests.decision.test_enact_reactions import Driver, _match, _places

    d = Driver(gd, _match(gd, towers=TOWERS, map_name=MAP, cash=3000.0, rnd=6), place_streak=99, ban_decisions=200)
    try:
        def ghost(a):
            if isinstance(a, PlaceTower):
                return ("failed", GHOST.format(t=a.tower, x=a.x, y=a.y, gx=a.x + 16.0))
            return "ok"

        seen: dict[str, list] = {}
        for _ in range(16):
            for a in _places(d.step(ghost)):
                prev = seen.setdefault(a.tower, [])
                r = d.p.enact.ghost_radius(a.tower)
                assert all(math.hypot(a.x - x, a.y - y) > r for x, y in prev), (a, prev, r)
                assert len(prev) < 2, (a, prev)
                if a.tower == "MonkeySub":
                    assert bool(np.all(_pixels(gd, "MonkeySub", a.x, a.y) & 4)), a
                else:
                    assert not bool(np.any(_pixels(gd, a.tower, a.x, a.y) & 4)), a
                prev.append((a.x, a.y))
        assert seen, d.history
    finally:
        d.close()
