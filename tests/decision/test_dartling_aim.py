"""[dec-aim] Who aims the Dartling Gun: the measurement behind cause B of
``docs/strategy/results/pro_paired_threat_2026-11-01.md`` and the engine's hand-aim stand-in
(``MatchConfig.hand_aim``, ``engine.weapons.auto_aim_point``).

The board: park, left side, one 0-0 Dartling Gun at the pro book spot (``bloonsim/maps_ai/book_pro.json``
``maps.park.left.DartlingGun[0]`` = (174, 14)), no natural waves in round 1, three ``RedGroup1`` sends (8 Reds each,
24 bloons; the send queue holds no more at once). Counted: the sent bloons that spawned, leaked, popped.

Measured on 2026-11-01 (Python engine), before the stand-in existed:

* (a) nobody aims (the placement default (x + 1, y): the darts fly due right): 14 popped, 10 leaked of 24;
* (b) one fixed aim at the nearest track vertex: 24 popped, 0 leaked (the last Red gone at tick 719; 667 with the
  nearest point sampled every 2 px of track);
* (c) re-aimed every 6 ticks at the first bloon within reach: 24 popped, 0 leaked (tick 439).

With the stand-in (``hand_aim`` "auto", the default) (a) becomes 24 popped, 0 leaked (tick 415): the test pins
(a)-auto >= (c), and (a)-off (the real game's default) leaking.
"""

from __future__ import annotations

import dataclasses

import pytest

from bloonsim.match import actions as A

SPOT = (174.0, 14.0)
N_SENDS = 3
MAX_TICKS = 3000

pytestmark = pytest.mark.needs_game_data


def _match(gd, *, hand_aim="auto", core="py", sends=N_SENDS, towers=None, bloons=(), cash=0):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    lo = Loadout(("DartlingGun", "BananaFarm", "GlueGunner"))
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=1, core=core, hand_aim=hand_aim)
    tw = towers if towers is not None else (TowerSpec("DartlingGun", *SPOT),)
    sc = Scenario(config=cfg, round=1, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=0, lives=200, towers=tw),
                           PlayerSpec(cash=0, income=0, lives=200)),
                  bloons=(tuple(bloons), ()), incoming_sends=(("RedGroup1",) * sends, ()), natural_waves="none")
    return Match.from_state(build_state(sc, gd), gd, digest_every=60)


def _routes(gd, m):
    from bloonsim.engine import paths

    s = m.state.sides[0]
    return paths.side_routes(gd, s.map_name, s.map_side, m.state.config.unknowns.link_flag_underground_bit)


def _first_in_reach(gd, m, reach):
    s = m.state.sides[0]
    b = s.bloons
    lens = {k: r.length for k, r in _routes(gd, m).items()}
    t = next(iter(s.towers.values()))
    best = None
    for i in range(int(b.n)):
        if not b.alive[i] or b.popped[i]:
            continue
        bx, by = float(b.x[i]), float(b.y[i])
        if (bx - t.x) ** 2 + (by - t.y) ** 2 > reach * reach:
            continue
        left = lens.get(int(b.route[i]), 0.0) - float(b.distance[i])
        if best is None or left < best[0]:
            best = (left, bx, by)
    return None if best is None else best[1:]


def play(gd, mode: str, *, hand_aim: str = "auto", core: str = "py"):
    """One measurement: ``mode`` "none" (no SetAimPoint), "fixed" (one aim at the nearest track point), "track"
    (re-aim every 6 ticks at the first bloon within the dart's reach)."""
    m = _match(gd, hand_aim=hand_aim, core=core)
    t = next(iter(m.state.sides[0].towers.values()))
    if mode == "fixed":
        best = None
        for r in _routes(gd, m).values():
            for k in range(len(r.xs)):
                d = (float(r.xs[k]) - t.x) ** 2 + (float(r.ys[k]) - t.y) ** 2
                if best is None or d < best[0]:
                    best = (d, float(r.xs[k]), float(r.ys[k]))
        m.submit(0, [A.SetAimPoint(t.id, best[1], best[2])])
    seen: set[int] = set()
    for tick in range(MAX_TICKS):
        if mode == "track" and tick % 6 == 0:
            p = _first_in_reach(gd, m, 781.25)  # the dart's CutOffDistance
            if p is not None:
                m.submit(0, [A.SetAimPoint(t.id, p[0], p[1])])
        m.step(1)
        b = m.state.sides[0].bloons
        alive = [int(b.id[i]) for i in range(int(b.n)) if b.alive[i] and b.sent[i]]
        seen.update(alive)
        if (tick > 120 and not alive and len(seen) >= 8 * N_SENDS) or m.state.result is not None:
            break
    leaked = {e.data["id"] for e in m.state.events.events
              if e.kind.value == "bloon_leaked" and e.side == 0 and e.data.get("sent")}
    b = m.state.sides[0].bloons
    alive = sum(1 for i in range(int(b.n)) if b.alive[i] and b.sent[i])
    return {"spawned": len(seen), "leaked": len(leaked), "popped": len(seen) - len(leaked) - alive,
            "tick": m.state.tick, "match": m}


def test_unaimed_dartling_leaks_and_the_stand_in_pops_as_well_as_hand_tracking(gd):
    off = play(gd, "none", hand_aim="off")
    fixed = play(gd, "fixed", hand_aim="off")
    track = play(gd, "track", hand_aim="off")
    auto = play(gd, "none", hand_aim="auto")
    for r in (off, fixed, track, auto):
        assert r["spawned"] == 8 * N_SENDS
    assert off["leaked"] >= 5, off  # the real game's default: darts toward (x + 1, y)
    # the numbers of the module docstring (deterministic)
    assert (off["popped"], off["leaked"], fixed["tick"], track["tick"], auto["tick"]) == (14, 10, 719, 439, 415)
    assert fixed["leaked"] == 0 and track["leaked"] == 0
    assert auto["popped"] >= track["popped"] and auto["leaked"] == 0, (auto, track)
    assert auto["tick"] <= track["tick"]


def _tower_ctx(gd, m):
    from bloonsim.engine import towers as ET
    from bloonsim.engine.phases import StepContext

    ms = m.state
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    side = ms.sides[0]
    t = next(iter(side.towers.values()))
    sp = ET.spec(gd, t, ET.ctx_policy(ctx)).weapons[0]
    return side, ctx, t, sp


def _with_range(spec, r):
    return dataclasses.replace(spec, params={**spec.params, "TargetRange": float(r)})


def test_auto_aim_point_in_reach_out_of_reach_and_track_point(gd):
    from bloonsim.engine.weapons import auto_aim_point, furthest_track_point
    from bloonsim.match.scenario import BloonSpec

    m0 = _match(gd, sends=0)
    routes = _routes(gd, m0)
    key = sorted(routes)[0]
    r = routes[key]
    reach = 80.0

    def dist(d):
        x, y = r.position_at(d)
        return ((x - SPOT[0]) ** 2 + (y - SPOT[1]) ** 2) ** 0.5

    ds = [float(d) for d in range(0, int(r.length), 2)]
    near = next(d for d in ds if dist(d) <= reach / 2)
    far = next(d for d in ds if d > near and dist(d) > reach + 20)
    # in reach: the bloon nearer the tower wins over the one further along but out of reach
    m = _match(gd, sends=0, bloons=(BloonSpec("Red", key, near), BloonSpec("Red", key, far)))
    side, ctx, t, sp = _tower_ctx(gd, m)
    pt = auto_aim_point(side, gd, ctx, t, _with_range(sp, reach))
    assert pt == pytest.approx(r.position_at(near), abs=1e-4)
    # nothing in reach: the reachable track vertex furthest along
    m = _match(gd, sends=0, bloons=(BloonSpec("Red", key, far),))
    side, ctx, t, sp = _tower_ctx(gd, m)
    pt = auto_aim_point(side, gd, ctx, t, _with_range(sp, reach))
    brute = None
    for k in sorted(routes):
        rk = routes[k]
        for i in range(len(rk.xs)):
            x, y = float(rk.xs[i]), float(rk.ys[i])
            if (x - SPOT[0]) ** 2 + (y - SPOT[1]) ** 2 <= reach * reach:
                left = float(rk.length) - float(rk.cum[i])
                if brute is None or left < brute[0]:
                    brute = (left, x, y)
    assert brute is not None and pt == (brute[1], brute[2])
    assert pt == furthest_track_point(routes, SPOT[0], SPOT[1], reach)
    # no track vertex in reach: no point (the aim is kept)
    assert auto_aim_point(side, gd, ctx, t, _with_range(sp, 1.0)) is None


def test_explicit_aim_and_hand_aim_off_are_unchanged(gd):
    # off: the placement default stays (the real game)
    m = _match(gd, hand_aim="off", sends=1)
    t = next(iter(m.state.sides[0].towers.values()))
    m.step(200)
    assert t.aim_point == (SPOT[0] + 1.0, SPOT[1]) and "hand_aimed" not in t.flags
    # [d9-aims] off: an explicit aim marks the tower too (inert under off; an auto fork of the state keeps the aim)
    m.submit(0, [A.SetAimPoint(t.id, 120.0, 100.0)])
    m.step(60)
    t = next(iter(m.state.sides[0].towers.values()))
    assert t.aim_point == (120.0, 100.0) and t.flags.get("hand_aimed") is True
    # auto: re-aimed while nobody aimed it ...
    m = _match(gd, sends=1)
    t = next(iter(m.state.sides[0].towers.values()))
    m.step(60)
    assert t.aim_point != (SPOT[0] + 1.0, SPOT[1])
    # ... and an explicit SetAimPoint is kept from then on (recorded pro aims replay unchanged)
    m.submit(0, [A.SetAimPoint(t.id, 120.0, 100.0)])
    m.step(200)
    t = next(iter(m.state.sides[0].towers.values()))
    assert t.aim_point == (120.0, 100.0) and t.flags.get("hand_aimed") is True


def test_cpp_full_matches_py_with_the_stand_in(gd):
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built or stale (python tools/build_core.py)")
    from bloonsim.fast.drive import fallback_counts

    a = play(gd, "none", core="py")["match"]
    b = play(gd, "none", core="cpp_full")["match"]
    assert not fallback_counts(b), dict(fallback_counts(b))  # every tick ran natively
    diff = [k for k in sorted(set(a.digests) | set(b.digests)) if a.digests.get(k) != b.digests.get(k)]
    assert diff == [], f"state_digest differs from tick {diff[0]}"
    assert a.digest() == b.digest()
    # explicit aims too (the hand_aimed flag, natively set by do_aim)
    a = play(gd, "track", core="py")["match"]
    b = play(gd, "track", core="cpp_full")["match"]
    assert not fallback_counts(b), dict(fallback_counts(b))
    assert a.digest() == b.digest()


RECORDED_AIM = (120.0, 100.0)


def _bot_spot(gd, side):
    """A free Dartling spot near SPOT on park left (deterministic scan)."""
    from bloonsim.engine.placement import can_place

    for r in range(24, 80, 4):
        for dx, dy in ((0, r), (r, 0), (-r, 0), (0, -r), (r, r), (-r, r)):
            x, y = SPOT[0] + dx, SPOT[1] + dy
            if can_place(side, gd, "park", "DartlingGun", x, y).ok:
                return (float(x), float(y))
    raise AssertionError("no free Dartling spot near SPOT")


def _replay_then_fork(gd, core):
    """[d9-aims] A real-trace replay in miniature: the match runs hand_aim "off" with one recorded SetAimPoint on the
    human's Dartling; the fork base (``trace.humanpos.fork_state``: hand_aim "auto") then plays ``core`` with a
    Dartling the bot places in the fork."""
    from bloonsim.match.match import Match
    from bloonsim.trace.humanpos import fork_state

    m = _match(gd, hand_aim="off", sends=2, cash=5000)
    human = next(iter(m.state.sides[0].towers.values()))
    m.submit(0, [A.SetAimPoint(human.id, *RECORDED_AIM)])
    m.step(30)
    fs = fork_state(m.state)
    assert fs.config.hand_aim == "auto"
    fs.config = dataclasses.replace(fs.config, core=core)
    f = Match.from_state(fs, gd, digest_every=60)
    spot = _bot_spot(gd, f.state.sides[0])
    f.submit(0, [A.PlaceTower("DartlingGun", *spot)])
    f.step(240)
    return f, human.id, spot


def test_a_fork_keeps_the_recorded_aim_and_auto_aims_the_bots_own_dartling(gd):
    f, hid, spot = _replay_then_fork(gd, "py")
    side = f.state.sides[0]
    human = side.towers[hid]
    assert human.flags.get("hand_aimed") is True and human.aim_point == RECORDED_AIM
    bot = [t for t in side.towers.values() if t.id != hid and t.type_name == "DartlingGun"]
    assert len(bot) == 1, "the bot's PlaceTower was refused"
    assert "hand_aimed" not in bot[0].flags
    assert bot[0].aim_point != (spot[0] + 1.0, spot[1]), "the stand-in never aimed the bot's own Dartling"


def test_cpp_full_matches_py_on_a_fork_of_an_off_replay(gd):
    """[d9-aims] The hand_aimed flag set under "off" crosses into the native engine (``fast.static``
    NATIVE_TOWER_FLAGS) and the native stand-in skips the human's tower as the Python one does."""
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built or stale (python tools/build_core.py)")
    from bloonsim.fast.drive import fallback_counts

    a, hid, _ = _replay_then_fork(gd, "py")
    b, _, _ = _replay_then_fork(gd, "cpp_full")
    assert not fallback_counts(b), dict(fallback_counts(b))  # every fork tick ran natively
    assert b.state.sides[0].towers[hid].aim_point == RECORDED_AIM
    diff = [k for k in sorted(set(a.digests) | set(b.digests)) if a.digests.get(k) != b.digests.get(k)]
    assert diff == [], f"state_digest differs from tick {diff[0]}"
    assert a.digest() == b.digest()
