# Pro hold-out validation: plumbing run on the three traces (2026-10-25)

Tool: `tools/pro_holdout.py` (branch `pro-validate`, brief B5 of `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`),
checks 1 and 3 of that design's section 6. **The three traces' players are unranked** (no session log; the default
`rank <= 100` filter keeps no match, so both checks come back empty). This run used `--all-ranks`. **The numbers below
are plumbing, not evidence**: two Default-rules matches on two different maps, no winner, no top-100 player.

Dataset: the three Battles TV traces (`tv_mine_arena`, `tv_park_arena`, `tv_swamp_speed_bananza`) extracted with
`tools/build_dataset.py --out <scratch dir>` (7 s + 7 s + 37 s; the dataset is not committed). Command:

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_holdout.py --dataset <dir> --all-ranks

## Check 1: the book reproduces held-out placements (Arena/Default)

Leave-one-match-out over the 2 Default matches. Each fold's book is `probook.build_pro_book` built from the other match
on `book_sim.json`, with no scorer and the design thresholds (support 2, 2 matches). 34 held-out placements, of which
15 have a spot of their tower type on that side and 19 do not: the book holds only the meta loadout's towers
(Bloonchipper / Monkey Apprentice / Banana Farm), and the recorded players brought Ninja, Glue, Dartling and others.

| | n | median px | p90 px | <= 8 px | <= 20 px | pass |
|---|---|---|---|---|---|---|
| pro book | 15 | 61.5 | 147.4 | 0 % | 13 % | no |
| book.json | 15 | 61.5 | 147.4 | 0 % | 13 % | no |
| book_sim.json | 15 | 61.5 | 147.4 | 0 % | 13 % | no |

The pro book is the same as the base books here, so "pro strictly smaller" is no. Each fold trains on one match of
the *other* map (mine is held out against park, park against mine). No held-out map is ever rebuilt, and one training
match cannot meet the 2-match minimum anyway: every nearest spot is a base spot (`side_source` = `base`, 0 pro spots
per fold). Per fold, the median and p90 are 139.6 / 188.0 px on mine (4 covered of 11) and 37.1 / 87.0 px on park (11
covered of 23). Covered types: Banana Farm on 3 sides, Monkey Apprentice on mine left.

## Check 3: leave-one-match-out priors coverage

| group | matches | scored rushes | coverage | rush_income_mult per fold | spread | full fit | verdict |
|---|---|---|---|---|---|---|---|
| Arena/Default | 2 | 28 | 0.536 (2/15 mine, 13/13 park) | 1.798 (mine held out), 5.562 (park held out) | 1.023 | 4.366 | refused (coverage < 0.85, spread > 0.20) |
| Arena/Speed_Bananza | 1 | 7 | 0.286 | 4.000 (untrained: the lenient preset) | - | 363.486 | refused (coverage, spread unknown) |

Bank prediction: 13/22 (Default) and 5/5 (Speed Bananza). The Speed Bananza fit is a different economy and is never
pooled with the Default one. Its `rush_income_mult` of 363 comes from 7 rushes in a farm-spam match and means nothing
for Assault.

## What the plumbing shows

* Both checks run end to end on real records: the extractor tables, the per-fold pro book, nearest-spot scoring with
  the base-book baselines, and `loo_fit` with `bounds.loo_verdict`.
* What check 1 needs before it says anything: several top-100 matches on the **same** map (two or more per map so
  that a fold's training set reaches `min_matches` = 2), and the per-map loadout table of B0 so the book covers the
  towers the pros place.
* Check 3 scores every rush of the held-out match, whoever sent it (`loo_fit` as merged). With ranked data, an
  unranked sender's rushes still count in the held-out scoring. Only the training priors are rank-filtered.
