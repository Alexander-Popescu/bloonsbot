"""[dec-aim] ``bloonsim.live.aim.AimPolicy``: the live game's SetAimPoint for the bot's own manual-mode towers, the
same point as the engine's hand-aim stand-in (``engine.weapons.auto_aim_point``), sent only when it moved > 8 px.
[live-aim-act] one shared point for every Dartling (the client's hover point), clamped to the map, none while a
Heli follows the pointer."""

from __future__ import annotations

import pytest

from bloonsim.match import actions as A

pytestmark = pytest.mark.needs_game_data

SPOT = (174.0, 14.0)


def _match(gd, towers, bloons=(), loadout=("DartlingGun", "DartMonkey", "GlueGunner")):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    lo = Loadout(tuple(loadout))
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
    from bloonsim.live.aim import AimPolicy, clamp_to_map
    from bloonsim.match.scenario import TowerSpec

    m = _match(gd, (TowerSpec("DartlingGun", *SPOT),))
    pol = AimPolicy(gd, "park")
    out = pol(m.observe(0))
    s = m.state.sides[0]
    rs = paths.side_routes(gd, s.map_name, s.map_side, m.state.config.unknowns.link_flag_underground_bit)
    want = furthest_track_point(rs, SPOT[0], SPOT[1], 625.0)
    # [live-aim-act] the track's exit vertex lies below the map (y 368): clamped into the map rect (the client
    # ignores a pointer outside the map)
    assert want[1] > 320.0
    assert len(out) == 1 and (out[0].x, out[0].y) == clamp_to_map(*want) == (want[0], 319.5)


def _spots(gd, m, tower, k):
    """``k`` legal spots for ``tower`` on our side, apart from each other and from SPOT."""
    from bloonsim.engine.placement import can_place

    out = [SPOT]
    for y in range(20, 310, 30):
        for x in range(20, 230, 30):
            if all(abs(x - a) + abs(y - b) > 60 for a, b in out) and can_place(
                    m.state.sides[0], gd, "park", tower, float(x), float(y)).ok:
                out.append((float(x), float(y)))
                if len(out) > k:
                    return out[1:]
    raise AssertionError("no spots")


def _own(obs, name):
    return [t for t in obs.my_board.towers if t.type_name == name]


def test_dartlings_share_one_point_and_mortars_get_their_own(gd):
    """[live-aim-act] the client's hover point aims every Dartling: one SetAimPoint for all of them (the first
    Dartling's id), re-sent unmoved when a new Dartling appears; each Mortar its own point."""
    from bloonsim.live.aim import AimPolicy
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    m0 = _match(gd, (TowerSpec("DartlingGun", *SPOT),))
    key, r = _route(gd, m0)
    d2, mo = _spots(gd, m0, "DartlingGun", 2)[1], _spots(gd, m0, "MortarTower", 3)[2]
    towers = (TowerSpec("DartlingGun", *SPOT), TowerSpec("DartlingGun", *d2), TowerSpec("MortarTower", *mo))
    m = _match(gd, towers, bloons=(BloonSpec("Red", key, 0.5 * r.length),),
               loadout=("DartlingGun", "MortarTower", "DartMonkey"))
    obs = m.observe(0)
    dart = _own(obs, "DartlingGun")
    mortar = _own(obs, "MortarTower")
    assert len(dart) == 2 and len(mortar) == 1 and mortar[0].targeting == "ManualActive"
    pol = AimPolicy(gd, "park")
    out = pol(obs)
    bx, by = r.position_at(0.5 * r.length)
    shared = [a for a in out if a.tower_id in {t.id for t in dart}]
    assert len(shared) == 1 and shared[0].tower_id == dart[0].id, out
    assert (shared[0].x, shared[0].y) == pytest.approx((bx, by), abs=1e-4)
    assert [a.tower_id for a in out if a not in shared] == [mortar[0].id]
    assert pol(obs) == []
    # the layout cannot aim a Mortar yet: the Dartlings only
    assert [a.tower_id for a in AimPolicy(gd, "park", mortars=False)(obs)] == [dart[0].id]
    # a third Dartling: the same point once more (its placement click ended the hover state)
    pol.passive_ids = frozenset({dart[0].id})
    again = pol(obs)
    assert len(again) == 1 and again[0].tower_id == dart[0].id and (again[0].x, again[0].y) == (shared[0].x,
                                                                                                 shared[0].y)


def test_no_aim_while_a_heli_follows_the_pointer(gd):
    """[live-aim-act] the hover point also steers a Heli Pilot in FollowPlayer (its initial flight mode)."""
    from bloonsim.live.aim import AimPolicy, follow_aircraft
    from bloonsim.match.scenario import TowerSpec

    heli = _spots(gd, _match(gd, (TowerSpec("DartlingGun", *SPOT),)), "HeliPilot", 1)[0]
    m = _match(gd, (TowerSpec("DartlingGun", *SPOT), TowerSpec("HeliPilot", *heli)),
               loadout=("DartlingGun", "HeliPilot", "DartMonkey"))
    m.step(2)  # the pad launches its aircraft
    obs = m.observe(0)
    assert follow_aircraft(obs, gd), [(t.type_name, t.kind) for t in obs.my_board.towers]
    pol = AimPolicy(gd, "park")
    assert pol(obs) == [] and pol.held == 1


def test_the_loop_appends_aims_for_a_manual_loadout_only(gd):
    """``LiveLoop._aims``: one AimPolicy per loop (per match) from the feed importer's map, only when our loadout has
    a Dartling / Mortar; ``_decide`` asks it only on a decision that issued nothing while the actuator is idle."""
    import time
    from types import SimpleNamespace

    from bloonsim.live.loop import DecisionRequest, LiveLoop
    from bloonsim.match.scenario import TowerSpec

    def loop(player=None, idle=True):
        imp = SimpleNamespace(gd=gd, ctx=SimpleNamespace(config=SimpleNamespace(map_name="park")))
        act = SimpleNamespace(submitted=[], idle=lambda: idle)
        act.submit = lambda a, **kw: act.submitted.append(a)
        lp = LiveLoop(SimpleNamespace(clock=time.monotonic, importer=imp), player or SimpleNamespace(), act,
                      realtime=False, warm_up=False)
        return lp, act

    obs = _match(gd, (TowerSpec("DartlingGun", *SPOT),)).observe(0)
    lp, _ = loop()
    out = lp._aims(obs)
    assert len(out) == 1 and isinstance(out[0], A.SetAimPoint) and lp.aim.map_name == "park" and lp.aim.mortars
    lp, act = loop()
    act.planner = SimpleNamespace(can_aim_mortar=lambda: False)
    lp._aims(obs)
    assert lp.aim.mortars is False, "no target button in the layout: the Mortars are not aimed"
    obs2 = _match(gd, (TowerSpec("DartMonkey", 60.0, 60.0),), loadout=("DartMonkey", "GlueGunner")).observe(0)
    lp2, _ = loop()
    assert lp2._aims(obs2) == [] and lp2.aim is False

    def req():
        return DecisionRequest(seq=1, kind="periodic", obs=obs, fork=None, since=int(obs.tick) - 1, deadline=None,
                               t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0, dispatch_ms=0.0)

    idle_player = SimpleNamespace(decide=lambda r: ([], {}))
    lp, act = loop(idle_player)
    lp._decide(req())
    assert len(act.submitted) == 1 and isinstance(act.submitted[0], A.SetAimPoint) and lp.log.rows[-1]["aims"] == 1
    sell = A.SellTower(99)
    from bloonsim.decision.plan import invariants as inv

    inv.stamp([sell], inv.make_token(1, "sell:99", [sell]))  # the planner's (the loop's enactor guard)
    lp, act = loop(SimpleNamespace(decide=lambda r: ([sell], {})))
    lp._decide(req())
    assert act.submitted == [sell], "no aim behind a player's action"
    lp, act = loop(idle_player, idle=False)
    lp._decide(req())
    assert act.submitted == [], "no aim while the actuator is busy"


def test_footprint_and_loadout_helpers(gd):
    from bloonsim.live.aim import in_footprint, loadout_aims

    assert in_footprint(gd, "DartlingGun", 100.0, 100.0, 101.0, 100.0)
    assert not in_footprint(gd, "DartlingGun", 100.0, 100.0, 140.0, 100.0)
    assert loadout_aims(gd, ("DartMonkey", "MortarTower")) and loadout_aims(gd, ("DartlingGun",))
    assert not loadout_aims(gd, ("DartMonkey", "GlueGunner"))
