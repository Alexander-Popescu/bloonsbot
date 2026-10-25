# G4 stage 3: the margin policy / value net, run s3a (2026-10-24 / 25)

Plan: `docs/training/G4_PLAN_2026-10-21.md` §5.3, recipe `docs/training/VALUE.md` "Commands for §5.3". Every
run shared the machine with the stage-2 and stage-5 jobs (16 cores, 16-22 workers in total), so wall times are
not solo times and the bench understates the solo rate.

## Runs

| step | command (abridged) | result | output |
|---|---|---|---|
| bench | `selfplay.py bench --games 32 --workers 6 --policy s3_base` | 0.050 games/s on 6 shared workers (112 s per game per core); 174 transitions per game; 1 242 refusals / 32 games | `docs/training/runs/s3_bench/bench.json` |
| loop | `train_value.py loop --run s3a --generations 4 --games 384 --batch 64 --quick-games 32 --holdout-games 16 --maps park,the_rift --holdout-maps offside,shipwreck,hydro_dam --opponents self:0.5,past:0.2,mixture:lg0:0.15,meta:0.15 --workers 6 --seed 1` | 4 generations, 384 games each, below | `docs/training/runs/s3a/` (git-ignored) |
| rank check | `train_value.py rank-check --behaviour s3_s3a_g2 --planted --positions stage1 --maps offside,shipwreck,hydro_dam --max-positions 64 --workers 6` | below | `stage3_rank.md` |
| export | `train_value.py export --run s3a --generation 2` | `bloonsim/decision/behaviours/s3_s3a_g2.json` + `.npz` (model d653f991c8d430f7) | |
| paired vs `br` | `evaluate.py --bot search:planner --opponent br --maps offside,shipwreck,hydro_dam --ablate behaviour=s3_s3a_g2 --max-games 198 --batch 30 --seed 31` (SPRT) | running | `stage3_eval_br.md` |
| paired vs `meta` | same, `--opponent meta --seed 32` | running | `stage3_eval_meta.md` |
| paired vs stage-1 pool | same, `--opponent exploiters:@stage1 --seed 33` | running | `stage3_eval_exploiters.md` |

## The loop

| gen | plays | transitions | loss (start -> end) | quick vs previous (32 games) | holdout Brier (16 games, 3 maps) |
|---|---|---|---|---|---|
| 0 | `s3_base` (no weights) | 53 124 | 0.376 -> 0.359 | 0.31 | 0.290 |
| 1 | g0 | 48 294 | 0.315 -> 0.310 | 0.66 | 0.305 |
| 2 | g1 | 50 354 | 0.320 -> 0.309 | 0.52 | 0.235 |
| 3 | g2 | 46 679 | 0.310 -> 0.298 | 0.22 (7-0-25 vs g2) | 0.200 |

The value head improves monotonically on held-out games (Brier 0.29 -> 0.20). The policy chain does not: g1
beats g0 (0.66), g2 edges g1 (0.52), g3 loses to g2 (0.22). The 32-game quick checks are noisy (95 % half-width
about 0.17), so the chain reads as "g1 learned something, then flat". **Generation 2** is the candidate: the last
generation that did not lose to its predecessor.

## Rank check (generation 2)

* Planted economy set: policy 5 / 6 right, the hand priority 2 / 6. The miss is `park_r18_c300` (a kill within
  two payouts; the save logit 0.0003 does not beat the best eco logit 0.057).
* 64 held-out positions, branch ranking against the forked outcomes: Kendall tau-b **-0.007 [-0.088, +0.078]**
  (n 55) for the policy, -0.124 [-0.191, -0.050] for the priority. The net's ordering of the economic branches is
  at chance on held-out positions; the hand priority is slightly anti-correlated. The net learned the planted cases
  and the value of a position, not a general economic order. Wall 2.3 h on 6 shared workers.

## Paired evaluations

Pending: `stage3_eval_br.md`, `stage3_eval_meta.md`, `stage3_eval_exploiters.md`, then `death_audit.py` on each.
Success per the plan: pair Elo interval excluding zero on each opponent set, deaths at rounds 19-23 at least
halved against the planner arm, held-deaths 0.

## Verdict

Pending the evaluations. On the evidence so far the stage-3 candidate is a better position evaluator (holdout
Brier) with no demonstrated ordering skill (rank check), and a 384-game generation on 6 shared workers took about
5 h, so the loop as run is far below the plan's data budget (2 000 games per generation on a dedicated machine).
