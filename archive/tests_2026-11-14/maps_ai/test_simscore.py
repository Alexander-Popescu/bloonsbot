"""Simulated-damage spot scorer (maps_ai/simscore.py) and the opt-in simulated book (maps_ai/book.py --simscore).

* a probe fork with no tower leaks exactly the probe's RBE: sent probes (no natural wave starts) and the natural
  probe (the round's natural waves only: the next round never starts);
* scores are deterministic: inline twice, inline vs a 2-worker spawn pool, and the probe start offset does not
  change a score (towers hold fire until a target appears);
* planted pierce case (the_rift left, two spots the coverage heuristic rates equal): the spot from which a First
  dart flies along the track beats the spot from which it crosses the track, and the lead grows with pierce;
* standing towers count: a Wizard next to a standing Chipper holds what it leaks alone; grid candidates keep 20 px
  apart and never overlap a standing tower;
* targeting: the four modes are allowed for the Dart, and the search can pick a non-default mode;
* ``build_sim_book`` moves only the picked maps' spots and stays valid.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from bloonsim.maps_ai import simscore as ss

pytestmark = pytest.mark.needs_game_data
SENT = ("eco_grouped", "eco_spaced", "rush_ceramic")


def test_probe_set_and_gates():
    assert "rush_regrow" not in ss.DEFAULT_PROBES  # opt-in: a lone tower makes regrow rushes leak more
    assert ss.stage_probes(()) == ("eco_grouped", "eco_spaced", "rush_ceramic", "natural_r8", "natural_r16")
    assert ss.stage_probes((1, 1, 1))[3] == "moab"
    assert ss.stage_probes((), tower="MonkeyApprentice")[-2:] == ("camo", "lead")
    assert ss.stage_probes((0,), ["eco_spaced", "moab"]) == ("eco_spaced",)


def test_baselines_leak_the_whole_probe(gd):
    for probe in ("eco_grouped", "eco_spaced", "rush_ceramic", "camo", "lead", "natural_r8"):
        r = ss.run_probe(gd, ss.ProbeJob("park", "left", None, (), None, probe))
        assert not r.error and r.cleared and r.rejected == 0, (probe, r)
        assert r.bought == len(ss.PROBES[probe].sends)
        assert r.pops == 0 and r.lives_lost == r.rbe_sent == r.rbe_leaked > 0, (probe, r)


def test_scores_deterministic_and_offset_invariant(gd):
    spots = [(126.0, 146.0), (130.0, 114.0)]
    a = ss.score_spots(gd, "park", "left", "DartMonkey", (1,), spots=spots)
    b = ss.score_spots(gd, "park", "left", "DartMonkey", (1,), spots=spots)
    assert [(s.spot, s.score) for s in a.spots] == [(s.spot, s.score) for s in b.spots]
    for sa, sb in zip(a.spots, b.spots):
        assert sa.results == sb.results
    # the probe started 17 ticks later: same lives, pops and clear time (the tower holds fire until a target)
    j0 = ss.ProbeJob("park", "left", "DartMonkey", (1,), spots[0], "eco_spaced")
    r0, r1 = ss.run_probe(gd, j0), ss.run_probe(gd, replace(j0, offset=17))
    assert (r0.lives_lost, r0.pops, r0.clear_ticks) == (r1.lives_lost, r1.pops, r1.clear_ticks)


def test_scores_equal_across_workers(gd):
    stand = (("Bloonchipper", 96.0, 202.0, (0,), None),)
    jobs = [ss.ProbeJob("park", "left", "TackTower", (0,), p, pr, t, stand)
            for p in ((136.0, 224.0), (130.0, 114.0)) for pr in ("eco_grouped", "natural_r8") for t in (None, "Close")]
    inline = ss.run_jobs(gd, jobs, workers=1)
    pooled = ss.run_jobs(gd, jobs, workers=2, chunksize=1)
    assert inline == pooled
    assert not any(r.error for r in inline)


# planted pierce case: the_rift left, Dart Monkey (First targeting). A: the dart's First target leaves the range
# circle along a straight run, so the dart flies along the track; B: the route leaves the circle across the line of
# fire. The coverage heuristic rates them equal (133.6 vs 133.1); the engine does not.
PIERCE_MAP, PIERCE_SIDE = "the_rift", "left"
PARALLEL, PERPENDICULAR = (56.0, 208.0), (128.0, 272.0)


def _gap(gd, seq):
    st = ss.score_spots(gd, PIERCE_MAP, PIERCE_SIDE, "DartMonkey", seq, spots=[PARALLEL, PERPENDICULAR], probes=SENT)
    sc = {s.spot: s.score for s in st.spots}
    return sc[PARALLEL] - sc[PERPENDICULAR]


def test_pierce_parallel_spot_beats_perpendicular_at_equal_coverage(gd):
    ca = ss.coverage_at(gd, PIERCE_MAP, PIERCE_SIDE, "DartMonkey", (), PARALLEL)
    cb = ss.coverage_at(gd, PIERCE_MAP, PIERCE_SIDE, "DartMonkey", (), PERPENDICULAR)
    assert abs(ca - cb) <= 0.01 * max(ca, cb), (ca, cb)
    pierce = {seq: max(int(t.params.get("NumPersists", 1)) for w in gd.resolved("DartMonkey", seq).weapons
                       if w is not None for t in w.walk() if t.type == "Projectile") for seq in ((), (1, 1))}
    assert pierce[()] == 1 and pierce[(1, 1)] >= 3
    g1, g5 = _gap(gd, ()), _gap(gd, (1, 1))
    # measured 2026-10-19: +0.020 at pierce 1, +0.195 at pierce 5 (0-2)
    assert g5 > 0.1, g5
    assert g5 > 3 * max(g1, 0.0), (g1, g5)


def test_standing_towers_count_and_are_not_overlapped(gd):
    chip = ("Bloonchipper", 96.0, 202.0, (0,), None)
    wiz = (136.0, 224.0)
    alone = ss.run_probe(gd, ss.ProbeJob("park", "left", "MonkeyApprentice", (1,), wiz, "eco_spaced"))
    both = ss.run_probe(gd, ss.ProbeJob("park", "left", "MonkeyApprentice", (1,), wiz, "eco_spaced", standing=(chip,)))
    assert both.lives_lost < alone.lives_lost
    cands = ss.grid_candidates(gd, "park", "left", "MonkeyApprentice", (), [("Bloonchipper", (96.0, 202.0))])
    assert len(cands) > 30
    assert all(math.hypot(p[0] - 96.0, p[1] - 202.0) >= 16.0 for p, _ in cands)  # radius 8 + 8
    assert all(math.hypot(p[0] - q[0], p[1] - q[1]) >= ss.MIN_SEP_PX for i, (p, _) in enumerate(cands)
               for q, _ in cands[:i])


def test_targeting_modes_and_search(gd):
    modes, default = ss.targeting_modes(gd, "DartMonkey", ())
    assert set(modes) == set(ss.TARGETINGS) and default in modes
    st = ss.score_spots(gd, PIERCE_MAP, PIERCE_SIDE, "DartMonkey", (1, 1), spots=[PERPENDICULAR], probes=SENT,
                        search_targeting=True)
    assert st.best.targeting in modes
    fixed = {m: ss.score_spots(gd, PIERCE_MAP, PIERCE_SIDE, "DartMonkey", (1, 1), m, spots=[PERPENDICULAR],
                               probes=SENT).best.score for m in modes}
    assert math.isclose(st.best.score, max(fixed.values()), abs_tol=1e-9), fixed


def test_sim_book_moves_only_picked_maps(gd):
    from bloonsim.maps_ai.book import BOOK_PARAMS, build_sim_book, load_book, side_spots, validate_book
    from bloonsim.players.scripted import load_strategy

    base = load_book()
    cfg = load_strategy("meta")
    pick = ss.grid_candidates(gd, "park", "left", "Bloonchipper", (), k=3)[2][0]
    picks = {"park": {"left": [{"ref": "chip1", "tower": "Bloonchipper", "spot": list(pick), "targeting": "Close",
                                "score": 0.0, "book_spot": None, "book_score": None}]}}
    book = build_sim_book(gd, base, cfg.build, picks, BOOK_PARAMS)
    assert validate_book(gd, book) == []
    assert side_spots(book, "park", "left")["Bloonchipper"][0] == pick
    assert book["simscore"]["picks"]["park"]["left"][0]["targeting"] == "Close"
    n = {t: len(v) for t, v in side_spots(base, "park", "left").items()}
    assert {t: len(v) for t, v in side_spots(book, "park", "left").items()} == n
    for m in ("park", "the_rift"):
        for side in ("left", "right"):
            if (m, side) != ("park", "left"):
                assert book["maps"][m][side] == base["maps"][m][side]
