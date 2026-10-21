# G2 wave evaluation: the action-layer refactor is a no-op in play (2026-10-21)

The coordinator's one evaluation of the G2 wave (`docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md` "G2 status").
The same command was run on the main before the wave (`80455c9`) and on the final main (`77f9d4f`, all nine `act-*`
branches merged):

```
python3 -I tools/venv_run.py . tools/evaluate.py --bot search --opponent br --max-games 24 --workers 8 --seed 1 --no-sprt-stop
```

The engine and the players are deterministic for a seed, so every game of the two runs must end identically if the
refactor changed no decision. Compared game by game on map, side, seed, winner, reason, end round, end tick, bot and
opponent lives, score, adjudication and jitter: **30 games compared, 0 differ.**

| run | commit | games | W-D-L | score [95 % CI] | Elo [95 % CI] | bot deaths | wall (8 workers) |
|---|---|---|---|---|---|---|---|
| before the wave | `80455c9` | 30 | 20-0-10 | 67 % [49, 81] | +120 [-8, +249] | 10 / 30 | 3280 s |
| final main | `77f9d4f` | 30 | 20-0-10 | 67 % [49, 81] | +120 [-8, +249] | 10 / 30 | 3286 s |

Per map and side (both runs): park 1-0-2 / 1-0-2, the_rift 2-0-1 / 1-0-2, offside 3-0-0 / 3-0-0, shipwreck 3-0-0 /
3-0-0, hydro_dam 3-0-0 / 0-0-3 (side 0 / side 1). Death rounds {19: 2, 21: 1, 23: 1, 24: 1, 25: 3, 30: 1, 32: 1};
lives lost by round {6-10: 18, 11-15: 62, 16-20: 104, 21-25: 650, 26-30: 131, 31-35: 230}; best response won 10 / 30,
lethal rush predicted in 70 % of games, 2922 finder forks per game. The final run's summary carries the version
stamps that act-eval added: behaviour `default` `d67d84f9a3677718` (champion 0), compute `default`
`b990dc8375a4bc46`, opponent model `a157bde22f0e3f20`, decider `93a9396c2d9eb48b`, engine `eab7304ee64e02fb`.

The wall time is unchanged (3280 -> 3286 s) with the decision and fork log off (`--log-dir` not set); the log's
overhead is measured separately (0.24-0.25 % of match wall, `tests/decision/test_declog.py`).

Note on the numbers themselves: 30 games with 8 of 10 deaths at rounds 19-25 against `br` is the strength baseline
G4 starts from (champion 0); this file is the no-op proof, not a strength claim.
