# G4 stage 2: counter table v1 and the plan prior (2026-10-24 / 25)

Plan: `docs/training/G4_PLAN_2026-10-21.md` §5.2; tools `tools/batch_forks.py`, `tools/counter_table.py`,
`tools/train_prior.py` (`docs/training/COUNTERS.md`, `docs/training/PRIOR.md`). Inputs: the 12 000 stage-1 positions
without the duplicate member's games (`docs/training/data/stage1/stage1s2.positions.jsonl`, streams
`stage1.streams.pkl`, both git-ignored). Every run below shared the machine with the stage-3 loop and the stage-5
runs (16 cores, 16-20 workers in total), so the wall times are not solo times.

## Runs

| step | command (abridged) | size | wall | output |
|---|---|---|---|---|
| fork labels | `batch_forks.py label --exhaustive --plans 12` (5 100 positions 2026-10-23, the rest with `--resume` 2026-10-25, 4 workers) | 12 000 positions, 3 224 802 rows | 6.2 h for the resumed 6 708 | `stage1.forks.jsonl.gz`, `stage2_labels.json` |
| fix-fork labels | `counter_table.py label` (6 workers) | 12 000 positions, 256 377 forks | 21 min | `stage1.fixforks.jsonl.gz`, `stage2_fixlabels.json` |
| table | `counter_table.py build --split train` | 5 761 positions -> 1 841 rows (936 flagged) | s | `bloonsim/decision/counters/v1.json.gz` (sha16 9fd113593048f1b2) |
| coverage | `counter_table.py coverage --split holdout` | 6 239 positions | s | `stage2_coverage.json` |
| human check | `counter_table.py check-human` | 61 human counters | s | `stage2_check_human.json` |
| defender | `counter_table.py defender --n 300` (4 workers) | 300 positions | 25 min | `stage2_defender.json` |
| prior fit | `train_prior.py fit --split train` | 31 078 queries, 125 521 pairs | 7 min | `docs/training/runs/stage2/prior_p1.npz` |
| prior eval | `train_prior.py eval --split holdout` | 21 366 kill + 5 580 threat queries | min | `stage2_prior.json` |
| c1 | `write_behaviour("c1", counter.table=v1, seed_fixes, reserve; defender off)` | | | `bloonsim/decision/behaviours/c1.json` |
| paired c0 vs c1 | `evaluate.py --bot search --opponent br --ablate behaviour=c1 --max-games 120 --seed 21` (6 workers) | 120 pairs | running | `stage2_eval.md` |

Fix-fork verdicts: held 171 883, broken 68 935, unresolved 10 006, dead 5 553. Fork-label verdicts: held
1 547 045, kill 109 966, unresolved 88 942, broken 46 389, dead 1 975.

## Results

**Coverage (done-when >= 95 %): 91.2 %, not met.** Of the 6 239 held-out positions, 5 690 have a row for their
breaking rush; by key (the exact family + round cell) 64.2 %; 57.3 % of the breaking cells have a row. The
missing 9 % are cells the training split never broke. The table is still used by `c1` as it stands; the paired
evaluation decides whether it helps.

**Human check: 6 present, 55 table gaps.** Expected: the table only answers with the champion's loadout (Chipper,
Apprentice), and 55 of the 61 recorded human counters name towers outside it. The six present rows agree with the
human answer in tower and tier.

**Defender check: no signal.** Of 300 evenly sampled positions only 7 held a robust kill without fixes, and the
table's seeded fixes turned none of them (0 / 7). Kills are rare before round 11 in this data (stage 1), so the
sample is too small to judge the defender; `counter.defender` stays off in `c1`.

**Plan prior: negative.** On the held-out queries the learned ordering reaches the decisive fork after 13.84 forks
(kill) and 13.26 (threat) against the cheap heuristic's 14.03 and 13.72: a saving of 1.4 % and 3.4 %, against the
30 % bar for adding `plan_prior.mode=learned` to the champion. The cheap order already puts the decisive plan
first in 53 % of kill queries and 51 % of threat queries (median rank 1, p90 7 / 6); the prior does not move the
rank distribution. The exported `p1` behaviour was removed; `c1` carries no prior. The fitted weights stay in
`docs/training/runs/stage2/prior_p1.npz` (git-ignored).

**Paired evaluation c0 vs c1 (120 pairs vs `br`, seed 21, 11.1 h on 6 shared workers): undecided, no gain.**
Variant `c1` 63-0-57 (52 % [44, 61]) against `br`; pairs better / equal / worse 26 / 72 / 22, pair Elo +12
[-50, +73], mean score difference +0.033 [-0.080, +0.147]; SPRT LLR -0.66, undecided. 72 of 120 games were
identical: the table changed a decision in 40 % of games and the changes cancel (offside +191 both sides,
the_rift side 1 -280, hydro_dam side 1 -191, each on 12 games). `docs/training/results/stage2_eval.md`.

## Verdict

Stage 2 does not change the champion. None of its three measures is met: coverage 91 % (target 95 %), the
prior saves 1-3 % of forks (target 30 %), and `c1` is not measurably better than champion 0 (pair Elo +12
[-50, +73]). `c1` and table `v1` stay in the repo as the stage's record; `counters/v1` is loaded only by `c1`.
The league (stage 4) therefore starts from the stage-3 candidate if its evaluations pass, else from champion 0
with the counter hooks off, as the stages 4-5 plan warned.
