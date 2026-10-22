# Paired evaluation of the modelled think latencies (2026-10-22, main `ce56a32`)

The one evaluation of the latency change (`docs/live/results/g3_w1w2_2026-10-22.md` §5 decision 1, step 2):
`latency_ticks` 30 -> 84 and `rush_latency_ticks` 12 -> 60, the live p95 of a think's result per think kind on the
real-time replays. The harness bot at the new values ("base") against the best-response rusher, and the same 30 games
on identical draws with the old values as the ablation ("variant").

```
python3 -I tools/venv_run.py . tools/evaluate.py --bot search --opponent br --max-games 24 --workers 8 --seed 1 \
    --no-sprt-stop --max-minutes 300 --ablate latency_ticks=30,rush_latency_ticks=12 --json latency_eval_2026-10-22.json
```

## Verdict

| model | W-D-L vs `br` | score [95 % CI] | Elo [95 % CI] | bot deaths |
|---|---|---|---|---|
| new (84 / 60 ticks, the live p95) | 15-0-15 | 50 % [33, 67] | 0 [-122, +122] | 15 / 30 |
| old (30 / 12 ticks) | 21-0-9 | 70 % [52, 83] | +147 [+15, +280] | 9 / 30 |

Pairs old-better / equal / worse: 10 / 16 / 4; pair Elo +70 [-54, +195]; mean score difference +0.200
[-0.038, +0.438]; SPRT on the pairs LLR +0.55, undecided at 30 games.

Reading: the harness was optimistic by about 20 points of win rate against the best-response rusher. With reactions
modelled at the speed the live loop delivers, the bot loses the games its verdicts used to win by arriving in time;
the deaths move late (round 32: 8 of 15, BFB families with boost) where a 1.4 s verdict is too late for the fix. This
is the realistic baseline G4 trains against; the old numbers (G2 no-op evaluation 20-0-10) are not comparable any
more. Nothing here is a regression to fix: the live bot never had the old reaction speed.

## Base (new latencies), per map and side

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-2 33% [6, 79] | -120 [-473, +233] |
| park | 1 | 0-0-3 0% [0, 56] | -338* [-inf, +43] |
| the_rift | 0 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| the_rift | 1 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| offside | 0 | 1-0-2 33% [6, 79] | -120 [-473, +233] |
| offside | 1 | 1-0-2 33% [6, 79] | -120 [-473, +233] |
| shipwreck | 0 | 3-0-0 100% [44, 100] | +338* [-43, +inf] |
| shipwreck | 1 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| hydro_dam | 0 | 1-0-2 33% [6, 79] | -120 [-473, +233] |
| hydro_dam | 1 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| all | 0 | 8-0-7 53% [30, 75] | +23 [-146, +193] |
| all | 1 | 7-0-8 47% [25, 70] | -23 [-193, +146] |

Bot deaths 15/30, death round {19: 1, 21: 2, 24: 1, 25: 2, 26: 1, 32: 8} (q10/50/90 [21, 32, 32]); leaks in 20
games, leak time q10/50/90 452/592/757 s, first-leak round q10/50/90 [8, 31, 32]; lives lost by round {'6-10': 36,
'16-20': 117, '21-25': 666, '26-30': 134, '31-35': 1234}.

Exploitability (killfinder): best response won 15/30; kill by an attempt (bot dead within 60 s of it) in 33 % of
games, lethal rush predicted in 80 % (first predicted kill round q10/50/90 [18, 23, 29], 2988 finder forks/game);
killing families {'BFBGroup +boost': 2, 'BFBSpaced +boost': 2, 'ZebraSpaced': 1, 'ZebraSpaced+MOABSpaced +boost': 1,
'BFBGroup+LeadSpaced +boost': 1, 'LeadSpaced +boost': 1, 'BFBGroup spaced:2 +boost': 1, 'PinkSpaced +boost': 1},
kill rounds {19: 1, 21: 2, 24: 1, 25: 2, 26: 1, 32: 3}; 1.1 attempts/game (rounds q10/50/90 [19, 24, 30], 29 % of
attempts killed), families tried {'BFBGroup +boost': 8, 'LeadSpaced +boost': 8, 'BFBSpaced +boost': 6,
'ZebraSpaced+MOABSpaced +boost': 4, 'ZebraSpaced': 3, 'BFBGroup+LeadSpaced +boost': 1, 'BFBGroup spaced:2 +boost': 1,
'PinkSpaced +boost': 1}.

## Variant (old latencies), per map and side

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-2 33% [6, 79] | -120 [-473, +233] |
| park | 1 | 1-0-2 33% [6, 79] | -120 [-473, +233] |
| the_rift | 0 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| the_rift | 1 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| offside | 0 | 3-0-0 100% [44, 100] | +338* [-43, +inf] |
| offside | 1 | 3-0-0 100% [44, 100] | +338* [-43, +inf] |
| shipwreck | 0 | 2-0-1 67% [21, 94] | +120 [-233, +473] |
| shipwreck | 1 | 3-0-0 100% [44, 100] | +338* [-43, +inf] |
| hydro_dam | 0 | 3-0-0 100% [44, 100] | +338* [-43, +inf] |
| hydro_dam | 1 | 1-0-2 33% [6, 79] | -120 [-473, +233] |

Versions: behaviour `default` `d67d84f9a3677718` (champion 0), compute `default` `e67747da5a2a761d`, opponent model
`a157bde22f0e3f20`, decider `09bca5cb98b2d698`, engine `92a72ef999fcde39`. Jitter per player: decision period
U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Wall 5383 s on
8 workers (both plays of every game).

## What follows

* Q4 (deferred think mode as the harness default) stays open; it is a second compute change and gets its own paired
  check when decided.
* G4 stage 1 (the exploiter search and exploitability per map and side) runs on this baseline.
* The live p95 was measured with no game running; the E4 session re-measures it and these two constants move again
  if the client costs more.
