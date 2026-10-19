# Simulated-damage spot scores vs the opening book (2026-10-19, branch `place-sim`, v2)

Task: `docs/backlog/FEATURE_QUEUE.md` §5 / `docs/ROADMAP.md` D10. The user's requirement: placements "are
extremely important in high level play due to tower specific behaviors such as piercing bloons into the direction
of the track in parallel". Until now every spot came from a geometric path-coverage score (`maps_ai/spots.py`, the
book `maps_ai/book.json`). This note describes the scorer that uses the real engine instead, compares it with the
book on the five competitive maps, and says what the planner owner can switch on.

Code: `bloonsim/maps_ai/simscore.py`. Results: `docs/decision/results/placement_simscore_2026-10-19.json` (one
summary file; v2 overwrote v1). Tests: `tests/maps_ai/test_simscore.py`.

v2 (coordinator's list, in order):

1. the line's earlier towers stand in the probe;
2. a natural-wave probe, weighted 50 % like the book;
3. full 8 px grid candidates;
4. a targeting search per spot, with the mode stored in `book_sim.json`;
5. camo and lead probes.

All five are in. §2 shows what (5) found.

## 1. Method

**One probe fork** runs the line's towers on an empty field against one fixed probe. It uses the full-tick C++
engine (`fast.rollout.Rollout`, strict native: a Python fallback tick raises).

- **State** (`match.scenario.build_state`):
  - the defender (player 0) is on the requested side with the line's earlier placements;
  - each earlier tower has the upgrades the build buys before this place step;
  - then comes the new tower at the candidate spot, with its upgrade stage and targeting mode;
  - the defender has 10^6 lives, so leaks never end the fork.
- **Sent probes**: there are no natural waves. Both fields sit "between rounds" (`completed_at` set), so no next
  round is scheduled and the weapons stay armed.
  - The attacker buys the probe's sends with unlimited cash as soon as the queue mirror has a slot. Network latency
    and the 5-slot queue are real.
  - A `queue_full` race is retried on the next tick. Any other rejected send is a hard error. That rule caught
    camo, which cannot be sent before round 9 (`modifier_locked`).
  - Cleared = nothing sent is queued, in flight or alive.
- **Natural probes**: the probe round's natural waves (`rounds.start_round`) run on the defender's field. They walk
  the natural routes with the map's spawn pattern.
  - On park the natural route is the sent track walked the other way.
  - `start_round` also schedules a failsafe next-round timer (`hw + 10 + r` s), so the scorer removes it. A
    never-finishing dummy wave keeps the round from completing, so no completion path schedules the next round
    either.
  - Cleared = the spawn window is over and `Sim.n_bloons` is 0.
  - Test: an empty field leaks exactly the round's RBE.
- **Measured**: lives lost, RBE sent / leaked, pops, leaks, ticks to the clear.

**Probes** (the rush lattice's threat classes in `decision/rushes.py`, as fixed catalogue compositions, plus two
natural rounds):

| probe | round | content | RBE | weight |
|---|---|---|---|---|
| eco_grouped | 8 | 4 RedGroup1, 4 BlueGroup1, 2 GreenGroup1 | 110 | 1.0 |
| eco_spaced | 8 | 4 BlueSpaced1, 3 PinkSpaced1 | 93 | 1.0 |
| rush_ceramic | 18 | 4 CeramicGroup1, 3 RainbowGroup1 | 839 | 0.5 |
| moab | 20 | 1 MOABGroup1 (from 3 bought tiers) | 616 | 0.5 |
| camo (Wizard, Ninja) | 12 | 4 RedGroup1+c, 4 BlueGroup1+c, 2 GreenGroup1+c | 110 | 0.5 |
| lead (Wizard, Chipper) | 12 | 4 LeadSpaced1 | 184 | 0.5 |
| natural_r8 | 8 | the round's natural waves | 91 on park | 1.0 |
| natural_r16 | 16 | the round's natural waves (20 zebras on park) | 460 on park | 0.5 |
| rush_regrow (opt-in) | 18 | 3 RainbowGroup1+r | | 0 |

**Score** (weights are AI tuning). For each probe p, compared with the same probe on the empty field:

    held_p  = 1 - lives_lost_p / lives_lost_empty_p
    clear_p = 1 - clear_ticks_p / clear_ticks_empty_p   if nothing leaked, else 0
    part    = sum_p w_p (1.0 held_p + 0.25 clear_p) / sum_p w_p     separately over the sent and the natural probes
    score   = 0.5 part_sent + 0.5 part_natural                     (0 .. 1.25)

The 0.5 is the book's `sent_share`, so a map is scored in both directions.

- **Uninformative probes are dropped.** A probe whose outcome (lives lost, clear ticks) is the same at every scored
  spot of a stage says nothing about the spot, so it leaves that stage's score (`dropped` in the JSON).
- **The regrow rush is opt-in.** A lone tower that pops part of a regrow rainbow lets every child regrow, so it
  leaks more than the empty field (950 to 1,200 lives against 839). Scored in isolation, that rewards spots that
  barely touch the rush.

**Candidates and passes** (one pool run per pass over all tasks):

1. Every free legal centre on an 8 px grid is scored at the default targeting. Free means it overlaps no standing
   tower. The grid is thinned to 20 px apart in coverage order. The book spot is always added. With pass 2, that is
   21 to 127 scored spots per task.
2. The 8 px neighbours of the 3 best spots are scored too.
3. The best 6 spots and the book spot are scored in every targeting mode the tower allows among First / Last /
   Strong / Close. A spot scores at its best mode.

**Lines.** The comparison scores the first 4 defence placements of the map's line:
- park and the_rift use their stored line (`decision/plans/<map>.json`; its `book_slot`s pick the book spots);
- the other maps use the meta build.

With chip1, wiz1, wiz2 and wiz3, step k is scored with steps 1..k-1 standing at their book spots and with the
upgrades the line buys before step k. Each step is scored at two stages: placed (0-0) and after its first upgrade
(Chipper 1-0, Wizard 0-1). The reference is the book spot at the tower's default mode, which is what the bot plays
today. Dart (0-1) and Tack (1-0) from the `easy` loadout are also scored alone on the empty field. They are not in
the book, so their reference is the coverage-best free centre (`cov1`).

**Cost.** The comparison was 72,260 forks and 101 M ticks, about 70 s on 4 workers. The sequential `book_sim`
picks were 54,696 forks and 79 M ticks, under a minute. No match was run.

## 2. Results

Aggregate (all 5 maps x 2 sides). "ref behind by > 0.03": 0.03 is the measured local roughness of the score surface
(the best spot vs its neighbours 4 to 8 px away: median 0.008, p90 0.031), so smaller gaps are not reliable. The
last column is the gain from changing only the mode at the book spot.

| step | tower | stage | rows | ref not best | ref behind by > 0.03 | mean gain | max gain | mean dist px | best mode not default | mean gain of targeting alone at ref |
|---|---|---|---|---|---|---|---|---|---|---|
| chip1 | Bloonchipper | 0-0 | 10 | 10 | 10 | +0.166 | +0.259 | 58 | 10 | +0.075 |
| chip1 | Bloonchipper | first upgrade | 10 | 10 | 9 | +0.117 | +0.177 | 56 | 8 | +0.042 |
| wiz1 | MonkeyApprentice | 0-0 | 10 | 10 | 3 | +0.025 | +0.063 | 91 | 1 | +0.004 |
| wiz1 | MonkeyApprentice | first upgrade | 10 | 9 | 2 | +0.025 | +0.058 | 80 | 2 | +0.004 |
| wiz2 | MonkeyApprentice | 0-0 | 10 | 10 | 4 | +0.024 | +0.040 | 67 | 2 | +0.007 |
| wiz2 | MonkeyApprentice | first upgrade | 10 | 10 | 0 | +0.021 | +0.030 | 81 | 5 | +0.007 |
| wiz3 | MonkeyApprentice | 0-0 | 10 | 10 | 0 | +0.023 | +0.028 | 50 | 1 | +0.012 |
| wiz3 | MonkeyApprentice | first upgrade | 10 | 9 | 0 | +0.018 | +0.028 | 80 | 4 | +0.008 |
| DartMonkey | DartMonkey | 0-0 | 10 | 10 | 6 | +0.041 | +0.098 | 90 | 9 | +0.004 |
| DartMonkey | DartMonkey | first upgrade | 10 | 10 | 6 | +0.072 | +0.181 | 113 | 4 | +0.006 |
| TackTower | TackTower | 0-0 | 10 | 9 | 2 | +0.023 | +0.061 | 116 | 0 | +0.000 |
| TackTower | TackTower | first upgrade | 10 | 9 | 4 | +0.021 | +0.055 | 73 | 0 | +0.000 |

Readings:

- **Bloonchipper (chip1): the book spot is wrong on every row.** It is behind by more than the roughness on 19 of
  20 rows: mean gain +0.17 at 0-0 and +0.12 at 1-0.
  - About half of the gain is targeting. The default First is never the Chipper's best mode at 0-0: Strong wins on
    all 10 rows, and on 6 of 10 at 1-0. At the book spot, changing only the mode gains +0.075.
  - The other half is the spot. On park left at 1-0, the book spot (126, 146) stops 49 of 110 RBE of the grouped
    eco stream, 69 of 93 of the spaced one, and 83 of 91 of natural round 8. The simulated spot (120, 248) on Close
    stops 69, 93 and 91.
  - The Chipper's lead probe was dropped everywhere: at 0-0 and 1-0 it pops no lead.
- **Wizard (wiz1-wiz3): the book is close.** The mean gain is +0.02 to +0.025, and the book is behind by more than
  the roughness on only 9 of 60 rows:
  - wiz1 on offside left (0-0) and on hydro_dam (both sides, both stages), up to +0.063;
  - wiz2 at 0-0 on park left, offside right and shipwreck (both sides). Targeting adds almost nothing at the book spot (+0.004 to +0.012).
  - The camo probe was dropped on all 60 Wizard rows: the 0-0 and 0-1 Apprentice pops no camo. So the camo probe
    only matters once a Wizard upgrade or a Ninja that sees camo is in the loadout. The lead probe ranks Wizard spots
    (it pops lead).
- **Standing towers matter.** Once chip1 stands, many wiz1 spots hold the eco probes fully. wiz1 scores are
  0.56-0.80 (0.70-0.80 on park), and the ranking is decided by the natural rounds, the ceramic rush and clear times. That is synergy
  and ground competition, which v1 could not see.
- **Dart / Tack:** the coverage-best free centre is not the simulated best on 38 of 40 rows. The gaps are larger
  for the Dart: +0.04 at 0-0 and +0.07 at 0-1, up to +0.18 on shipwreck. The Tack's only mode is AnyInRange, so
  there is no targeting search for it.
- **The opt-in book** (`book_sim.json`, §4): 33 of 40 step spots moved off the book. 24 of the 40 picks use a
  non-default mode: Strong 17, Close 4, Last 3, First 16. The Chipper takes Strong on all 10 sides.

Planted pierce case (`test_pierce_parallel_spot_beats_perpendicular_at_equal_coverage`, sent probes only): the_rift
left, Dart, First targeting. The coverage heuristic rates the two spots equal (133.6 vs 133.1):

- A (56, 208) fires along a straight run;
- B (128, 272) fires across the track.

| Dart stage | pierce | A - B |
|---|---|---|
| 0-0 | 1 | +0.020 |
| 0-1 | 2 | +0.040 |
| 0-2 | 5 | +0.195 |
| 0-3 | Spike-o-pult | +0.226 |

Over whole maps, pairs at equal coverage (±3 %) were compared: A has the First target's line of fire within 25° of
the track, B more than 60° across it. The parallel spot wins more often as pierce grows. On the_rift, wins of A /
wins of B were 268 / 91 at pierce 1 and 349 / 47 at pierce 5; on shipwreck, 62 / 5 and 68 / 4 (v1 study,
spaced-stream probe). "Parallel" is the line of fire at the moment of the shot, not the straight's extension
beyond a corner. On mondrian, spots just past the end of a long straight lost to spots beside it up to pierce 5,
because with First targeting a tower beside a straight already fires nearly along it.

Robustness:
- **Deterministic** inline and on a spawn pool.
- **No timing noise**: starting the probe 0 to 53 ticks later gives identical scores, because towers hold fire
  until a target appears.
- **Spatial roughness ~0.03** (see above).

## 3. Full table

ref = book (line steps) or cov1 (singles); ref score = the reference at the default mode; best = best spot at its
best mode; dist = px between the two spots. Generated by `python -m bloonsim.maps_ai.simscore compare`.

| map | side | step | tower | stage | ref | ref score | ref rank | best score | best mode | gain | dist px |
|---|---|---|---|---|---|---|---|---|---|---|---|
| park | left | chip1 | Bloonchipper | 0-0 | book | 0.429 | 60/105 | 0.640 | Strong | +0.210 | 118 |
| park | left | chip1 | Bloonchipper | 1-0 | book | 0.564 | 56/105 | 0.707 | Close | +0.143 | 102 |
| park | right | chip1 | Bloonchipper | 0-0 | book | 0.429 | 59/99 | 0.640 | Strong | +0.210 | 118 |
| park | right | chip1 | Bloonchipper | 1-0 | book | 0.564 | 54/99 | 0.707 | Close | +0.143 | 102 |
| park | left | wiz1 | MonkeyApprentice | 0-0 | book | 0.701 | 8/107 | 0.717 | First | +0.016 | 131 |
| park | left | wiz1 | MonkeyApprentice | 0-1 | book | 0.777 | 21/107 | 0.795 | First | +0.018 | 80 |
| park | right | wiz1 | MonkeyApprentice | 0-0 | book | 0.698 | 9/95 | 0.715 | First | +0.017 | 31 |
| park | right | wiz1 | MonkeyApprentice | 0-1 | book | 0.771 | 34/95 | 0.797 | First | +0.026 | 108 |
| park | left | wiz2 | MonkeyApprentice | 0-0 | book | 0.835 | 73/103 | 0.874 | First | +0.039 | 63 |
| park | left | wiz2 | MonkeyApprentice | 0-1 | book | 0.873 | 36/103 | 0.897 | First | +0.024 | 70 |
| park | right | wiz2 | MonkeyApprentice | 0-0 | book | 0.850 | 39/97 | 0.874 | First | +0.024 | 160 |
| park | right | wiz2 | MonkeyApprentice | 0-1 | book | 0.868 | 40/97 | 0.895 | Strong | +0.027 | 160 |
| park | left | wiz3 | MonkeyApprentice | 0-0 | book | 0.907 | 27/106 | 0.927 | First | +0.019 | 32 |
| park | left | wiz3 | MonkeyApprentice | 0-1 | book | 0.916 | 43/106 | 0.941 | Close | +0.024 | 154 |
| park | right | wiz3 | MonkeyApprentice | 0-0 | book | 0.919 | 11/95 | 0.937 | First | +0.018 | 64 |
| park | right | wiz3 | MonkeyApprentice | 0-1 | book | 0.934 | 5/95 | 0.954 | First | +0.020 | 125 |
| park | left | DartMonkey | DartMonkey | 0-0 | cov1 | 0.126 | 41/104 | 0.175 | Last | +0.049 | 155 |
| park | left | DartMonkey | DartMonkey | 0-1 | cov1 | 0.243 | 42/104 | 0.327 | First | +0.084 | 155 |
| park | right | DartMonkey | DartMonkey | 0-0 | cov1 | 0.126 | 43/98 | 0.177 | Last | +0.050 | 132 |
| park | right | DartMonkey | DartMonkey | 0-1 | cov1 | 0.243 | 43/98 | 0.330 | First | +0.087 | 144 |
| park | left | TackTower | TackTower | 0-0 | cov1 | 0.253 | 13/100 | 0.269 | AnyInRange | +0.016 | 136 |
| park | left | TackTower | TackTower | 1-0 | cov1 | 0.334 | 3/100 | 0.340 | AnyInRange | +0.006 | 113 |
| park | right | TackTower | TackTower | 0-0 | cov1 | 0.253 | 8/93 | 0.273 | AnyInRange | +0.020 | 162 |
| park | right | TackTower | TackTower | 1-0 | cov1 | 0.326 | 4/93 | 0.337 | AnyInRange | +0.011 | 8 |
| the_rift | left | chip1 | Bloonchipper | 0-0 | book | 0.441 | 17/120 | 0.530 | Strong | +0.089 | 14 |
| the_rift | left | chip1 | Bloonchipper | 1-0 | book | 0.580 | 21/120 | 0.613 | Strong | +0.033 | 26 |
| the_rift | right | chip1 | Bloonchipper | 0-0 | book | 0.452 | 9/118 | 0.530 | Strong | +0.078 | 0 |
| the_rift | right | chip1 | Bloonchipper | 1-0 | book | 0.592 | 14/118 | 0.613 | Strong | +0.021 | 11 |
| the_rift | left | wiz1 | MonkeyApprentice | 0-0 | book | 0.686 | 21/109 | 0.704 | First | +0.017 | 100 |
| the_rift | left | wiz1 | MonkeyApprentice | 0-1 | book | 0.770 | 20/109 | 0.792 | First | +0.022 | 100 |
| the_rift | right | wiz1 | MonkeyApprentice | 0-0 | book | 0.682 | 27/109 | 0.709 | First | +0.027 | 99 |
| the_rift | right | wiz1 | MonkeyApprentice | 0-1 | book | 0.773 | 19/109 | 0.796 | First | +0.023 | 90 |
| the_rift | left | wiz2 | MonkeyApprentice | 0-0 | book | 0.851 | 4/108 | 0.859 | First | +0.009 | 39 |
| the_rift | left | wiz2 | MonkeyApprentice | 0-1 | book | 0.873 | 7/108 | 0.887 | First | +0.013 | 8 |
| the_rift | right | wiz2 | MonkeyApprentice | 0-0 | book | 0.852 | 4/109 | 0.855 | First | +0.003 | 61 |
| the_rift | right | wiz2 | MonkeyApprentice | 0-1 | book | 0.866 | 7/109 | 0.875 | First | +0.009 | 87 |
| the_rift | left | wiz3 | MonkeyApprentice | 0-0 | book | 0.898 | 85/120 | 0.924 | First | +0.026 | 87 |
| the_rift | left | wiz3 | MonkeyApprentice | 0-1 | book | 0.916 | 38/120 | 0.939 | First | +0.024 | 87 |
| the_rift | right | wiz3 | MonkeyApprentice | 0-0 | book | 0.901 | 64/115 | 0.925 | First | +0.024 | 48 |
| the_rift | right | wiz3 | MonkeyApprentice | 0-1 | book | 0.918 | 38/115 | 0.944 | Strong | +0.026 | 82 |
| the_rift | left | DartMonkey | DartMonkey | 0-0 | cov1 | 0.127 | 21/113 | 0.140 | Last | +0.013 | 29 |
| the_rift | left | DartMonkey | DartMonkey | 0-1 | cov1 | 0.252 | 14/113 | 0.269 | First | +0.016 | 33 |
| the_rift | right | DartMonkey | DartMonkey | 0-0 | cov1 | 0.127 | 20/112 | 0.140 | Last | +0.013 | 36 |
| the_rift | right | DartMonkey | DartMonkey | 0-1 | cov1 | 0.246 | 20/112 | 0.273 | Strong | +0.027 | 43 |
| the_rift | left | TackTower | TackTower | 0-0 | cov1 | 0.284 | 3/114 | 0.295 | AnyInRange | +0.011 | 11 |
| the_rift | left | TackTower | TackTower | 1-0 | cov1 | 0.348 | 5/114 | 0.385 | AnyInRange | +0.037 | 33 |
| the_rift | right | TackTower | TackTower | 0-0 | cov1 | 0.276 | 1/111 | 0.276 | AnyInRange | +0.000 | 0 |
| the_rift | right | TackTower | TackTower | 1-0 | cov1 | 0.353 | 4/111 | 0.387 | AnyInRange | +0.034 | 33 |
| offside | left | chip1 | Bloonchipper | 0-0 | book | 0.383 | 43/126 | 0.570 | Strong | +0.187 | 58 |
| offside | left | chip1 | Bloonchipper | 1-0 | book | 0.497 | 37/126 | 0.674 | Strong | +0.177 | 63 |
| offside | right | chip1 | Bloonchipper | 0-0 | book | 0.383 | 46/127 | 0.570 | Strong | +0.187 | 58 |
| offside | right | chip1 | Bloonchipper | 1-0 | book | 0.497 | 40/127 | 0.674 | Strong | +0.177 | 63 |
| offside | left | wiz1 | MonkeyApprentice | 0-0 | book | 0.633 | 42/122 | 0.697 | First | +0.063 | 115 |
| offside | left | wiz1 | MonkeyApprentice | 0-1 | book | 0.764 | 32/122 | 0.786 | First | +0.022 | 108 |
| offside | right | wiz1 | MonkeyApprentice | 0-0 | book | 0.673 | 17/122 | 0.695 | First | +0.022 | 106 |
| offside | right | wiz1 | MonkeyApprentice | 0-1 | book | 0.764 | 30/122 | 0.789 | First | +0.025 | 103 |
| offside | left | wiz2 | MonkeyApprentice | 0-0 | book | 0.830 | 51/125 | 0.858 | First | +0.027 | 107 |
| offside | left | wiz2 | MonkeyApprentice | 0-1 | book | 0.864 | 21/125 | 0.889 | First | +0.026 | 85 |
| offside | right | wiz2 | MonkeyApprentice | 0-0 | book | 0.822 | 61/126 | 0.854 | First | +0.032 | 89 |
| offside | right | wiz2 | MonkeyApprentice | 0-1 | book | 0.849 | 53/126 | 0.876 | Strong | +0.027 | 83 |
| offside | left | wiz3 | MonkeyApprentice | 0-0 | book | 0.902 | 18/124 | 0.923 | First | +0.021 | 65 |
| offside | left | wiz3 | MonkeyApprentice | 0-1 | book | 0.924 | 5/124 | 0.931 | First | +0.007 | 78 |
| offside | right | wiz3 | MonkeyApprentice | 0-0 | book | 0.892 | 48/125 | 0.917 | First | +0.024 | 98 |
| offside | right | wiz3 | MonkeyApprentice | 0-1 | book | 0.932 | 1/125 | 0.932 | First | +0.000 | 0 |
| offside | left | DartMonkey | DartMonkey | 0-0 | cov1 | 0.113 | 33/122 | 0.151 | Last | +0.038 | 64 |
| offside | left | DartMonkey | DartMonkey | 0-1 | cov1 | 0.226 | 31/122 | 0.284 | Close | +0.057 | 64 |
| offside | right | DartMonkey | DartMonkey | 0-0 | cov1 | 0.113 | 37/123 | 0.153 | Strong | +0.040 | 69 |
| offside | right | DartMonkey | DartMonkey | 0-1 | cov1 | 0.215 | 41/123 | 0.281 | First | +0.066 | 62 |
| offside | left | TackTower | TackTower | 0-0 | cov1 | 0.247 | 25/119 | 0.306 | AnyInRange | +0.059 | 143 |
| offside | left | TackTower | TackTower | 1-0 | cov1 | 0.324 | 22/119 | 0.372 | AnyInRange | +0.047 | 125 |
| offside | right | TackTower | TackTower | 0-0 | cov1 | 0.246 | 26/120 | 0.307 | AnyInRange | +0.061 | 143 |
| offside | right | TackTower | TackTower | 1-0 | cov1 | 0.320 | 23/120 | 0.376 | AnyInRange | +0.055 | 125 |
| shipwreck | left | chip1 | Bloonchipper | 0-0 | book | 0.444 | 9/24 | 0.702 | Strong | +0.259 | 88 |
| shipwreck | left | chip1 | Bloonchipper | 1-0 | book | 0.611 | 7/24 | 0.753 | First | +0.142 | 88 |
| shipwreck | right | chip1 | Bloonchipper | 0-0 | book | 0.443 | 9/24 | 0.702 | Strong | +0.259 | 89 |
| shipwreck | right | chip1 | Bloonchipper | 1-0 | book | 0.605 | 7/24 | 0.753 | First | +0.148 | 89 |
| shipwreck | left | wiz1 | MonkeyApprentice | 0-0 | book | 0.734 | 3/23 | 0.741 | First | +0.007 | 8 |
| shipwreck | left | wiz1 | MonkeyApprentice | 0-1 | book | 0.788 | 1/23 | 0.788 | First | +0.000 | 0 |
| shipwreck | right | wiz1 | MonkeyApprentice | 0-0 | book | 0.723 | 6/21 | 0.733 | First | +0.010 | 8 |
| shipwreck | right | wiz1 | MonkeyApprentice | 0-1 | book | 0.776 | 5/21 | 0.789 | First | +0.013 | 106 |
| shipwreck | left | wiz2 | MonkeyApprentice | 0-0 | book | 0.835 | 16/26 | 0.870 | Last | +0.035 | 9 |
| shipwreck | left | wiz2 | MonkeyApprentice | 0-1 | book | 0.868 | 12/26 | 0.888 | Last | +0.020 | 92 |
| shipwreck | right | wiz2 | MonkeyApprentice | 0-0 | book | 0.821 | 19/23 | 0.862 | First | +0.040 | 4 |
| shipwreck | right | wiz2 | MonkeyApprentice | 0-1 | book | 0.873 | 5/23 | 0.893 | Close | +0.020 | 92 |
| shipwreck | left | wiz3 | MonkeyApprentice | 0-0 | book | 0.891 | 16/21 | 0.918 | First | +0.027 | 7 |
| shipwreck | left | wiz3 | MonkeyApprentice | 0-1 | book | 0.909 | 12/21 | 0.929 | First | +0.020 | 77 |
| shipwreck | right | wiz3 | MonkeyApprentice | 0-0 | book | 0.887 | 23/26 | 0.915 | Strong | +0.028 | 0 |
| shipwreck | right | wiz3 | MonkeyApprentice | 0-1 | book | 0.903 | 23/26 | 0.931 | First | +0.028 | 136 |
| shipwreck | left | DartMonkey | DartMonkey | 0-0 | cov1 | 0.124 | 14/25 | 0.222 | Last | +0.098 | 102 |
| shipwreck | left | DartMonkey | DartMonkey | 0-1 | cov1 | 0.237 | 12/25 | 0.419 | Strong | +0.181 | 96 |
| shipwreck | right | DartMonkey | DartMonkey | 0-0 | cov1 | 0.124 | 13/23 | 0.218 | Close | +0.094 | 96 |
| shipwreck | right | DartMonkey | DartMonkey | 0-1 | cov1 | 0.243 | 9/23 | 0.407 | Last | +0.164 | 96 |
| shipwreck | left | TackTower | TackTower | 0-0 | cov1 | 0.230 | 2/23 | 0.255 | AnyInRange | +0.025 | 8 |
| shipwreck | left | TackTower | TackTower | 1-0 | cov1 | 0.316 | 2/23 | 0.323 | AnyInRange | +0.007 | 8 |
| shipwreck | right | TackTower | TackTower | 0-0 | cov1 | 0.230 | 2/23 | 0.253 | AnyInRange | +0.023 | 8 |
| shipwreck | right | TackTower | TackTower | 1-0 | cov1 | 0.316 | 2/23 | 0.325 | AnyInRange | +0.009 | 8 |
| hydro_dam | left | chip1 | Bloonchipper | 0-0 | book | 0.381 | 13/36 | 0.472 | Strong | +0.091 | 20 |
| hydro_dam | left | chip1 | Bloonchipper | 1-0 | book | 0.483 | 11/36 | 0.574 | Strong | +0.092 | 9 |
| hydro_dam | right | chip1 | Bloonchipper | 0-0 | book | 0.381 | 13/37 | 0.472 | Strong | +0.091 | 20 |
| hydro_dam | right | chip1 | Bloonchipper | 1-0 | book | 0.483 | 9/37 | 0.574 | Strong | +0.092 | 9 |
| hydro_dam | left | wiz1 | MonkeyApprentice | 0-0 | book | 0.556 | 11/34 | 0.595 | First | +0.040 | 264 |
| hydro_dam | left | wiz1 | MonkeyApprentice | 0-1 | book | 0.711 | 4/34 | 0.757 | Strong | +0.045 | 56 |
| hydro_dam | right | wiz1 | MonkeyApprentice | 0-0 | book | 0.567 | 4/33 | 0.601 | Strong | +0.033 | 52 |
| hydro_dam | right | wiz1 | MonkeyApprentice | 0-1 | book | 0.684 | 9/33 | 0.742 | Close | +0.058 | 52 |
| hydro_dam | left | wiz2 | MonkeyApprentice | 0-0 | book | 0.800 | 4/30 | 0.816 | First | +0.016 | 66 |
| hydro_dam | left | wiz2 | MonkeyApprentice | 0-1 | book | 0.797 | 8/30 | 0.827 | First | +0.030 | 66 |
| hydro_dam | right | wiz2 | MonkeyApprentice | 0-0 | book | 0.793 | 7/27 | 0.812 | Strong | +0.019 | 68 |
| hydro_dam | right | wiz2 | MonkeyApprentice | 0-1 | book | 0.813 | 5/27 | 0.825 | Last | +0.011 | 68 |
| hydro_dam | left | wiz3 | MonkeyApprentice | 0-0 | book | 0.836 | 7/29 | 0.858 | First | +0.022 | 48 |
| hydro_dam | left | wiz3 | MonkeyApprentice | 0-1 | book | 0.845 | 5/29 | 0.869 | Close | +0.023 | 0 |
| hydro_dam | right | wiz3 | MonkeyApprentice | 0-0 | book | 0.832 | 9/26 | 0.854 | First | +0.022 | 48 |
| hydro_dam | right | wiz3 | MonkeyApprentice | 0-1 | book | 0.851 | 5/26 | 0.864 | Strong | +0.012 | 63 |
| hydro_dam | left | DartMonkey | DartMonkey | 0-0 | cov1 | 0.106 | 9/38 | 0.114 | Close | +0.008 | 0 |
| hydro_dam | left | DartMonkey | DartMonkey | 0-1 | cov1 | 0.189 | 9/38 | 0.212 | First | +0.023 | 221 |
| hydro_dam | right | DartMonkey | DartMonkey | 0-0 | cov1 | 0.106 | 6/36 | 0.113 | First | +0.008 | 215 |
| hydro_dam | right | DartMonkey | DartMonkey | 0-1 | cov1 | 0.189 | 10/36 | 0.206 | First | +0.017 | 215 |
| hydro_dam | left | TackTower | TackTower | 0-0 | cov1 | 0.102 | 4/36 | 0.113 | AnyInRange | +0.011 | 277 |
| hydro_dam | left | TackTower | TackTower | 1-0 | cov1 | 0.128 | 5/36 | 0.131 | AnyInRange | +0.003 | 277 |
| hydro_dam | right | TackTower | TackTower | 0-0 | cov1 | 0.106 | 3/33 | 0.113 | AnyInRange | +0.006 | 272 |
| hydro_dam | right | TackTower | TackTower | 1-0 | cov1 | 0.144 | 1/33 | 0.144 | AnyInRange | +0.000 | 0 |

## 4. The opt-in switch (for the planner owner)

    python -m bloonsim.maps_ai.book build --simscore [--maps park,...] [--steps 4] [--workers 4]

This writes `bloonsim/maps_ai/book_sim.json` and never touches `book.json`.

- On the given maps (default: the five competitive maps), the first 4 defence placements of the meta build are
  picked in sequence. Each step is scored with the earlier picks standing at their chosen modes. The pick is the
  best spot and mode summed over the step's 0-0 and first-upgrade stages.
- The rest of the build is re-planned around the picks (`plan_layout(occupied=...)`). Every other map keeps its
  `book.json` entry. `validate_book`: 0 problems.
- `book_sim.json["simscore"]["picks"][map][side]` lists the steps: `ref`, `tower`, `spot`, `targeting`, summed
  `score`, and `book_spot` / `book_score`.
  - `book_spot` is null when the book spot overlaps an earlier pick: wiz2 on the_rift left, wiz1 on both sides of
    shipwreck, wiz3 on offside left, shipwreck left and hydro_dam (both sides).

Nothing reads it by default. The stored lines, the scripted players and `book.json` are unchanged. To use it:

- `ScriptedPlayer(cfg, book=load_book(BOOK_SIM_PATH))`. `LinePlayer(line, book=...)` passes the same keyword through,
  and `LineMixin.reset` reads the same `_book`.
- `SearchPlayer.__init__` has no `book` keyword (`decision/player.py`, not edited here). Until it gets one, set
  `player._book` before the match.
- `decision/reactions.py` calls `load_book()` directly.
- **The targeting modes are not applied by any player yet.** The `place` step would need a `SetTargeting` after the
  placement. This is the planner owner's change: read `picks[...][k]["targeting"]`.
- A stored line's `book_slot` indexes `book.json` spots. With `book_sim.json`, re-search the line before comparing.

## 5. Limits of v2 and next steps

1. Only the first 4 defence placements are picked. Later placements (chip2 at round 11+, wiz4) come from the
   coverage layout around them.
2. A line step is scored at two stages (0-0 and first upgrade), not along the whole line's upgrades. The probe
   rounds are fixed (8, 12, 16, 18, 20) whenever the tower is bought.
3. Standing towers in the comparison stand at their book spots. `book_sim` uses the sequential picks. Picks are
   greedy step by step, not a joint search over the four spots.
4. The camo probe never had spot information for the towers in our loadouts: a 0-0 / 0-1 Wizard cannot see camo,
   and no loadout has a Ninja. The lead probe ranks Wizard spots but not 0-0 / 1-0 Chipper spots, which cannot pop
   lead.
5. Probe weights (1 / 1 / 0.5 / 0.5, natural 50 %, held 1 vs clear 0.25) have not been tuned against outcomes.
6. The paired B5 evaluation (book vs `book_sim`, with the targeting modes applied) is the wave coordinator's one
   measurement. Nothing here is a win-rate claim.

Recommendation: apply `book_sim.json` for chip1 together with its targeting mode (Strong). That is the largest and
most consistent gap, and half of it needs no new spot at all: changing only the mode gains +0.075 at the book
spot. The Wizard can stay on the book for now. Next scorer step: position mutations in `decision/planner.py`
scored by this module (ROADMAP D10).

## 6. Reproduce

    python -m bloonsim.maps_ai.simscore compare --workers 4 --out docs/decision/results/placement_simscore_2026-10-19.json
    python -m bloonsim.maps_ai.simscore score park left MonkeyApprentice --seq 1     # one stage, all passes
    python -m bloonsim.maps_ai.book build --simscore                                 # book_sim.json
    python -m pytest tests/maps_ai/test_simscore.py -q
