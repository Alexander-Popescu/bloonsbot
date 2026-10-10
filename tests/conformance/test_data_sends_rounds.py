"""Sends and natural rounds as data: WORK_BREAKDOWN §2 WS1 "Sends", "Rounds"; research/bloon_sends.md Table 1,
research/rounds.md §2-5."""

from __future__ import annotations

import pytest

from bloonsim.f32 import f32

from . import _oracle
from .research_tables import ROUNDS, SENDS, WAVES

pytestmark = pytest.mark.conformance

SEND_ORDER = tuple(s[0] for s in SENDS)


def _raw_rounds(raw):
    rounds = raw("GameModeDefinitions/Default/Default.rounds")["Rounds"]
    return dict(enumerate(rounds))  # the array index is the round counter (rounds.md §2)


def _raw_window(waves, time_mul=0.666666, gap_mul=1.0) -> float:
    best = 0.0
    for w in waves:
        start = f32(f32(w["StartTime"]) * f32(time_mul))
        d = f32(w["Duration"]) if f32(w["Duration"]) > f32(0.1) else f32(0.1)
        dur = f32(f32(d * f32(time_mul)) * f32(gap_mul))
        best = max(best, f32(start + dur))
    return best


# ---------------------------------------------------------------------------------------------------------------
# research vs raw data
# ---------------------------------------------------------------------------------------------------------------


def test_raw_send_menu_order(raw):
    files = raw("BloonSetDefinitions/CacheList.json")["Files"]
    assert tuple(f.removesuffix(".bloonset") for f in files) == SEND_ORDER
    assert len(files) == 25


@pytest.mark.parametrize("row", SENDS, ids=[s[0] for s in SENDS])
def test_raw_send_matches_research(raw, row):
    name, bloon, qty, interval, cost, eco, unlock_file, unlock_eff, *_ = row
    d = raw(f"BloonSetDefinitions/{name}.bloonset")
    assert (d["Type"], d["BloonType"], d["Quantity"]) == (name, bloon, qty)
    assert d["Interval"] == pytest.approx(interval)
    assert (d["Cost"], d["IncomeChange"], d["UnlockRound"]) == (cost, pytest.approx(eco), unlock_file)
    assert unlock_eff == unlock_file + 2


@pytest.mark.parametrize("row", ROUNDS, ids=[f"r{r[0]}" for r in ROUNDS])
def test_raw_round_matches_research(raw, row):
    r, groups, n_bloons, camo, regrow, rbe, _scaled, window = row
    rnd = _raw_rounds(raw)[r]
    waves = rnd["Waves"]
    rbe_of = {b: raw(f"BloonDefinitions/{b}.bloon")["RBE"] for b in {w["Bloon"] for w in waves}}
    assert len(waves) == groups
    assert sum(w["Count"] for w in waves) == n_bloons
    assert any(w.get("IsCamo") for w in waves) == camo
    assert any(w.get("IsRegen") for w in waves) == regrow
    assert sum(rbe_of[w["Bloon"]] * w["Count"] for w in waves) == rbe
    assert _raw_window(waves) == pytest.approx(window, abs=1.5e-3)


def test_raw_rounds_cover_0_to_43(raw):
    rr = _raw_rounds(raw)
    assert sorted(rr) == list(range(44))
    assert rr[0]["Waves"] == []
    assert sum(r[5] for r in ROUNDS[1:]) == 277593


# ---------------------------------------------------------------------------------------------------------------
# WS1: sends
# ---------------------------------------------------------------------------------------------------------------


def test_sends_menu_order(gd):
    assert tuple(s.name for s in gd.sends) == SEND_ORDER
    assert [s.menu_index for s in gd.sends] == list(range(25))


@pytest.mark.parametrize("row", SENDS, ids=[s[0] for s in SENDS])
def test_send_def(gd, row):
    name, bloon, qty, interval, cost, eco, unlock_file, unlock_eff, *_ = row
    s = gd.send(name)
    assert (s.name, s.bloon, s.quantity) == (name, bloon, qty)
    assert s.interval == pytest.approx(interval)
    assert s.cost == cost and s.income_change == pytest.approx(eco)
    assert s.unlock_round_file == unlock_file
    assert s.effective_unlock_round(gd.rules) == unlock_eff


def test_send_breakdown_numbers(gd):
    """The four sends spelled out in WORK_BREAKDOWN §2 WS1."""
    r = gd.send("RedGroup1")
    assert (r.bloon, r.quantity, r.interval, r.cost, r.income_change, r.effective_unlock_round(gd.rules)) == \
        ("Red", 8, pytest.approx(0.1), 25, 1, 2)
    b = gd.send("BlueGroup1")
    assert (b.cost, b.income_change, b.effective_unlock_round(gd.rules)) == (42, pytest.approx(1.7), 4)
    c = gd.send("CeramicGroup1")
    assert (c.cost, c.income_change, c.effective_unlock_round(gd.rules)) == (450, -5, 18)
    z = gd.send("ZOMGGroup1")
    assert (z.cost, z.income_change, z.effective_unlock_round(gd.rules)) == (10000, -450, 24)


# ---------------------------------------------------------------------------------------------------------------
# WS1: rounds
# ---------------------------------------------------------------------------------------------------------------


def _rbe_map(gd):
    return {n: b.rbe for n, b in gd.bloons.items()}


def test_rounds_indices(gd):
    assert [r.index for r in gd.rounds] == list(range(44))
    assert gd.rounds[0].waves == ()
    assert not any(r.generated for r in gd.rounds)


@pytest.mark.parametrize("r,rbe", [(1, 20), (14, 545), (22, 1198), (40, 45648), (43, 16656)])
def test_round_base_rbe_breakdown(gd, r, rbe):
    assert gd.rounds[r].base_rbe(_rbe_map(gd)) == rbe


def test_round_rbe_sum(gd):
    assert sum(gd.rounds[r].base_rbe(_rbe_map(gd)) for r in range(1, 44)) == 277593


@pytest.mark.parametrize("r,window", [(1, 11.675), (23, 52.667), (43, 0.0667)])
def test_round_spawn_window_breakdown(gd, r, window):
    assert gd.rounds[r].spawn_window(gd.rules) == pytest.approx(window, abs=1e-3)


@pytest.mark.parametrize("row", ROUNDS, ids=[f"r{r[0]}" for r in ROUNDS])
def test_round_summary(gd, row):
    r, groups, n_bloons, camo, regrow, rbe, _scaled, window = row
    rnd = gd.rounds[r]
    assert len(rnd.waves) == groups
    assert sum(w.count for w in rnd.waves) == n_bloons
    assert any(w.is_camo for w in rnd.waves) == camo
    assert any(w.is_regen for w in rnd.waves) == regrow
    assert rnd.base_rbe(_rbe_map(gd)) == rbe
    assert rnd.spawn_window(gd.rules) == pytest.approx(window, abs=1.5e-3)


def _flags(w) -> str:
    return "camo" if w.is_camo else "regrow" if w.is_regen else "—"


@pytest.mark.parametrize("r", range(1, 44))
def test_round_waves_match_research(gd, r):
    ours = sorted((w.bloon, _flags(w), w.count, round(w.start_time_raw, 4), round(w.duration_raw, 4))
                  for w in gd.rounds[r].waves)
    theirs = sorted((b, f, c, round(s, 4), round(d, 4)) for (rr, b, f, c, s, d, _last) in WAVES if rr == r)
    assert ours == theirs
    for w in gd.rounds[r].waves:
        last = f32(w.eff_start(gd.rules) + w.eff_duration(gd.rules))
        assert any(abs(last - lst) < 1.5e-3 for (rr, b, _f, c, *_x, lst) in WAVES
                   if rr == r and b == w.bloon and c == w.count)


def test_wave_timing_formula(gd):
    """rounds.md §2: effStart = StartTime*TimeMul; effDuration = max'(Duration)*TimeMul*GapMul (0 -> 0.1)."""
    w1 = gd.rounds[1].waves[0]
    assert w1.eff_start(gd.rules) == pytest.approx(0.0)
    assert w1.eff_duration(gd.rules) == pytest.approx(17.5125 * 0.666666, abs=1e-4)
    zomg = gd.rounds[43].waves[0]
    assert (zomg.bloon, zomg.count) == ("ZOMG", 1)
    assert zomg.eff_duration(gd.rules) == pytest.approx(0.1 * 0.666666, abs=1e-6)


def test_round_43_is_a_single_zomg(gd):
    waves = gd.rounds[43].waves
    assert [(w.bloon, w.count) for w in waves] == [("ZOMG", 1)]


def test_oracle_round1_spawn_spacing():
    """Model check: round 1 bloon i spawns at i x 0.58375 s (±1 tick of the float32 reference)."""
    offs = _oracle.natural_wave_offsets(20, 0.0, 17.5125, 0.666666)
    for i, n in enumerate(offs, start=1):
        assert abs(n - i * 0.58375 * 60) <= 1.0 + 1e-9
