# Parallel search loops (the owner, 2026-11-25)

Several plan-search methods are developed at the same time, one Opus agent per method, each in its own worktree.
The Fable coordinator defines the behaviour to look for and verifies every change; Opus runs the loop.

## Roles

- **Coordinator (Fable):** writes the list of behavioural mismatches below, assigns one search method per Opus
  agent, reads every round report, checks the diff and the quoted log lines against the claim, and answers
  `accepted` or `wrong: <what was misjudged, what to do instead>`. Decides on every behaviour an agent passes up.
  Picks the method that goes on.
- **Loop agent (Opus):** runs its method one round at a time on the target map, looks for the listed mismatches in
  the plan, the search log and the games, finds the cause, fixes it inside its method, reruns the same round, and
  reports. It does not change another method's worktree. A behaviour that is not on the list and is not plainly
  right is passed up, with the lines that show it, and the agent goes on with what does not depend on the answer.

## The loop, per round K (target map `snowy_castle`, 8 recorded seats)

1. `tools/ladder.py rounds --from K --to K --procs 2 --maps snowy_castle --version <own version>` (search of both
   sides, then the 8 games). Rounds before K are on disk under the same version.
2. Read: the plan (`search-show --version V --round K --map snowy_castle`), the search logs
   (`game_data/league/ladder/V/own/rK/search/_proc/*.log`), `TABLE_rK.md`, and the decision logs of the worst two
   seats and one other (`tools/plan_log.py <seat>.jsonl.gz --brief`).
3. Check every mismatch below. For each one found: seat, tick, the log lines.
4. Cause in the code (file:line), the smallest fix inside the method, commit, rerun round K. A fix to the search
   means rounds 1..K are searched again under a NEW version name (old results are never reused).
5. Send the round report (format below) to the coordinator, then go on to round K+1 without waiting. When the
   coordinator answers `wrong`, that correction comes before the next round.
6. Stop after round 6 is clean, or at the time box, and hand back.

A round is run only when every earlier round is clean. No run goes past the first round that shows a mismatch.

## Behavioural mismatches (the target is a bot that holds and out-earns the pro in the seat)

| id | mismatch | where it shows |
|---|---|---|
| M1 | The plan cannot hold the next round's own bloons with its towers alone | search result: the stream game (no rush) past the hold bar; a game with "does not hold" while nothing was sent at the bot |
| M2 | The reaction rescues the plan: a tower the plan does not have is bought (`new <tower>`), or Tower Boost is used, while the opponent sent nothing but eco | decision log |
| M3 | A farm is sold, in any game | decision log `SellTower` |
| M4 | Lives: dead; or under 75 at any snapshot; or under 100 before round 7; or under the pro's in the seat by more than 5 at the round's end while the economy there is not above the pro's (behind on both; behind on lives only is printed, not counted) | TABLE, ladder json |
| M5 | Economy: under 0.97 of the pro's in the seat in more than one seat, or the median under the pros' median | TABLE (economy, FW near) |
| M6 | Cash idle: over $700 unspent for more than 600 ticks | decision log |
| M7 | Eco stall: no eco send for more than 600 ticks while the position holds and cash is at least $100 | decision log |
| M8 | A plan item was never bought by the round's end in half the seats or more (board at the game's end; a defence item with round r at round r's start; printed only: a defence item without a round, and the economy items from the first open one on when the cash at the end does not cover it or it is an eco item), or the economy list was bought out of order, or a tower type was bought twice for one list item | ladder json snapshots and `bot_actions`, decision log queue lines and answers |
| M9 | Powers: all three Red Hot Spikes spent before round 3; Tower Boost spent with more than `plan.spare` lives in hand and no rush on the track | plan, decision log |
| M10 | The plan holds a sale, a boost or a power | search result (`steps`) |
| M11 | Cost: a round's search over 180 s on a side | search result (`wall_s`) |

Not a mismatch: the bot buying a tower or upgrade against sends that are on its track; lives lost within
`plan.spare`; an economy lead smaller than the pro's when the pro used an eco power the bot cannot have (the TABLE
flags the seat with `*`).

## Round report (a few lines, sent with SendMessage to `main`)

```
method <name>, version <V>, round K, commit <hash>
plan: <the round's steps, one line>
table: pass N of 8; lives bot/pro median; economy bot/pro median; search seconds left/right
mismatches: <id> <seat> t<tick>: "<log line>" -> cause <file:line> -> fix <commit>, after: "<log line>"
passed up: <behaviour, lines>            (or: none)
not run / doubts: <...>
```

## Rules that hold for every method (CLAUDE.md, project rules)

No opponent inside the search (no recording, no recorded send). Nothing priced in dollars that is not money. No
sale and no boost in a plan. The loadout and powers are the constants. Decision code
(`bloonsim/decision_core/`) is shared by all methods: a change there is passed up first, with the reason, and made
only on `accepted`.
