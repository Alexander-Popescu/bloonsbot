"""[pro-spots-side] A pro line's recorded spot on the other map side (``ScriptedPlayer._sided_position``).

E10 match 17 (``game_data/live_sessions/e10_match17_ceramic``, cards, slot 0 = the LEFT side): the line
``plans/pro/cards/BananaFarm+Bloonchipper+MonkeyAce.json`` carries the medoid's spots with ``position_side`` "right"
(Farm (216.54, 298.42), Chipper (110.01, 90.11), Ace (108.38, 223.1)); the left player dropped all three and took the
SpotPlanner's coverage maximum (act.jsonl: Farm (22, 26) t770, Chipper (146, 114) t4070, Ace (100.5, 130) t5942).
The other side's spot now goes through ``side_transform`` (default: the pro book's route-relative mirror) when the
mirrored point is placeable; else the automatic choice as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.players import scripted as S

FARM = (216.54, 298.42)


def _player(side: str, allows=lambda t, x, y: True, transform=None) -> S.ScriptedPlayer:
    geom = S.FieldGeometry(routes=(), allows=allows, footprints={}, overlaps=lambda *a: False,
                           on_path=lambda x, y: False)
    k = S.GameKnowledge(tower_cost={}, upgrade_prices={}, tower_range={}, send_occupancy_s={}, bloon_rbe={},
                        geometry=geom)
    p = S.ScriptedPlayer(knowledge=k)
    p.info = SimpleNamespace(my_map_side=side, map_name="cards")
    p.side_transform = transform
    return p


def _step(side: str = "right", pos=FARM) -> S.BuildStep:
    return S.BuildStep(kind="place", tower="BananaFarm", ref="farm1", position=pos, position_side=side)


def _point_mirror(m, src, dst, p):
    return (240.0 - p[0], 320.0 - p[1])


def test_other_side_record_is_transformed_when_legal():
    calls = []

    def tf(m, src, dst, p):
        calls.append((m, src, dst, p))
        return _point_mirror(m, src, dst, p)

    pl = _player("left", transform=tf)
    got = pl._sided_position(_step(), [])
    assert got == pytest.approx((23.46, 21.58))
    assert pl._sided_position(_step(), []) == got
    assert calls == [("cards", "right", "left", FARM)]  # cached per step
    notes = [n for n in pl.log if n.startswith("pro spot BananaFarm")]
    assert notes == ["pro spot BananaFarm (216.5, 298.4) from the right record, mirrored to (23.5, 21.6) on the left side"]


def test_same_side_record_is_used_as_is():
    pl = _player("right", transform=lambda *a: pytest.fail("no transform on the record's side"))
    assert pl._sided_position(_step(), []) == FARM
    assert pl.log[-1] == "pro spot BananaFarm (216.5, 298.4) from the right record, used as-is"


def test_illegal_transformed_point_falls_back():
    pl = _player("left", allows=lambda t, x, y: x > 100, transform=_point_mirror)
    assert pl._sided_position(_step(), []) is None
    assert "not placeable on the left side, automatic choice" in pl.log[-1]


def test_no_transform_and_blacklist_fall_back():
    assert _player("left", transform=None)._sided_position(_step(), []) is None
    assert _player("left", transform=lambda *a: None)._sided_position(_step(), []) is None
    pl = _player("left", transform=_point_mirror)
    assert pl._sided_position(_step(), [(23.0, 22.0)]) is None  # the engine refused it once


def test_route_mirror_of_the_m17_spots_is_placeable_on_the_left():
    """The default transform on the real cards geometry: every recorded right-side spot lands on a left-side legal
    point (the Farm near the left side's own pro data cluster (22, 26), book_pro.json)."""
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    tf = S.route_side_transform(gd)
    geom = S.FieldGeometry.from_game_data(gd, "cards", "left", ("BananaFarm", "Bloonchipper", "MonkeyAce"))
    for tower, p in (("BananaFarm", FARM), ("Bloonchipper", (110.01, 90.11)), ("MonkeyAce", (108.38, 223.1))):
        q = tf("cards", "right", "left", p)
        assert q is not None and geom.allows(tower, q[0], q[1]), (tower, q)
    q = tf("cards", "right", "left", FARM)
    assert abs(q[0] - 22.0) < 20 and abs(q[1] - 26.0) < 20
