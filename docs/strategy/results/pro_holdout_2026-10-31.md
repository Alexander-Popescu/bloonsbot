# Pro hold-out validation, first real run (2026-10-31)

`python3 -I tools/venv_run.py . tools/pro_holdout.py --dataset game_data/datasets/real_matches` on the dataset of
2026-10-31 (320 matches, 285 in pro arena rooms: the overnight headless harvest, `docs/live/BTV_HEADLESS_2026-10-29.md`
§8f; the room gate of `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` §8). Full report:
`game_data/datasets/real_matches/pro_holdout.md` / `.json` (not committed). Summary only here.

## Check 1: the pro book reproduces held-out placements

Leave-one-match-out over 264 matches of the pooled Arena groups (`Arena/Default`, `Arena/FreePowerups_BoostsOnly`);
the fold's book is `probook.build_pro_book` of the other matches on `book_sim.json`, no scorer, min support 2,
min matches 2. 9245 placements, 4469 covered (a spot of that tower type on that side exists), 4776 uncovered.

| book | n | median px | p90 px | <= 8 px | <= 20 px | target (median <= 8, p90 <= 20) |
|---|---|---|---|---|---|---|
| pro book (held-out) | 4469 | 33.7 | 131.7 | 20 % | 38 % | no |
| book.json (hand) | 3289 | 38.4 | 160.1 | 14 % | 33 % | no |
| book_sim.json | 3289 | 38.7 | 160.1 | 14 % | 33 % | no |

Paired on the 3287 placements both books cover: pro median 25.8 px / p90 115.1 px against 38.4 / 160.2 px for the
hand book; the pro book is strictly closer to what pros do, on both quantiles.

Reading: the 8 px / 20 px target was written for a few top-100 players repeating their own spots. Across all pro
play a tower type is placed in a *region* (the same lane, the same side of a bend), not on a pixel: the held-out
distance is the spread of pro play itself plus the pro book's cluster centre error. Two things follow for the design:
the spot book's unit should be a region with the scorer picking the pixel inside it (section 2.3 already makes the
scorer the tie-breaker; it was off in this run), and coverage (48 %) is the first number to raise: half the pro
placements are of a tower type the fold's book holds no spot for on that side (min support 2 over about 5 matches a
map). More matches per map and the side transfer (2.3) are the levers; per-map support today is 2 to 7 players.

## Check 3: leave-one-match-out opponent priors

First run (extractor 2): refused for every group. `Arena/Default`: 4 scored rushes (the four traced matches),
coverage 0.75 < 0.85; `Arena/FreePowerups_BoostsOnly` and the small groups: 0 scored rushes. Cause: replay records
carried no `cash_before` / `income_before` on sends (`bloonsim/replay/record.py` `NULL_FIELDS`), so `rush_events`
could not size a rush against the sender's income and `loo_fit` scored nothing.

Second run, after branch `replay-cash` (extractor 3: the fields from the replay's GT series, cash / income samples
every ~2 s per slot, corrected by the player's own purchases, sells and sends in between; `docs/live/
REPLAY_DUMP_2026-10-29.md` §7g: exact for 88 % of non-farm intervals, income 95 %, farm players biased by the bananas
collected between two samples). `python -m bloonsim.decision.bounds fit --loo --group <group> [--quantile p90]`:

| group | scored rushes | quantile | rush_income_mult | coverage (slack 0.15) | spread | bank prediction | verdict |
|---|---|---|---|---|---|---|---|
| Arena/Default (165 matches) | 1900 | p75 (design) | 4.23 | 0.789 | 0.029 | 0.743 | refused: coverage < 0.85 |
| Arena/Default | 1900 | p90 | 9.75 | 0.918 | 0.064 | 0.743 | accepted |
| Arena/FreePowerups_BoostsOnly (99) | 1100 | p75 (design) | 5.05 | 0.802 | 0.028 | 0.755 | refused: coverage < 0.85 |
| Arena/FreePowerups_BoostsOnly | 1100 | p90 | 10.28 | 0.913 | 0.151 | 0.755 | accepted |

Reading: the design fits `rush_income_mult` at p75 of cash / income and gates writing on 85 % held-out coverage; with
the 15 % slack a p75 fit covers about 0.79 to 0.80 by construction, so the gate and the fit disagree, not the data (the
multiplier itself is very stable across folds: spread 0.03). The quantile is now a fit option (`--quantile`). p90
passes the gate but doubles the bound (10 x income): the tail is late-game farm cash, which the vulnerability finder
would then treat as always affordable. `bank_k` 4 to 4.5 payouts and `bank_frac` 0.28 / 0.36 are the first real
bank-up numbers (the design's defaults were 3.0 / 0.6). Nothing is written into `bounds.json`: `--write` is still
Assault-only by the design rule, and a change of the lenient preset moves both arms of the paired evaluation, so it is
a separate decision (p75 as designed, p90, or a per-regime bound keyed on the farm count the belief already tracks).

**Decision (coordinator, 2026-10-31, under the user's "do all the work you need"):** the lenient preset keeps
`rush_income_mult = 4.0`. The p75 fit (4.23 Arena/Default, 5.05 BoostsOnly) is the design's definition and lands
within 6 % of the hand value, so writing it changes nothing the finder does; the p90 fit (9.8 / 10.3) passes the gate
only because it covers the late-game farm tail, and it would make the vulnerability finder assume 10 x income is
always on hand, which is the opposite of what the paired evaluation's reading asks for (the finder already says
"unsafe" at nearly every decision of a pro opening, `pro_paired_2026-10-31.md`). The 85 % gate is left as it is
(it is the right gate for a p90-style bound) and the fit's quantile stays a documented option. Revisit with a
per-regime bound (farm count) if the pro opponent yardstick shows late-game rushes the bound misses.

## What was built from the same data (committed on main)

`bloonsim/decision/loadouts.json` (528 players, 264 matches, 49 maps), `bloonsim/maps_ai/book_pro.json` (9245 rows,
589 pro spots of 1570 clusters, 0 validation problems, no scorer), `bloonsim/decision/plans/pro/` (339 lines built
with `prolines build --k 6 --k0 3 --max-edit 2`: six-purchase openings, see the design doc §8).
