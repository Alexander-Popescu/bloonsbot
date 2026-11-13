# Loss reading: the table core at the takeover stage, 60 positions (2026-11-13)

Answer first:

1. The table core dies in the same 6 positions in `tables-v2` and `def-leak` (5 of them plus 2 more in `eco-a1`).
   In all 6 it dies **with money**: $553-3,160 in cash and one to five farms unsold. The search core and the pro
   both turned cash and farms into defence there (or, twice, the search core killed the recorded seat first).
2. `def-leak` does play differently: 20 of 60 rows differ from `tables-v2`, 40 are identical. The ok / alive flags
   are the same in all 60, so the three counts are equal by outcome, not because the switch is dead.
3. **The decision log could not be read: the takeover path builds the bot with no log sink** (`takeover.py` l.952
   `make_bot(..., None)`), and no allowed command adds one. Question 3's "rule by rule, P(death) by tick" is
   therefore **not answered**. The classes below come from the result rows (first move, moves, end board, cash,
   death tick), one inputs file and the code. Each is marked.
4. No position is "poorer but alive": every not-ok row of the table core that is alive fails on **lives**, none on
   wealth (`a-w`).

Marks: **[V]** = read from a row, a log line or a code line; **[I]** = inferred.

Sources: the stage log (`.../tasks/by02zhmjr.output`), rows
`game_data/league/positions/results/<version>/fast.jsonl`, position lines
`game_data/league/positions/parts/<match>.jsonl`, verdicts `game_data/league/versions/<version>.json`, inputs
`game_data/datasets/real_matches/positions_v6/dataset/inputs/DUEKEUL.json`, code in `wt/v-<version>/bloonsim/`
(line numbers are the pinned worktree's).

## 1. Positions where the table core is dead and the search core alive

[V] `versions/tables-v2-7f0cb42-44136fa3.json` and `versions/def-leak-90e5ee8-44136fa3.json`
`deaths_where_champion_lived` (the same list). Wealth = the row's `wealth` at the end. "Start" = the seat at S.

| pid | round, map | pro's loadout | start: lives, cash, board | pro at E: lives / wealth | search: lives / wealth | tables-v2: death tick, cash / wealth | def-leak | eco-a1 |
|---|---|---|---|---|---|---|---|---|
| DUEFPWG/0@7824 | 7, supermonkey | Ace, Farm, Chipper | 89, $1,179; 2 farms, 2 Chipper 0-0, Ace 0-0 | 89 / 27,924 | 48 / 30,604 (not ok: lives) | dead t9290 (S+1466), $1,262 / 27,471 | dead t9011, $1,613 | dead t9199, $1,705 |
| DUDOLLS/1@13159 | 10, temple | Farm, Dart, Ace | 63, $2,071; 3 farms 2-0, Darts 0-3, 0-3, 3-0 | 63 / 29,297 | 56 / 28,601 (not ok: lives) | dead t14354 (S+1195), $3,161 / 27,265 | same row as tables-v2 (same digest) | dead t14191, $4,261, 0 moves |
| DUDOXEH/0@8698 | 8, indoor_pools | Buccaneer, Tack, Super | 117, $1,600; 3 Buccaneers | 102 / 23,051 | 115 / 22,186 (ok; game over t9709) | dead t10740 (S+2042), $554 / 23,744 | dead t10760, $734 | dead t10728, $1,384 |
| DUDOLCK/0@12374 | 12, shipyard | Tack, Apprentice, Farm | 88, $762; 2 farms 2-0, 2 Tack 2-3, Apprentice 0-0 | 88 / 23,803 | 79 / 27,910 (not ok: lives) | dead t13776 (S+1402), $1,367 / 30,117 | dead t13773, $1,272 | dead t13770, $3,900, 0 moves |
| DUEKGAM/1@13104 | 12, offside | Farm, Chipper, Glue | 87, $1,739; 4 farms, Chipper 2-2, Glue 2-1, 2-2 | 87 / 34,566 | 16 / 38,412 (not ok: lives) | dead t14860 (S+1756, 30 ticks before E), $845 / 41,610 | dead t14860, $1,170 | alive, 35 lives / 36,882 |
| DUEKEUL/1@9916 | 8, ghostly_coast | Sub, Farm, Chipper | 25, $2,428; farm 2-0, Sub 0-2 | 25 / 27,160 | 25 / 27,339 (ok) | dead t10449 (S+533), $1,720 / 24,247 | dead t10442, $760 | dead t10437, $2,924, 0 moves |

`eco-a1`'s 7 [V] the stage log's DEAD lines: the five above without DUEKGAM, plus DUDOSSF/1@2279 (round 3,
supermonkey, start lives not read, pro 87 / 20,086, search 90 / 22,025, eco-a1 dead with $1,740) and
DUEKGVC/0@2990 (round 3, offside, pro 124 / 20,764, search 77 / 23,554, eco-a1 dead with $1,543).

The other 4 positions that differ between `tables-v2` and the search core [V] `differ`:

| pid | round, map | pro lives / wealth | search lives / wealth | tables-v2 lives / wealth | who is ok |
|---|---|---|---|---|---|
| DUDOSSF/1@2279 | 3, supermonkey | 87 / 20,086 | 90 / 22,025 | 67 / 22,128 | search |
| DUDOTXX/1@12579 | 11, wattle_resorts | 98 / 39,010 | 98 / 39,909 | 24 / 39,957 | search |
| DUDOLLS/1@10832 | 8, temple | 63 / 26,125 | 67 / 27,735 | 9 / 26,951 | search |
| DUDOFOY/0@8292 | 8, interchange | 89 / 21,554 | 78 / 24,142 | 89 / 25,349 | tables |

In all four the table core's wealth is equal to or above the search core's. It loses on lives only.

## 2. Is `def-leak` playing differently from `tables-v2`?

**Different play, equal counts.** [V] the two versions' 60 log lines side by side (bot lives / cash / income /
wealth):

- 40 positions have identical lines. One checked by digest: DUDOLLS/1@13159, `f800533066e2...` in both rows.
- 20 differ: DUDOHBO/0@2989 (lives 59 against 73), DUEKAXP/1@2273, DUDOSSF/1@2279 (67 / 70), DUDOTXX/1@12579
  (24 / 13), DUDOFOY/0@2265 (61 / 116), DUEKWLS/0@13805 (cash $2,924 / $9,643), DUDOMCS/0@2990 (92 / 101),
  DUEFPWG/0@7824, DUEKGVC/0@2990, DUEKDAF/0@6737 (49 / 96), DUDODFP/0@14902, DUEKCRA/0@2988 (32 / 33),
  DUDOABA/0@16266, DUEKDSG/1@14231 (35 / 43), DUDOXEH/0@8698, DUDOLCK/0@12374, DUEKVVV/1@5890 (111 / 88),
  DUDOLLS/1@10832 (9 / 10), DUEKEUL/1@9916, DUEKGAM/1@13104.
- No ok flag and no alive flag differs, so ok 34, dead 6 and differ 10 come out the same.
- The switch is read: `rules.py` l.568 `leak_priced_defence: bool = True`, used at l.771; the version's params are
  `{}` and `bots.make_core` builds `LIVE_CORE` with the pinned worktree's defaults [V].
- Why 40 are identical [I]: the switch changes which row is taken once R2 / R3 fires, not when they fire. Where
  the hold reads as passing with no expected leak, both cores take the same farm and eco steps.
- Among the positions alive in both, `def-leak` ends with more lives in 8 (largest: DUDOFOY/0@2265 +55, DUEKDAF
  +47) and fewer in 3 (DUEKAXP -3, DUDOTXX -11, DUEKVVV -23). In DUEFPWG it dies 279 ticks sooner. None crosses
  "pro's lives - 3".

`farm-spot`: its first 16 lines are identical to `tables-v2`'s [V]. Its other 44 were not played when read.

## 3. The six deaths

Not available: rule tags, P(death) and expected leak per decision, the rows on the table. What the rows give:

| pid | table core's play [V] | what the pro did S..E [V] | what the search core did [V] | class |
|---|---|---|---|---|
| DUEKEUL/1@9916 | t9925 places a farm (first decision, S+9); later a Chipper 0-0 and Sub 0-2 to 2-2; 7 moves; dead 533 ticks after S with $1,720. `def-leak`: farm, farm tier, no defence. `eco-a1`: nothing, $2,924 | Sub 0-2 to 0-3 at t10028 ($1,750), then a farm; loses 0 lives | sells the farm 2-0, Sub to 4-2 (defence $5,951); keeps 25 lives | A + C |
| DUDOLLS/1@13159 | t13168 places a farm; two Dart tiers (0-3 to 1-3); 3 moves in 1,195 ticks; dead with $3,161 | +1 farm, Darts to 2-3, 2-3, 4-0 (defence $2,921 to $5,323), cash to $10 | farm, then Ace 2-2, Dart 3-2, Darts 2-3 (defence $7,081), cash to $6 | A |
| DUDOLCK/0@12374 | t12383 eco send; 27 moves, one defence buy (Apprentice 0-1, $250); both farms kept; dead with $1,367 | sells both farms and both Tacks; Apprentice 0-3 alone; $3,525 cash; loses 0 lives | sells one farm; Apprentice 2-3 (defence $8,690) | A + B |
| DUEKGAM/1@13104 | t13113 places a fifth farm; adds a Glue 0-0; 59 moves; 5 farms kept; dead 30 ticks before E | sells 3 of 4 farms; 2 Chipper 2-3 + Glue 2-1 (defence $8,097) | farms to 6, cheap Chipper and Glue; ends on 16 lives | C + A |
| DUEFPWG/0@7824 | t7833 eco send; 26 moves; Ace 0-0 to 1-1 ($700); dead with $1,262 | farm tiers, Ace 2-0, sells one Chipper | farm, Ace 1-0; 48 lives; game over at t10464 before E | B + C |
| DUDOXEH/0@8698 | t8707 eco send; 39 moves; one Buccaneer tier ($180); dead with $554 | Buccaneer 0-1 to 1-1; loses 15 lives | no purchase, 31 moves, cash to $2; game over at t9709 with 115 lives | B + C |

Classes:

- **A. Forecast said "holds" and was wrong** (EUL, LLS, LCK; contributing in GAM). [I] The evidence is indirect:
  the core took no or almost no defence purchase while holding $1,400-4,300. `def-leak`'s "lethal" never takes the
  hold while a row lowers P(death) or the leak (`rules.py` docstring l.513-515 [V]), and its R3 fires on any
  expected leak above 0, yet `def-leak` bought no defence in EUL, LLS and GAM and none in LCK. So the hold read as
  passing with no leak, or no affordable row read better than the hold.
- One known reason [V] `lab/defence.py` l.95: "his ongoing eco stream is not replayed" in the forks, and l.88-90:
  only his rush is played. In EUL the recorded seat sent 2 Green groups and 9 Yellow groups between t9945 and
  t10101 [V] inputs file. That is a stream, not a rush, and the seat had 25 lives.
- **B. Answer too weak** (FPWG, XEH, LCK): one cheap tier bought ($180-700), cash left at death. `tables-v2` takes
  the cheapest passing row and one row per decision (`rules.py` l.778, l.902 [V]).
- **C. Cash to economy just before or during the leak** (EUL, GAM farm at S+9; FPWG, XEH, LCK eco sends from S+9
  and through the window: 26-59 moves). R4 buys a farm on the reserve alone when the farm has no forked row of
  its own (`rules.py` l.939-940 [V]); whether that branch was the one taken is [I].
- Not seen: crash, stall, timeout (0 in the verdicts [V]); a start mismatch (`start_diff` empty in every row [V]).
- Not checked: whether the core mis-reads a board it did not build. One code fact [V] `rules.py` l.841: R0 (the
  opening line) runs while round <= 3 and the opening is not marked done, so a round-3 takeover runs opening steps
  on the pro's board. None of the six deaths is in round 3; 17 of the 60 positions are.

Two search "survivals" are kills, not defences [I]: in DUDOXEH and DUEFPWG the search row's `end_tick` is before E
with the bot alive, so the recorded seat died. A recorded seat does not answer a rush.

## 4. Alive but worse than the search core (lives, not wealth)

| pid | what the search core did that the table core did not [V] end boards |
|---|---|
| DUDOSSF/1@2279 | sold the farm and the Chipper, Apprentice to 2-1 (defence $2,151); table core: Apprentice 1-1 only, $1,150 unspent |
| DUDOTXX/1@12579 | a second Engineer to 0-2 (defence $9,850), cash to $8; table core: Engineer 0-0, $738 unspent, 74 lives lost |
| DUDOLLS/1@10832 | board at E equal to the start (first move a Dart upgrade at t10901), cash to $28, 43 moves, so the money went to sends [I]; table core's defence value fell ($2,921 to $2,351), it kept $1,948 and lost 54 lives |

DUDOLLS/1@10832: how the table core's Darts went from 0-3, 0-3, 3-0 to 0-3, 1-0, 1-3 is not explained by the row
(a sale and a re-buy, [I]); the core never sells a defence tower by R1, so this needs the log.

## 5. Changes

T0 is a tool, and it comes first: without it the next reading is again from end boards.

| # | turns | brief |
|---|---|---|
| T0 | the reading | `bloonsim/league/takeover.py`, `main` (`one`) and `play_once`: an option `--decision-log PATH` on `takeover one`; when given, `play_once` passes a `row.ForecastSink` (or a plain gzip jsonl sink) to `make_bot` instead of `None` (l.952). The stage never passes it. `tools/tables_log.py` then prints it. |
| T1 | EUL, LLS@13159, LCK, GAM; lives in LLS@10832, TXX | `bloonsim/decision_core/rules.py`, `RuleCoreV2.decide`, before R2 (l.775): when our lives fell in `falling_window_ticks` by at least `falling_fail_share` of our lives (new field, start 0.10, tuner 0.03-0.30; 0 = off), the hold is treated as failing whatever it forecasts, so R2, its farm-sale emergency and "lethal" act. The lives lost are observed, not forecast. Build on `def-leak` (its choice of row). |
| T2 | EUL, LLS@13159, GAM (the stream), FPWG, XEH | `bloonsim/lab/defence.py`, the hold / natural fork (`DefenceLab`, where `HIS_POLICY` is recorded, l.474, l.590): replay his eco stream in every fork: his sends of the last `his_stream_window_ticks` (new field, start 600; 0 = off) repeated at the same rate to the fork's end. Removes the limit stated at l.95. |
| T3 | FPWG, XEH, LCK (weak answers); GAM, EUL (farm at S+9) | `rules.py`: (a) while lives fall, R2 may take up to `r2_rows_while_falling` rows in one decision (new field, start 3; 1 = today), each the best remaining by `def-leak`'s net value, cash and allowed farm sales shared; (b) R4 in "reserve" mode (l.939-940) and R5 are skipped while lives fell in the window: field `eco_waits_while_falling: bool = True`. |

Ranking by positions: T1 (4 deaths + 2), T2 (3-5, but it is lab work and its size is unknown), T3 (3 + 2).

Already attempted:

- `def-leak` is the row choice (largest net value, no noise rows, R3 on expected leak). It does not change when
  R2 fires and it trusts the same forecast. It did not turn the deaths because in 4 of 6 no defence row was taken
  at all [I]; it did raise lives in 7 positions.
- `eco-a1` holds cash back (0 moves in three deaths, 2-6 in others). It turned DUEKGAM (alive, Chipper 2-3 bought
  from the saved cash), which supports T3(b). It did not turn the others: the saved cash was not spent on defence
  ($2,924-4,261 at death), and it lost two more round-3 positions and two on wealth (`al-`: DUAGFDM, DUEFRCU).

The stage also needs ok 36: turning a death to "alive" is not ok unless lives stay within 3 of the pro's. The
search core is ok in only 2 of these 6. The two extra oks have to come from DUDOSSF/1, DUDOTXX or DUDOLLS@10832.

## 6. Not determined, never run, doubts

1. No decision log of any takeover game exists. Classes A, B, C are inferences from end boards and counts.
2. No position was replayed. One `takeover one` (DUEKEUL, pinned `tables-v2`, `--out` in the session scratchpad)
   was refused before play: `HashSeedError` (the allowed `python3 -I` shape does not fix string hashes). It was not
   retried with `--allow-hash-seed`. Its crash row is in the scratchpad file only, not under `results/`.
3. The recorded opponent's sends after S were read for DUEKEUL only. For the other five the threat is unnamed.
4. "Game over before E with the bot alive = the recorded seat died" (DUDOXEH, DUEFPWG) is read from `end_tick`,
   not from a lives figure of the other seat; the row carries none.
5. Whether T1's trigger would have fired in time in DUEKEUL (25 lives, dead in 533 ticks) is unknown.
6. `eco-a1`'s diff was not read; "holds cash back" is from its rows.
7. DUDOLLS/1@10832: the table core's defence value fell during the window; unexplained.
8. The positions' `inputs_dir` is `positions_v6/dataset`, while the league's records now come from
   `real_matches_v7`. Not checked whether the takeover seat should follow.
9. The position counts for `eco-a1` beyond the death list and the two `al-` rows were not tabulated.
10. `farm-spot` was compared on 16 lines only.
