# Phase 2 economy, revision 2: brief (one revision, two changes)

Branch `p2_eco` at `d4f66e9e`, worktree `wt/p2_eco`. Read from the code and from `wt/p2_eco/game_data/test/p2_dev2.json`
against `wt/p0_livefix/game_data/test/p0_push.json` (64 push games: 8 pushes x 8 maps; a map's game is the same in
every push until the push round, so the figures before the push are 8 trajectories). Nothing was run for this brief.

## What the data shows

| | baseline (main) | `p2_eco` |
|---|---|---|
| income r5 / r8 / r10 / r15 | 250 / 257 / 261 / 285 | 312.5 / 359.0 / 359.0 / 359-360 |
| cash in hand r5 / r8 / r10 | 466 / 632 / 984 | 1,007 / 580 / 1,147 |
| cash in hand r15 / r18 (games not yet pushed) | 26-2,842 (in_ruins P5: 2,842 / 45) | 4,778 / 11,069 |
| lives at the push round's start | 124-150 (150 on most) | 74-103: baggage 79, cards 103, game 93, in_ruins 90, interchange 89, mountain_pass 74, shallow_river 86, sprinkler 82 |
| push deaths | 12: P3 1, P5 1, P6 5, P7 5 | 13: P2 2, P5 3, P6 3, P7 5 |

1. The test's "income" is `players[slot].income` (`tools/ladder_lib/game.py:74`, `tools/net.py:1230-1233`): the eco
   income per 6 s payout, no farm bananas. The reference figures (405 / 842 / 1,047) are the record's `round_state`
   income at the round start (`REFERENCE_FWC_2026-11-27.md:6-8`): the same quantity. The comparison is like for like.
   Farms on top, as bananas per round x 0.98 over a 3.7-payout round: the bot at round 10 (2.88 farms, mostly 2/0,
   about 1,020 bananas) adds about 270 per payout; the winners (3.1 farms at tier 2, about 1,260) about 330.
2. Income is the same number on every map from round 8 to round 25 (e.g. baggage_claim 356.5 at rounds 8, 10, 12,
   15, 18, 20, 22, 25): no eco send is made after round 7. Cash then piles up: 4,778 at round 15, 11,069 at round 18,
   with nothing bought between.
3. The cause is in `player.py:645-651,665`: a move is a candidate only when its payback is at most
   `h = plan.horizon - now`. `plan.horizon` (`plan.py:178-181`) is the table start of round `max(19, round + 4)`.
   From round 15 on `h` is exactly 4 table rounds. Every farm step needs 4.24 rounds or more (math doc section 4:
   new farm 4.242, 3/0 to 4/0 4.724, the others 6.4-6.8) and an eco send needs 150 s; the table rounds are 11-23 s
   (`ledger.round_ticks` = spawn window + 2 s: rounds 1-8 are 13.7, 11.1, 13.0, 19.9, 14.6, 14.1, 22.6, 19.2 s, from
   the fail-safe column of `SPOT_AND_ROUND_FACTS_2026-11-25.md` section B less `FAILSAFE_EXTRA_S + r`). So from round
   15 no move is a candidate at all, and eco (150 s) drops out when about 11 table rounds are left, at round 8.
4. All lives lost before the push are natural (the push opponent sends nothing before its round): 47 to 76 per map,
   all before round 11 (the P8 games, pushed in round 11, start the push with the same lives as the P7 games,
   pushed in round 24). They are lost with cash in hand (mean 1,007 / 580 / 1,147 at rounds 5 / 8 / 10). The path:
   `react.defend`'s `holds` is `within(...)` (`react.py:565`), so a base fork whose natural leak is inside the budget
   "holds" and no answer is forked (`react.py:626-628`). The budget is re-based on the lives of each think
   (`react.py:120`: 150 allows down to 82.5, 96 allows down to 60).
5. The defence standing at round 12 is thinner than the baseline's on the two maps that die to P2 (20 regrow
   rainbows, round 13): game has Apprentices 0/3, 0/2 and a Chipper 1/0 with 665 cash (baseline: 1/1, 1/1, 0/3, 0/1,
   0/1 and a Chipper, lost 0 of 150); interchange 1/2, 0/3 and a Chipper with 1,567 cash (baseline 1/3, 1/1, 0/2,
   0/0, lost 0 of 150). The baseline bought those towers through `defend`'s natural bar (`nat0`), which this
   branch removed.
6. P5-P7 deaths happen with 3,100 to 10,100 cash in hand at the last round start before the death (in_ruins P5:
   10,134 at round 20, Apprentices 1/3, 0/3, 0/3, 0/3, no Chipper, loses all 90 lives to one BFB; the baseline, cash
   26, lost 0 with two 3/x farms to sell). Why the cash was not turned into an answer is not readable from the JSON.

## Change 1: no end round in the payback rule

File `bloonsim/decision_core/player.py`, `PlanPlayer._choose_eco_action` (lines 630-673).

The rule: the remaining match is read from the think, not from a round. While the last think found the position
holding, no end of the match is in sight and every move with a positive gain is a candidate, ranked by payback.
While it does not hold, no economy purchase is made; that is `react.money_step` (`react.py:77-87`) and stays as it
is. The cash kept for defence stays `_defense_reserve`.

- Delete `h` (line 645).
- Line 646: `opts = list(self._farm_steps(st, me)) if farms else []` (no `o[0] <= h`).
- Line 651: `min([c for _t, _a, c in opts] + [cs])` (no `ts <= h`).
- Line 662: the hold test becomes `if n <= 2:` (the farm step has the strictly shorter payback, tested at line 656,
  and is covered within two payouts; the `h * (1 - t / ts)` term goes).
- Line 665: `k = 0 if cs == inf else min(P._room(st, me), int((surplus + 1e-6) // cs))`.
- Docstring: the sentence "A candidate pays back within the horizon H" and the `wait < H (...)` clause go; state the
  rule above.
- `plan.horizon`, `END_ROUND`, `MIN_ROUNDS_LEFT` stay: `plan.economy` (the score of a fork's end) reads them.

What the bot then buys, by the math doc's numbers. Each think: a farm step whose payback is under the send's 150 s
and that the surplus covers is bought; one that two payouts cover (short by at most 2 x income, about 720 at income
360) is waited for, at most 12 s; otherwise the whole surplus goes to the eco send, up to the queue's room.
- Rounds 6-9: GreenGroup1 (60, +2.4) then YellowGroup1 (75, +3); the 400 and 1,500 farm upgrades and a new farm
  (1,100) when the surplus is within two payouts of them.
- Rounds 10-12: PinkGroup1 (90, +3.6) from the cash above the late defence's price (`_late` is open, `farms=False`).
- Rounds 13-15 and on: PinkGroup1 with all the surplus. 2/0 to 3/0 (3,200) and 3/0 to 4/0 (12,500) are bought only
  when the surplus is within two payouts of them, which a streamed send prevents: farms stay at 2/0, as the
  winners' do at round 10-12 (top farm tier 2.0-2.5).

## Change 2: `defend` buys the answer the cash pays; the life budget only licenses economy

File `bloonsim/decision_core/react.py`, `defend` (lines 513-728). `within`, `licensed` and `reserve` are not touched:
goldenPlan's wording (permit an economy purchase when the natural-bloon fork has no death risk, no regrow runaway
and leaves `max(60, 0.55 x current lives)`) stays the rule of `licensed`, and only of it for natural bloons.

Restore `defend`'s natural bar from main (`git -C <repo> show main:bloonsim/decision_core/react.py`, the lines the
diff removed):
- `nat0`: the fewest lives lost to the round's own bloons by a line the cash buys now. Set to the base fork's
  `f[2] - f[5]`; when that is above 0 and not `zero`, every answer the cash pays (`group not in (2, 3)`, no `sells`,
  not `short`) is forked first (stage `"nat"`, with its `late(...)` deadline cut and the `"nat" in cut` return, and
  the `forked` dict the later stages reuse), and `nat0` is the least natural loss among them.
- `holds = lambda f: f[0] == 0 if zero else within(f, lives, me, pr) and f[0] - f[5] <= nat0 and
  P.past(f[5], lives, start, pr) == 0` (`within` replaces main's `after(lost) >= HALF_LIVES` term, as it does now).
- The base returns "holds" only `if base[6] and "nat" not in cut`; the two loops use `forked.get(id(a)) or
  fork(a.actions)` again.
- Docstring: main's sentences on the natural bar and the `"nat"` stage, with the budget named for the lives bar.

Why this one and not a floor fixed at the match's starting lives: with a fixed floor the first 54 lives would still
leak with cash in hand (finding 4) and the round-12 defence would stay thin (finding 5); the baseline, with this
bar, starts every push at 124-150 lives and loses 0 to P2 on the two maps that die now. The compounding stops
because a natural leak is let through only when no purchase from cash reduces it, at any lives.

## Expected effect on the pass criteria

| criterion | now | expected | basis |
|---|---|---|---|
| push income r10 >= 360 | 359.0 | 375-400: pass | the cash that now sits from round 8 (+567 by round 10) goes to sends at 25 per +1; change 2 takes some of it for defence |
| push income r15 >= 650 | 359-360 | 520-620: at risk | the 4,200 that piles up between rounds 8 and 15 is +168; sends from round 8 compound it; the farm steps and change 2's defence come first |
| push deaths <= 12 | 13 | 10-13 | P2's two deaths are the thin round-12 defence (finding 5); P5-P7 are open (finding 6) |
| main groups 0 losses | 2 losses in the first 101 of 149 games (53 wins, 46 draws; the run was not over when this was written) | not known | `held|live:arena_20261107T021257Z|seat|0` dies in round 21, `held|live:e10_match14_ceramic|seat|0` in round 24; no trace read |

## Open, not in this revision

- The round length in `_farm_steps` (`player.py:693`, `plan._length` = `ledger.round_ticks`) is the earliest end of
  a round; the recorded medians of rounds 1-8 are 2.7 to 6.5 s longer. Farm paybacks are understated by that share
  against the send's. Not changed: with change 1 the ranking is decided by what the surplus covers, and the JSON
  does not hold the test's round lengths.
- A new farm ranks by its chain to 4/2 (4.242 rounds, 22,450), which no game in the test reaches.
- The regrow test (`react.py:122-124`) reads every natural regrow bloon alive at the fork's end; `defend`'s forks end
  1,200 ticks ahead, mid-round, so a regrow bloon still on the track counts. No row or log records it: whether it
  ever fired in the test is not known.
- `react.reserve` (`react.py:919-957`): its value is not in the JSON. At round 5 five maps hold 1,095-1,917 while a
  42-60 send is a candidate; the reserve, a `licensed` refusal or the two-payout hold can each be the cause. When no
  purchase holds, the reserve is the full cost of the purchase that loses fewest lives, with no farm sale taken off
  (`react.py:956-957`), unlike the line above it.
- Finding 6: why 3,100-10,100 cash is not spent on an answer in the P5-P7 deaths. One game's decision log
  (`push|P5|in_ruins|0`) would show it.
- `LATE_SET` (`plan.py:60-61`) is a round table; Phase 3.
