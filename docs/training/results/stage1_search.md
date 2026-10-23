# Stage 1 exploiter search

2026-10-22, commit `35a5afb` (HEAD `35a5afb`), engine `92a72ef999fcde39` (1305318cac24364e5793281aa233c65f206bddde), wall 6718 s.
Command: `python3 -I tools/venv_run.py . tools/exploit_search.py --champion 0 --bot search --maps park,the_rift --screen-line meta --generations 4 --lam 8 --screen-games 4 --confirm-top 2 --confirm-games 12 --workers 8 --seed 1 --out docs/training/runs/stage1_search --resume`

Champion 0 (`search`), maps park, the_rift, screen line `meta` to round 30, 4 seeds per map x side; lam 8, confirm top 2 x 12 games; seed 1. Start members: br_10x, br_bank13, br_bank15, br_bank18, br_bank20, br_bank22, br_trig_bait12, br_trig_round, br_trig_spend, br_trig_tb.
Generations run: 4; stopped: generations; best: xs_g3_8 (Wilson lower bound 0.468, search).

## Generation 1

| genome | parent | op | screen score | confirm W-D-L | member rate [Wilson 95 %] | accepted |
|---|---|---|---|---|---|---|
| xs_g1_8 | br_10x | save_payouts | 0.750 (16 games) | 8-0-4 | 67% [39%, 86%] | yes |
| xs_g1_3 | br_bank15 | bank_toggle | 0.562 (16 games) | 6-0-6 | 50% [25%, 75%] |  |
| xs_g1_2 | br_trig_round | bank_toggle | 0.531 (16 games) | - | - |  |
| xs_g1_5 | br_bank15 | trigger_swap | 0.531 (16 games) | - | - |  |
| xs_g1_1 | br_trig_spend | save_payouts | 0.500 (16 games) | - | - |  |
| xs_g1_4 | br_bank15 | line | 0.500 (16 games) | - | - |  |
| xs_g1_6 | br_trig_tb | line | 0.500 (16 games) | - | - |  |
| xs_g1_7 | br_bank20 | save_payouts | 0.500 (16 games) | - | - |  |

## Generation 2

| genome | parent | op | screen score | confirm W-D-L | member rate [Wilson 95 %] | accepted |
|---|---|---|---|---|---|---|
| xs_g2_3 | br_bank13 | trigger_param | 0.562 (16 games) | 4-0-8 | 33% [14%, 61%] |  |
| xs_g2_4 | br_trig_bait12 | trigger_param | 0.531 (16 games) | 8-0-4 | 67% [39%, 86%] |  |
| xs_g2_6 | br_bank13 | bank_shift | 0.531 (16 games) | - | - |  |
| xs_g2_7 | br_trig_bait12 | line | 0.531 (16 games) | - | - |  |
| xs_g2_1 | br_trig_round | trigger_swap | 0.500 (16 games) | - | - |  |
| xs_g2_2 | br_trig_bait12 | bank_toggle | 0.500 (16 games) | - | - |  |
| xs_g2_5 | br_trig_tb | bank_toggle | 0.500 (16 games) | - | - |  |
| xs_g2_8 | br_trig_bait12 | bank_shift | 0.500 (16 games) | - | - |  |

## Generation 3

| genome | parent | op | screen score | confirm W-D-L | member rate [Wilson 95 %] | accepted |
|---|---|---|---|---|---|---|
| xs_g3_8 | br_bank13 | line | 0.656 (16 games) | 9-0-3 | 75% [47%, 91%] | yes |
| xs_g3_4 | br_bank18 | save_payouts | 0.562 (16 games) | 4-0-8 | 33% [14%, 61%] |  |
| xs_g3_2 | br_trig_bait12 | save_payouts | 0.531 (16 games) | - | - |  |
| xs_g3_3 | br_bank15 | save_payouts | 0.531 (16 games) | - | - |  |
| xs_g3_5 | br_trig_tb | bank_toggle | 0.531 (16 games) | - | - |  |
| xs_g3_1 | br_bank22 | trigger_swap | 0.500 (16 games) | - | - |  |
| xs_g3_6 | br_bank20 | trigger_swap | 0.500 (16 games) | - | - |  |
| xs_g3_7 | br_bank20 | line | 0.500 (16 games) | - | - |  |

## Generation 4

| genome | parent | op | screen score | confirm W-D-L | member rate [Wilson 95 %] | accepted |
|---|---|---|---|---|---|---|
| xs_g4_7 | br_10x | line | 0.656 (16 games) | 9-0-3 | 75% [47%, 91%] |  |
| xs_g4_8 | xs_g3_8 | trigger_swap | 0.656 (16 games) | 9-0-3 | 75% [47%, 91%] |  |
| xs_g4_3 | br_bank18 | trigger_swap | 0.562 (16 games) | - | - |  |
| xs_g4_6 | br_trig_tb | save_payouts | 0.562 (16 games) | - | - |  |
| xs_g4_4 | br_bank22 | bank_shift | 0.531 (16 games) | - | - |  |
| xs_g4_1 | br_bank20 | bank_toggle | 0.500 (16 games) | - | - |  |
| xs_g4_2 | br_trig_spend | bank_shift | 0.500 (16 games) | - | - |  |
| xs_g4_5 | br_bank22 | bank_toggle | 0.500 (16 games) | - | - |  |

## Accepted genomes

* `xs_g1_8` (parent `br_10x`): bank None, trigger None, kill {'kill_finder_forks': 240, 'kill_finder_refine': 60, 'kill_finder_ticks': 600000, 'kill_period_s': 1.0, 'kill_save_payouts': 2}, line meta; file `/Users/alex/Documents/Programming Projects/bloonsBot/bloonsim/eval/exploiters/xs_g1_8.json`.
* `xs_g3_8` (parent `br_bank13`): bank {'from_round': 11, 'until_round': 13, 'builds': 'keep'}, trigger None, kill {}, line own; file `/Users/alex/Documents/Programming Projects/bloonsBot/bloonsim/eval/exploiters/xs_g3_8.json`.
