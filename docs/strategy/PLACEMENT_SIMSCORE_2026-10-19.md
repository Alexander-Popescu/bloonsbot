# Simulated-damage spot scores vs the opening book (2026-10-19, branch `place-sim`)

Task: `docs/backlog/FEATURE_QUEUE.md` §5 / `docs/ROADMAP.md` D10, v1. The user's requirement: placements "are
extremely important in high level play due to tower specific behaviors such as piercing bloons into the direction
of the track in parallel". Until now every spot came from a geometric path-coverage score (`maps_ai/spots.py`, the
book `maps_ai/book.json`). This note describes the scorer that replaces the geometry with the real engine, compares
it with the book on the five competitive maps, and says what the planner owner can switch on.

Code: `bloonsim/maps_ai/simscore.py`. Results: `docs/decision/results/placement_simscore_2026-10-19.json` (one
summary file: every compare row with its candidates and scores). Tests: `tests/maps_ai/test_simscore.py`.

## 1. Method

**One probe fork** = one tower on an empty field against one fixed send composition, on the full-tick C++ engine
(`fast.rollout.Rollout`, strict native: a Python fallback tick raises).

- State: `match.scenario.build_state`, defender (player 0) on the requested side, the tower at the spot with its
  upgrade sequence and targeting mode, 10^6 lives (leaks never end the fork), no natural waves. Both fields sit at
  the probe's round with the round already completed (`completed_at` set): no next round is ever scheduled and the
  weapons' round-in-progress flag stays set, as between two rounds of a real match.
- The attacker buys the probe's sends in order with unlimited cash, each as soon as the receiver's queue mirror has
  a slot (5-slot queue, network latency, `queue_full` races retried), so the stream arrives exactly as a real
  all-out send would.
- The fork ends when every send is bought and nothing sent is queued, in flight or alive ("cleared"), or at 120 s.
- Measured: lives lost, RBE sent / leaked, pops, leaks, ticks from the first purchase to the clear.

Pierce along a straight, the Bloonchipper's suck, the Wizard's bolts and everything else come out of the engine's
projectile code; nothing about the tower is modelled in the scorer.

**Probes** (the threat classes of `decision/rushes.py`'s lattice, as fixed catalogue compositions):

| probe | round | sends | RBE | weight |
|---|---|---|---|---|
| eco_grouped | 8 | 4 RedGroup1, 4 BlueGroup1, 2 GreenGroup1 | 110 | 1.0 |
| eco_spaced | 8 | 4 BlueSpaced1, 3 PinkSpaced1 | 93 | 1.0 |
| rush_ceramic | 18 | 4 CeramicGroup1, 3 RainbowGroup1 | 839 | 0.5 |
| moab | 20 | 1 MOABGroup1 (only from 3 bought tiers) | 616 | 0.5 |
| rush_regrow (opt-in) | 18 | 3 RainbowGroup1+r | | 0 |

The regrow rush is opt-in on purpose: one tower that pops part of a regrow rainbow lets every child regrow to the
parent's type, so a lone 0-1 Dart makes the regrow version of the ceramic rush leak 950 to 1,200 lives (by spot)
against 839 on the empty field. Scored in isolation, that rewards spots where the tower barely touches the rush. It belongs back in the
set once the scorer runs with the line's whole board (§5). Camo and lead are not probed in v1.

**Score** (weights are AI tuning, `simscore.W_HELD` / `W_CLEAR`). For each probe p, compared with the same probe on
the empty field:

    held_p  = 1 - lives_lost_p / lives_lost_empty_p
    clear_p = 1 - clear_ticks_p / clear_ticks_empty_p   if nothing leaked, else 0
    score   = sum_p w_p (1.0 held_p + 0.25 clear_p) / sum_p w_p          (0 .. 1.25)

A spot that holds a probe always beats one that leaks any of it. Among spots that hold, the one that clears sooner
wins. Lives lost already counts the leaked RBE the way the game charges it, so pops are reported but not scored.

**Candidates**: the 12 best legal centres of the book's own coverage score for that tower and stage
(`book.BOOK_PARAMS`), no two closer than 20 px, plus the book spot. The book spot is the first book spot of the
tower type. Dart and Tack have no book spots (they are not in the meta loadout), so their reference (`cov1`) is the
coverage-best centre: the spot the layout would give a lone tower.

**Cost**: 2,982 forks (30 empty-field baselines plus 2,952 spot forks), 3.69 M ticks, **3.2 s** wall on 4 workers.
A fork takes ~4 ms because a nearly empty field steps at ~280k ticks/s per process. Compute is not what limits this
scorer.

## 2. Book spot vs best simulated spot (5 competitive maps x 2 sides, 0-0 and the line's first upgrade)

Towers: the meta loadout's defence towers (Bloonchipper: chip1, first upgrade path 1 at round 3 = 1-0; Monkey
Apprentice: wiz1, first upgrade path 2 at round 1 = 0-1) plus Dart (0-1) and Tack (1-0) from the `easy` loadout.
Ninja, Boomerang, Glue, Ice, Super, Spike Factory, Mortar, Dartling and Buccaneer are in no stored loadout, so
they were not compared. The scorer takes any native tower; see §5. "ref rank" is the reference's rank among the
13 (12) scored spots.

| tower | stage | rows | ref not best | ref behind by > 0.03 | mean gain | max gain | mean dist px |
|---|---|---|---|---|---|---|---|
| Bloonchipper (book) | 0-0 | 10 | 10 | 8 | +0.108 | +0.258 | 95 |
| Bloonchipper (book) | 1-0 | 10 | 10 | 8 | +0.112 | +0.202 | 74 |
| MonkeyApprentice (book) | 0-0 | 10 | 8 | 4 | +0.022 | +0.046 | 49 |
| MonkeyApprentice (book) | 0-1 | 10 | 8 | 5 | +0.044 | +0.098 | 54 |
| DartMonkey (cov-best) | 0-0 | 10 | 10 | 2 | +0.028 | +0.088 | 52 |
| DartMonkey (cov-best) | 0-1 | 10 | 10 | 4 | +0.051 | +0.173 | 72 |
| TackTower (cov-best) | 0-0 | 10 | 8 | 2 | +0.020 | +0.066 | 81 |
| TackTower (cov-best) | 1-0 | 10 | 6 | 4 | +0.036 | +0.116 | 46 |

"behind by > 0.03": 0.03 is the measured local roughness of the score surface (§4). A smaller gap is not a reliable
preference.

Readings:

- **Bloonchipper: the book spot is never the best** (20/20 rows), and on 16 of them it is behind by more than the
  roughness. Park is the extreme case: the book chip spot ranks 11/13 on both sides. The book spot (126, 146) on park
  left stops 38 of 110 RBE of the grouped eco stream and 50 of 93 of the spaced one. The simulated spot (96, 202)
  stops 58 and 73. Shipwreck: +0.22 to +0.26 at 0-0. The coverage score cannot see the chipper's suck geometry.
- **Monkey Apprentice: the book is close.** It is best on shipwreck (both sides, both stages), and the median gain
  elsewhere is 0.036. The largest gains come at 0-1 on park (+0.07) and hydro_dam (+0.08 to +0.10), where the
  fireball weapon changes the reach.
- **Dart / Tack: the coverage-best centre is rarely the simulated best**, but at 0-0 the gaps are mostly within the
  roughness. They grow with the first upgrade: Dart 0-1 on shipwreck +0.15 to +0.17, Tack 1-0 on offside +0.11.
- **The upgrade matters** (FEATURE_QUEUE §5 "per upgrade path"): the best spot for 0-0 and the best for the first
  upgrade differ in 22 of 40 (map, side, tower) cases. Part of this is the candidate list itself, which is the
  coverage top-12 of each stage. The scorer is run per stage. `book_sim.json` takes the spot with the best sum over
  both stages.
- **The coverage order is a poor guide to the simulated order**: the simulated best is the coverage-best candidate
  in only 6 of 80 rows, and it ranks 9th or worse by coverage in 28 of 80 (park chip: 9th of 13 on the left,
  11th / 12th on the right).

Full per-row table (generated by `python -m bloonsim.maps_ai.simscore compare`; ref = book or cov1, gain = best -
ref, dist = px between the two spots, cov-best rank = rank of the coverage-best centre):

| map | side | tower | stage | ref | ref score | ref rank | best score | gain | dist px | cov-best rank |
|---|---|---|---|---|---|---|---|---|---|---|
| park | left | Bloonchipper | 0-0 | book | 0.362 | 11/13 | 0.535 | +0.173 | 64 | 8 |
| park | left | Bloonchipper | 1-0 | book | 0.486 | 11/13 | 0.683 | +0.197 | 64 | 5 |
| park | left | MonkeyApprentice | 0-0 | book | 0.330 | 8/12 | 0.370 | +0.040 | 116 | 8 |
| park | left | MonkeyApprentice | 0-1 | book | 0.612 | 8/12 | 0.686 | +0.074 | 116 | 8 |
| park | left | DartMonkey | 0-0 | cov1 | 0.113 | 8/12 | 0.137 | +0.024 | 75 | 8 |
| park | left | DartMonkey | 0-1 | cov1 | 0.218 | 8/12 | 0.262 | +0.044 | 75 | 8 |
| park | left | TackTower | 0-0 | cov1 | 0.212 | 8/12 | 0.241 | +0.029 | 145 | 8 |
| park | left | TackTower | 1-0 | cov1 | 0.290 | 5/12 | 0.301 | +0.011 | 48 | 5 |
| park | right | Bloonchipper | 0-0 | book | 0.362 | 11/13 | 0.533 | +0.171 | 78 | 8 |
| park | right | Bloonchipper | 1-0 | book | 0.486 | 11/13 | 0.688 | +0.202 | 79 | 8 |
| park | right | MonkeyApprentice | 0-0 | book | 0.321 | 10/12 | 0.367 | +0.045 | 117 | 2 |
| park | right | MonkeyApprentice | 0-1 | book | 0.619 | 9/12 | 0.690 | +0.071 | 104 | 7 |
| park | right | DartMonkey | 0-0 | cov1 | 0.113 | 6/12 | 0.133 | +0.020 | 68 | 6 |
| park | right | DartMonkey | 0-1 | cov1 | 0.213 | 7/12 | 0.266 | +0.052 | 68 | 7 |
| park | right | TackTower | 0-0 | cov1 | 0.212 | 10/12 | 0.242 | +0.030 | 166 | 10 |
| park | right | TackTower | 1-0 | cov1 | 0.290 | 3/12 | 0.301 | +0.011 | 48 | 3 |
| the_rift | left | Bloonchipper | 0-0 | book | 0.366 | 8/12 | 0.380 | +0.014 | 53 | 8 |
| the_rift | left | Bloonchipper | 1-0 | book | 0.536 | 4/12 | 0.553 | +0.016 | 53 | 4 |
| the_rift | left | MonkeyApprentice | 0-0 | book | 0.280 | 6/13 | 0.302 | +0.022 | 51 | 5 |
| the_rift | left | MonkeyApprentice | 0-1 | book | 0.601 | 10/13 | 0.650 | +0.049 | 70 | 7 |
| the_rift | left | DartMonkey | 0-0 | cov1 | 0.113 | 5/12 | 0.118 | +0.005 | 27 | 5 |
| the_rift | left | DartMonkey | 0-1 | cov1 | 0.222 | 5/12 | 0.231 | +0.009 | 35 | 5 |
| the_rift | left | TackTower | 0-0 | cov1 | 0.282 | 2/12 | 0.289 | +0.008 | 28 | 2 |
| the_rift | left | TackTower | 1-0 | cov1 | 0.310 | 3/12 | 0.366 | +0.056 | 34 | 3 |
| the_rift | right | Bloonchipper | 0-0 | book | 0.382 | 3/12 | 0.392 | +0.010 | 40 | 3 |
| the_rift | right | Bloonchipper | 1-0 | book | 0.528 | 4/12 | 0.555 | +0.027 | 27 | 4 |
| the_rift | right | MonkeyApprentice | 0-0 | book | 0.271 | 11/13 | 0.294 | +0.022 | 70 | 6 |
| the_rift | right | MonkeyApprentice | 0-1 | book | 0.627 | 4/13 | 0.638 | +0.011 | 30 | 9 |
| the_rift | right | DartMonkey | 0-0 | cov1 | 0.113 | 4/12 | 0.121 | +0.008 | 47 | 4 |
| the_rift | right | DartMonkey | 0-1 | cov1 | 0.226 | 4/12 | 0.238 | +0.012 | 40 | 4 |
| the_rift | right | TackTower | 0-0 | cov1 | 0.273 | 2/12 | 0.282 | +0.009 | 31 | 2 |
| the_rift | right | TackTower | 1-0 | cov1 | 0.319 | 3/12 | 0.379 | +0.060 | 31 | 3 |
| offside | left | Bloonchipper | 0-0 | book | 0.351 | 4/13 | 0.398 | +0.047 | 48 | 9 |
| offside | left | Bloonchipper | 1-0 | book | 0.430 | 5/13 | 0.577 | +0.147 | 40 | 4 |
| offside | left | MonkeyApprentice | 0-0 | book | 0.275 | 6/13 | 0.307 | +0.032 | 62 | 8 |
| offside | left | MonkeyApprentice | 0-1 | book | 0.610 | 4/13 | 0.640 | +0.030 | 45 | 6 |
| offside | left | DartMonkey | 0-0 | cov1 | 0.102 | 6/12 | 0.117 | +0.016 | 40 | 6 |
| offside | left | DartMonkey | 0-1 | cov1 | 0.199 | 8/12 | 0.226 | +0.027 | 40 | 8 |
| offside | left | TackTower | 0-0 | cov1 | 0.207 | 9/12 | 0.256 | +0.049 | 159 | 9 |
| offside | left | TackTower | 1-0 | cov1 | 0.237 | 11/12 | 0.345 | +0.108 | 140 | 11 |
| offside | right | Bloonchipper | 0-0 | book | 0.351 | 6/13 | 0.398 | +0.047 | 48 | 7 |
| offside | right | Bloonchipper | 1-0 | book | 0.430 | 7/13 | 0.564 | +0.134 | 41 | 5 |
| offside | right | MonkeyApprentice | 0-0 | book | 0.275 | 6/12 | 0.320 | +0.046 | 50 | 7 |
| offside | right | MonkeyApprentice | 0-1 | book | 0.616 | 4/12 | 0.639 | +0.023 | 64 | 5 |
| offside | right | DartMonkey | 0-0 | cov1 | 0.102 | 6/12 | 0.117 | +0.016 | 40 | 6 |
| offside | right | DartMonkey | 0-1 | cov1 | 0.199 | 8/12 | 0.222 | +0.023 | 40 | 8 |
| offside | right | TackTower | 0-0 | cov1 | 0.194 | 9/12 | 0.260 | +0.066 | 161 | 9 |
| offside | right | TackTower | 1-0 | cov1 | 0.229 | 11/12 | 0.345 | +0.116 | 161 | 11 |
| shipwreck | left | Bloonchipper | 0-0 | book | 0.438 | 2/13 | 0.662 | +0.224 | 84 | 8 |
| shipwreck | left | Bloonchipper | 1-0 | book | 0.628 | 2/13 | 0.753 | +0.125 | 84 | 5 |
| shipwreck | left | MonkeyApprentice | 0-0 | book | 0.421 | 1/13 | 0.421 | +0.000 | 0 | 7 |
| shipwreck | left | MonkeyApprentice | 0-1 | book | 0.705 | 1/13 | 0.705 | +0.000 | 0 | 10 |
| shipwreck | left | DartMonkey | 0-0 | cov1 | 0.121 | 2/12 | 0.205 | +0.084 | 90 | 2 |
| shipwreck | left | DartMonkey | 0-1 | cov1 | 0.225 | 3/12 | 0.398 | +0.173 | 90 | 3 |
| shipwreck | left | TackTower | 0-0 | cov1 | 0.222 | 2/12 | 0.224 | +0.003 | 56 | 2 |
| shipwreck | left | TackTower | 1-0 | cov1 | 0.292 | 1/12 | 0.292 | +0.000 | 0 | 1 |
| shipwreck | right | Bloonchipper | 0-0 | book | 0.422 | 3/13 | 0.681 | +0.258 | 88 | 7 |
| shipwreck | right | Bloonchipper | 1-0 | book | 0.603 | 2/13 | 0.763 | +0.160 | 88 | 5 |
| shipwreck | right | MonkeyApprentice | 0-0 | book | 0.421 | 1/12 | 0.421 | +0.000 | 0 | 7 |
| shipwreck | right | MonkeyApprentice | 0-1 | book | 0.696 | 1/12 | 0.696 | +0.000 | 0 | 8 |
| shipwreck | right | DartMonkey | 0-0 | cov1 | 0.121 | 2/12 | 0.209 | +0.088 | 91 | 2 |
| shipwreck | right | DartMonkey | 0-1 | cov1 | 0.225 | 5/12 | 0.373 | +0.148 | 91 | 5 |
| shipwreck | right | TackTower | 0-0 | cov1 | 0.214 | 2/12 | 0.224 | +0.010 | 60 | 2 |
| shipwreck | right | TackTower | 1-0 | cov1 | 0.293 | 1/12 | 0.293 | +0.000 | 0 | 1 |
| hydro_dam | left | Bloonchipper | 0-0 | book | 0.318 | 9/12 | 0.382 | +0.065 | 226 | 10 |
| hydro_dam | left | Bloonchipper | 1-0 | book | 0.402 | 9/12 | 0.462 | +0.060 | 142 | 10 |
| hydro_dam | left | MonkeyApprentice | 0-0 | book | 0.227 | 2/13 | 0.231 | +0.004 | 12 | 6 |
| hydro_dam | left | MonkeyApprentice | 0-1 | book | 0.433 | 5/13 | 0.532 | +0.098 | 48 | 3 |
| hydro_dam | left | DartMonkey | 0-0 | cov1 | 0.093 | 4/12 | 0.101 | +0.008 | 20 | 4 |
| hydro_dam | left | DartMonkey | 0-1 | cov1 | 0.174 | 2/12 | 0.190 | +0.016 | 20 | 2 |
| hydro_dam | left | TackTower | 0-0 | cov1 | 0.120 | 1/12 | 0.120 | +0.000 | 0 | 1 |
| hydro_dam | left | TackTower | 1-0 | cov1 | 0.144 | 1/12 | 0.144 | +0.000 | 0 | 1 |
| hydro_dam | right | Bloonchipper | 0-0 | book | 0.318 | 8/12 | 0.386 | +0.068 | 225 | 10 |
| hydro_dam | right | Bloonchipper | 1-0 | book | 0.402 | 8/12 | 0.458 | +0.056 | 125 | 9 |
| hydro_dam | right | MonkeyApprentice | 0-0 | book | 0.222 | 4/13 | 0.231 | +0.009 | 12 | 6 |
| hydro_dam | right | MonkeyApprentice | 0-1 | book | 0.421 | 5/13 | 0.501 | +0.080 | 59 | 2 |
| hydro_dam | right | DartMonkey | 0-0 | cov1 | 0.093 | 4/12 | 0.101 | +0.008 | 21 | 4 |
| hydro_dam | right | DartMonkey | 0-1 | cov1 | 0.183 | 2/12 | 0.187 | +0.004 | 218 | 2 |
| hydro_dam | right | TackTower | 0-0 | cov1 | 0.111 | 1/12 | 0.111 | +0.000 | 0 | 1 |
| hydro_dam | right | TackTower | 1-0 | cov1 | 0.136 | 1/12 | 0.136 | +0.000 | 0 | 1 |

## 3. Pierce along the track (the user's example)

**Planted case** (`test_pierce_parallel_spot_beats_perpendicular_at_equal_coverage`): the_rift left, Dart Monkey,
First targeting. The two spots get equal coverage from the book's heuristic (133.6 vs 133.1):

- A (56, 208): a parallel spot. The First target leaves the range circle along a straight run, so the dart flies
  along the track.
- B (128, 272): a perpendicular spot. The route leaves the circle across the line of fire.

| Dart stage | pierce | score A - score B |
|---|---|---|
| 0-0 | 1 | +0.020 |
| 0-1 | 2 | +0.040 |
| 0-2 | 5 | +0.195 |
| 0-3 | Spike-o-pult | +0.226 |

The lead grows with pierce, as the user said. At 0-2, A pops 53 of 93 RBE of the spaced stream and B pops 17. The
test asserts a gap above 0.1 at 0-2 and more than three times the pierce-1 gap.

**The same effect over whole maps.** On the left side of 5 maps, every legal centre on a 8-px grid was scored for
the Dart against the spaced eco stream. Each centre's line of fire was measured as |cos| between (tower -> the
sent route's last in-range sample, the First target) and the route tangent there. Pairs at equal coverage (±3%):
A has |cos| > 0.9 (parallel), B has |cos| < 0.5 (across). Wins of A / wins of B:

| map | pairs | pierce 1 (0-0) | pierce 5 (0-2) | 0-3 |
|---|---|---|---|---|
| park | 202 | 94 / 96 | 130 / 62 | 104 / 86 |
| offside | 486 | 277 / 129 | 340 / 116 | 361 / 110 |
| the_rift | 406 | 268 / 91 | 349 / 47 | 326 / 71 |
| shipwreck | 73 | 62 / 5 | 68 / 4 | 61 / 10 |
| mondrian | 104 | 48 / 40 | 58 / 42 | 47 / 51 |

The mean gain of A at 0-2 is +0.13 on the_rift and +0.14 on shipwreck, against +0.015 and +0.04 at pierce 1.
"Parallel" means the line of fire at the moment of the shot. It does not mean "on the straight's extension beyond a
corner". Mondrian (a rectilinear map) shows the difference. Take spots just past the end of the long x = 60
straight and spots beside it at equal coverage, against the grouped eco stream. The spots past the end lost every
pair from pierce 1 to pierce 5 (B won 164-187 of 187), and won only with the 0-3 Spike-o-pult (134 to 49). With
First targeting, a tower beside a straight also fires nearly along it, because the leading bloon sits at the end of
the chord. The engine sees this. A hand rule would have got it wrong.

## 4. Determinism and robustness

- **Deterministic**: equal inline twice and inline vs a 2-worker spawn pool (`test_scores_equal_across_workers`;
  every job is self-contained, results in job order).
- **No timing noise**: the same candidates with the probe started 0, 7, 17, 29, 41 or 53 ticks later give
  bit-identical scores on 5 rows (a tower holds fire until a target appears). So one start offset is enough.
- **Spatial roughness**: the best spot of a compare row beats its legal neighbours at ±4 / ±8 px by 0.008 in the
  median and 0.031 at p90 (`simscore.ROUGHNESS` = 0.03). Where the best beats the reference by more than 0.02,
  169 of 186 neighbours of the best spot still beat the reference, so the preferred area is real. The exact pixel
  inside it is not.

## 5. Limits of v1 (what the scores do not see yet)

1. **One tower alone.** There are no other towers (synergy, a Glue in front of the damage, the chip taking the
   wizard's spot) and no farms competing for ground. `book_sim.json` handles overlaps (§6) but not synergy. Next
   step: score a candidate with the line's earlier towers standing (the probe state takes any `TowerSpec` list).
2. **Sent route only.** Probes are sends, so they walk `BloonSendPath`. Natural waves are not probed, and on park
   the natural route is the same track walked the other way. The book weights the natural route at 50%, which
   alone can explain part of the park disagreement. Next: a natural-round probe (start round R with
   `natural_waves="from_round"` and stop at the next round start).
3. **Candidates come from the coverage top-k.** A spot outside the coverage top 12 is never tried. The simulated
   best already sits 9th or lower by coverage in 28 of 80 rows, so better spots very likely lie outside the list.
   Cheap fix: score every legal centre on an 8-px grid. That is ~550 spots x 3 probes per stage, about 1 s on 4
   workers.
4. **Default targeting only in the comparison.** `score_spots(targeting=...)` scores any mode. On the planted pairs,
   Close instead of First moved the A - B gap by 0.00 to 0.09 (shipwreck at 0-2 the most), so targeting x spot
   is worth searching. It has not been searched.
5. **Probe set is hand-picked.** No camo or lead, the regrow rush is opt-in (§1), and MOAB starts at 3 tiers. The
   weights (1 / 1 / 0.5 / 0.5, held 1 vs clear 0.25) have not been tuned against outcomes.
6. **Only Bloonchipper and Monkey Apprentice have book spots.** Dart and Tack are compared with the coverage-best
   centre. The other towers the task lists are in no loadout we store. The scorer runs on every native tower (all
   loadout towers are native now), so add them to `simscore.COMPARE_TOWERS` when a loadout uses them.

## 6. The opt-in switch (for the planner owner)

    python -m bloonsim.maps_ai.book build --simscore [--maps park,...] [--workers 4] [--k 12]

This writes `bloonsim/maps_ai/book_sim.json` and never touches `book.json`. On the given maps (default: the five
competitive maps), the first spot of each meta defence tower type (chip1, wiz1) is a simulated spot. Each spot is
scored over the tower's 0-0 and first-upgrade stages (summed; candidates are the union of both stages' coverage
top-12 and the book spot). The two towers must not overlap, so among each tower's ranked spots the non-overlapping
assignment with the highest total score is taken. On shipwreck this swaps the two: the chip takes the wizard's book
spot, and the wizard moves next to the chip's old spot. The rest of the build is re-planned around those spots by
`plan_layout(occupied=...)`. All other maps keep their `book.json` entries. `validate_book` passes (0 problems),
and 20 of 20 first spots moved (1,542 forks, a few seconds). `book_sim.json["simscore"]["picks"]` lists, per map /
side / tower, the chosen spot and its summed score next to the book spot and its score.

Nothing reads it by default. The default book, the stored lines (`decision/plans/*.json`, whose `book_slot`s index
`book.json`) and the scripted players are unchanged. To use it:

- scripted / line players: `ScriptedPlayer(cfg, book=load_book(BOOK_SIM_PATH))`. `LinePlayer(line, book=...)`
  passes the same keyword through to `ScriptedPlayer.__init__`, and `LineMixin.reset` reads the same `_book`, so a
  `book_slot` then indexes the simulated book's spots of that type. `SearchPlayer.__init__` has no `book` keyword
  (`decision/player.py`, not edited here). Until it gets one, set `player._book = load_book(BOOK_SIM_PATH)` before
  the match starts;
- `decision/reactions.py` (the defender's placement candidates) calls `load_book()` directly. It would need the
  same path to stay consistent;
- a stored line's `book_slot` choices were searched against `book.json` spots. With `book_sim.json`, slot 0 of a
  type is a different place, so re-search the line (one map at a time, the planner owner's job) before comparing.

## 7. Recommendation for the planner

1. **Bloonchipper first.** The book chip spot is behind the simulated best by more than the roughness on 16 of 20
   rows (mean +0.11), the largest and most consistent gap. Try `book_sim.json` for chip1 on park and shipwreck
   first. Those are the rows with the largest gaps (+0.17 to +0.26).
2. **Wizard: leave the book until the scorer sees the full board.** Its book spots are within ~0.03 of the best on
   half the rows.
3. **Measure the switch in the wave's one evaluation, not per branch**: book vs book_sim, paired, on the five
   competitive maps against the best-response rusher (`docs/AGENT_RULES.md` §1). No match was run on this branch.
4. **Next scorer steps, in order**: the line's earlier towers standing in the probe (limit 1), a natural-wave probe
   (limit 2), a full-grid candidate set (limit 3), then position mutations in `decision/planner.py` scored by this
   module (ROADMAP D10: "searched by the planner as positions"). The fork is ~4 ms, so the planner can afford a
   few hundred spot forks per map side offline.

## 8. Reproduce

    python -m bloonsim.maps_ai.simscore compare --workers 4 --out docs/decision/results/placement_simscore_2026-10-19.json
    python -m bloonsim.maps_ai.simscore score the_rift left DartMonkey --seq 11      # one stage's candidates
    python -m bloonsim.maps_ai.book build --simscore                                 # book_sim.json
    python -m pytest tests/maps_ai/test_simscore.py -q
