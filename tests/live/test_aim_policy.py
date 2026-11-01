"""[dec-aim] ``bloonsim.live.aim.AimPolicy``: the live game's SetAimPoint for the bot's own manual-mode towers, the
same point as the engine's hand-aim stand-in (``engine.weapons.auto_aim_point``), sent only when it moved > 8 px."""

from __future__ import annotations

import pytest

from bloonsim.match import actions as A

pytestmark = pytest.mark.needs_game_data

SPOT = (174.0, 14.0)


def _match(gd, towers, bloons=()):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    lo = Loadout(("DartlingGun", "DartMonkey", "GlueGunner"))
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=1, core="py")
    sc = Scenario(config=cfg, round=1, time_into_round=0.0,
                  players=(PlayerSpec(cash=0, income=0, lives=200, towers=towers),
                           PlayerSpec(cash=0, income=0, lives=200)),
                  bloons=(tuple(bloons), ()), natural_waves="none")
    return Match.from_state(build_state(sc, gd), gd)


def _route(gd, m):
    from bloonsim.engine import paths

    s = m.state.sides[0]
    rs = paths.side_routes(gd, s.map_name, s.map_side, m.state.config.unknowns.link_flag_underground_bit)
    k = sorted(rs)[0]
    return k, rs[k]


def test_aim_policy_points_at_the_first_bloon_and_sends_only_moves(gd):
    from bloonsim.engine import towers as ET
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.weapons import auto_aim_point
    from bloonsim.live.aim import AimPolicy
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    m0 = _match(gd, (TowerSpec("DartlingGun", *SPOT),))
    key, r = _route(gd, m0)
    d0, d1 = 0.3 * r.length, 0.6 * r.length
    m = _match(gd, (TowerSpec("DartlingGun", *SPOT), TowerSpec("DartMonkey", 60.0, 60.0)),
               bloons=(BloonSpec("Red", key, d0), BloonSpec("Red", key, d1)))
    pol = AimPolicy(gd, "park")
    obs = m.observe(0)
    out = pol(obs)
    dart = next(t for t in obs.my_board.towers if t.type_name == "DartlingGun")
    assert len(out) == 1 and isinstance(out[0], A.SetAimPoint) and out[0].tower_id == dart.id  # not the Dart Monkey
    x1, y1 = r.position_at(d1)  # the bloon further along (Dartling range 625 covers the field)
    assert (out[0].x, out[0].y) == pytest.approx((x1, y1), abs=1e-4)
    # the engine rule gives the same point on the same state
    ms = m.state
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    t = ms.sides[0].towers[dart.id]
    sp = ET.spec(gd, t, ET.ctx_policy(ctx)).weapons[0]
    assert auto_aim_point(ms.sides[0], gd, ctx, t, sp) == pytest.approx((out[0].x, out[0].y), abs=1e-4)
    # same observation again: the point did not move -> nothing (at most once per decision per tower)
    assert pol(obs) == []
    # the target moves on: a new SetAimPoint once it moved more than 8 px
    for _ in range(200):
        m.step(1)
        o = m.observe(0)
        b = next((b for b in o.my_board.bloons if b.distance > d1), None)
        if b is None or ((b.x - x1) ** 2 + (b.y - y1) ** 2) > 8.5 ** 2:
            break
    out2 = pol(o)
    assert len(out2) == 1 and out2[0].tower_id == dart.id


def test_aim_policy_falls_back_to_the_track_point(gd):
    from bloonsim.engine import paths
    from bloonsim.engine.weapons import furthest_track_point
    from bloonsim.live.aim import AimPolicy
    from bloonsim.match.scenario import TowerSpec

    m = _match(gd, (TowerSpec("DartlingGun", *SPOT),))
    pol = AimPolicy(gd, "park")
    out = pol(m.observe(0))
    s = m.state.sides[0]
    rs = paths.side_routes(gd, s.map_name, s.map_side, m.state.config.unknowns.link_flag_underground_bit)
    want = furthest_track_point(rs, SPOT[0], SPOT[1], 625.0)
    assert len(out) == 1 and (out[0].x, out[0].y) == want
