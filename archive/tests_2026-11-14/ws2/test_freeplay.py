"""WS2: generated rounds 44+ (research/rounds.md §6, ES §7.2)."""

from __future__ import annotations

import pytest

from bloonsim.engine import freeplay, spawning
from bloonsim.match import rounds
from bloonsim.rng import MinStdRand


@pytest.mark.conformance
@pytest.mark.parametrize("r,n", [(44, 3), (47, 3), (48, 4), (53, 5), (58, 6), (63, 7), (68, 8), (73, 9)])
def test_group_count(r, n):
    assert freeplay.group_count(r) == n


@pytest.mark.conformance
@pytest.mark.parametrize("x,row", [
    (1, (22, 23, 24, 24, 7)), (2, (20, 21, 23, 23, 13)), (5, (13, 16, 20, 22, 29)), (8, (6, 11, 18, 20, 45)),
    (10, (2, 8, 16, 19, 55)), (11, (0, 6, 15, 18, 61)), (15, (0, 0, 12, 16, 72)), (29, (0, 0, 0, 8, 92)),
    (30, (0, 0, 0, 8, 92)),
])
def test_type_weights_match_rounds_md(x, row):
    w = freeplay.type_weights(x)
    assert tuple(n for n, _ in w) == ("Rainbow", "Ceramic", "MOAB", "BFB")
    assert tuple(v for _, v in w) + (100 - sum(v for _, v in w),) == row


def test_counts_and_intervals():
    rng = MinStdRand.seeded(5)
    assert freeplay.bloon_count("Rainbow", 1, rng) == 44
    assert freeplay.bloon_count("Ceramic", 1, rng) == 23
    assert freeplay.bloon_count("ZOMG", 9, rng) == 1
    assert rng.state == MinStdRand.seeded(5).state  # linear counts do not consume the RNG
    m = freeplay.bloon_count("MOAB", 1, rng)
    assert 3 <= m <= 6 and rng.state != MinStdRand.seeded(5).state
    assert freeplay.bloon_interval("Rainbow", 8) == pytest.approx(-0.01)
    assert freeplay.bloon_interval("ZOMG", 20) == pytest.approx(0.8)


def test_draw_order_type_then_count():
    seed = 12345
    rd = freeplay.construct_freeplay_round(44, MinStdRand.seeded(seed), rules=_rules())
    rng = MinStdRand.seeded(seed)
    for w in rd.waves:
        roll = rng.next() % 100
        acc, expect = 0, "ZOMG"
        for name, wt in freeplay.type_weights(1):
            acc += wt
            if roll < acc:
                expect = name
                break
        assert w.bloon == expect
        if expect in ("MOAB", "BFB"):
            rng.next()
    assert rd.generated and rd.index == 44 and len(rd.waves) == 3
    # back to back: raw start = sum of previous count*interval
    s = 0.0
    for w in rd.waves:
        assert w.start_time_raw == pytest.approx(s)
        assert w.duration_raw == pytest.approx(w.count * w.raw["Interval"])
        s += w.duration_raw


def _rules():
    from bloonsim.data.rules import RulesInfo

    return RulesInfo(bloon_spawn_time_mul=0.666666, bloon_spawn_gap_mul=1.0)


def test_same_seed_same_round():
    a = freeplay.construct_freeplay_round(60, MinStdRand.seeded(777), _rules())
    b = freeplay.construct_freeplay_round(60, MinStdRand.seeded(777), _rules())
    assert a == b
    c = freeplay.construct_freeplay_round(60, MinStdRand.seeded(778), _rules())
    assert len(c.waves) == len(a.waves) == freeplay.group_count(60)


@pytest.mark.needs_game_data
def test_freeplay_round_on_both_fields(harness):
    h = harness("off_piste")
    ms = h.ms
    ms.round.current = 43
    ms.round.round_seed = 424242
    rounds.start_round(ms, h.gd, h.ctx(), 44)
    w0 = [(w.bloon, w.remaining_count, w.interval, w.timer) for w in ms.sides[0].spawner.natural_waves]
    w1 = [(w.bloon, w.remaining_count, w.interval, w.timer) for w in ms.sides[1].spawner.natural_waves]
    assert w0 == w1 and len(w0) == 3
    expect = freeplay.construct_freeplay_round(44, MinStdRand.seeded(424242), h.gd.rules)
    assert [w.bloon for w in expect.waves] == [w[0] for w in w0]
    # [RE-BLOONS] CONFIRMED: the seed sent each round is the app-session constant CRoundFactory+0xa8 (clock() at
    # construction), so the default "constant" keeps it; the old "stream" model drew a new one after generating
    assert ms.round.round_seed == 424242
    h.run_until(lambda hh: hh.ms.sides[0].bloons.n > 0)
    b = ms.sides[0].bloons
    assert b.freeplay[0] and b.natural[0]
    if h.gd.bloon_order[b.type_idx[0]] == "Ceramic":
        assert b.health[0] == 38


@pytest.mark.needs_game_data
def test_non_positive_interval_spawns_one_per_tick(harness):
    from bloonsim.data.rounds import RoundDef, WaveDef

    h = harness("park")
    side = h.ms.sides[0]
    side.round.round = 52
    rd = RoundDef(index=52, hint="", generated=True,
                  waves=(WaveDef(bloon="Rainbow", count=5, start_time_raw=0.0, duration_raw=5 * -0.02,
                                 is_camo=False, is_regen=False),))
    spawning.load_round(side, h.gd, h.ctx(0), rd)
    w = side.spawner.natural_waves[0]
    assert w.interval < 0
    for k in range(1, 6):
        spawning.process_spawning(h.ms, h.gd, h.ctx(0))
        assert side.bloons.n == k
