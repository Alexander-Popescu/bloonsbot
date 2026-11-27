# Trials (plan `docs/PLAN_2026-11-27_WIN.md`)

One row per trial. The test: `tools/net.py test` (a fixed list of games; the same game gives the same result).
Kept = at least 2 more games won than the best so far, at most 1 game lost that the best won.

| # | Date, time | Idea | What changed (commit) | Test result (against the best so far) | Kept / dropped, why |
|---|---|---|---|---|---|
| a | 2026-11-27 05:10 | Kill started while our side holds, switched off | `--no-holding-kill` fda6e24f | 0 wins, 1 loss, 1 draw of 2 against the bot (stopped: games 6-11 min) | dropped: stays on |
| b | 2026-11-27 05:05 | Training on results from the imitation network | run `fromR6`, 3,008 games | humans 8/9 -> 5/11, scripts 6/1 -> 4/3, real league 10/0 -> 6/2 | dropped: worse on every line |
| c | 2026-11-27 05:45 | A farm step when the network waits on idle cash | `farm_idle_cash` 364e59bf | 3 wins, 6 losses of 9 against the bot; 5 and 4 without it | dropped: off by default |
| 0 | 2026-11-27 11:15 | Baselines on the fixed test (77 games; + 16 against the bot for the network) | `tools/net.py test` 13228342 | bot: 34 wins, 0 losses, 43 draws; income 280 / 352 / 402 and farms 1.9 / 2.9 / 9.4 at rounds 10 / 15 / 20. network corrR_6 with the rules: 41 / 0 / 36; against the bot 5 / 5 / 6 | reference |
| 1 | 2026-11-27 11:35 | The bot's economy follows the winners' curve: tiers above 2/0 last, 4 farms at 2/0 first, income by round | `FARMS_AT_2`, `ECO_BY_ROUND` 4ad933e9 | 34 wins (7 gained, 7 lost), 0 losses; income 349 / 663 / 881; farms 2.0 / 2.1 / 4.3; tower value 18,907 at round 20 against 28,943 | not kept: eco sends ate the cash the farms needed |
| 1b | 2026-11-27 12:20 | The same, farms before eco sends; extra farms through `_more`; the mode ends when no farm can be placed | 3c25d9ee | 37 wins (5 gained, 2 lost to draws), 0 losses; income 258 / 423 / 796; farms 2.4 / 3.7 / 4.5; tower value 20,280 at round 20 | KEPT (13:05): on the long games and the 56 training humans: humans 21 wins / 4 losses -> 26 / 5; long 3 losses of 16 -> 1, lives left 122 -> 140; income at round 28: 402 -> 1,302. All groups: wins 55 -> 63, losses 7 -> 6. Flaw left: on maps where the 4th farm is slow the eco sends wait for it (shallow_river: income 268 to round 30) |
| 3 | 2026-11-27 13:05 | The late-game towers bought ahead: 2 Apprentices x/3 by round 17, 4 by 21, a Chipper 4/2 by 24 (`docs/league/HOLD_SETS_2026-11-27.md`) | `LATE_SET` a8030ec7 | against 1b on the same games: held 14 -> 17 wins; training humans 26 wins / 5 losses -> 28 / 4; long (8 games) 0 losses, 150 lives left in all; real 12, scripts 11 unchanged. All groups: wins 63 -> 68, losses 6 -> 4. Test wall time 14 min | KEPT (13:40) |
| 4 | 2026-11-27 13:20 | How strictly eco sends wait for the farms, as a number | `ECO_HOLD`, `FARMS_MODE_LAST_ROUND` 044b05c3 (branch t4) | one map: income 250 at round 10 under every setting | not a trial of its own: showed eco sends are tied to the plan's step order |
| 5 | 2026-11-27 13:45 | Eco sends independent of the plan's step order, half the next purchase's price kept back | 53fc1562 (branch t4) | running | |
| d | 2026-11-27 06:20 | The network trained from nothing, with the rules on | `runs/main2/w/u000221.npz` | others: 38 kills, 2 deaths of 77; corrR_6: 41 kills, 0 deaths | dropped: corrR_6 stays |
