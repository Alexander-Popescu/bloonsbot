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

## 7. Reading from decision logs (2026-11-13, later)

Six logged replays, one per death: `tools/league.py takeover one --pid <pid> --version worktree --bot tables
--allow-hash-seed --no-b --decision-log ...` in `wt/def-leak` after `merge main` and `tools/build_core.py` (the
build was stale). Logs and rows: `wt/def-leak/tmp_check/{lck,eul,gam,lls,fpwg,xeh}.log.jsonl` / `.jsonl`. Each run
ends with the cash of the stage's `def-leak` row ($1,272 / 760 / 1,170 / 3,161 / 1,613 / 734), so these are the
stage's games. The pros' and opponents' actions are from `game_data/datasets/real_matches_v8/inputs/<id>.json`.
Marks as above. The log keeps the 20 best-ranked ANSWER rows of a decision (`record.TOP_N`), so a row outside
them is not seen; where that limits a statement it says so.

Answer first:

1. **Class A of §3 is wrong as written.** In all six the hold forecast failed before any life was lost, 244 to
   1,135 ticks before the death. The core did not act because it had nothing to act on, not because the forecast
   said "holds" at that time.
2. **While the hold passes the ANSWER table holds the hold row and nothing else** (`counts.answer` 1 at every
   passing decision in LCK, GAM, FPWG, EUL; 2-5 in XEH) [V]. R3 has no row to buy, so every dollar goes to R4 / R5.
   The fast tier is 40 forks a decision (`league/bots.py` `TIERS`); a row costs 13 (12 threats + the natural fork);
   the passing-hold answers sit below the offence lab's rows (`defence.PRIO_ANSWER`) and never run.
3. **When the hold fails, rows arrive 3-4 a decision, cheapest first** (`defence._submit_answers` l.813), and a new
   root drops the queue (l.638-643). Free targeting rows and their compounds come first. In LLS no row above $140
   was forked in 1,130 ticks with $971-3,161 in cash; the pro's answer was one upgrade step.
4. **In a fork where the seat dies, every row reads the same leak** (the lives it had): LCK 85, GAM 87, LLS 63,
   EUL 25 in every logged row [V]. A row that is not enough alone therefore "saves 0" and the leak filter drops it
   (`leak_dropped` up to 53). There is no way to stack two rows, and no "sell and buy the strong thing" row shows
   a gain unless it holds alone.
5. The pros' answers were: a single upgrade step (LLS, EUL, XEH), a tier-4 chain plus firing its new ability, paid
   by farm sales (LCK, GAM), a power (FPWG, XEH: Lightning Bolts), and in LCK a 3-tier jump paid by selling two
   defence towers, 700 ticks before the rush.

### 7.1 Per position

Lives / cash; sellable = what stood. "Seen" = first decision with hold P(death) > 0.5 (or the first failing one).

| pid | takeover | death first seen | death | what decided in between |
|---|---|---|---|---|
| DUDOLCK/0@12374 | 88, $762; 2 farms 2-0, 2 Tack 2-3, Apprentice 0-0 | t13466: P 0.989, leak 84; 85 lives, $739. Before: P 0.001-0.004, leak 0-3 | ~t13773 (38 lives at t13742), $1,272, both farms | R5 eco send x18 ($8,100) t12374-13454; R2 "lethal" hold x11; Boost at t13670 (saves 18.8) |
| DUEKEUL/1@9916 | 25, $2,428; farm 2-0, Sub 0-2 | t9988: P 0.033, leak 0.7 ($228); t10126: P 0.838, leak 20.8 ($204). Before: P 0.006-0.017 | ~t10442 (25 lives until t10372, 4 at t10432), $760, 3 farms | R4 farm at t9916 and t9958 ($2,200), farm tier t10102 ($400); R2 "lethal" hold; one free targeting row |
| DUEKGAM/1@13104 | 87, $1,739; 4 farms, Chipper 2-2, Glue 2-1, 2-2 | t14616: P 0.715, leak 62; 87 lives, $724. Before: P 0.001-0.002 | t14860 (77 lives at t14796), $1,170, 5 farms | R4 farm + tier at S; R5 eco send x42; R2 "lethal" hold x18; two free targeting rows |
| DUDOLLS/1@13159 | 63, $2,071; 3 farms 2-0, Darts 0-3, 0-3, 3-0 | t13219 (S+60): P 0.690, leak 43; t13531: P 1.0, leak 63; $971 | t14354 (63 lives until t14047), $3,161 | R4 farm at S ($1,100); R2 "lethal": 3 free targeting rows, Dart 0-3 to 1-3 twice ($90 each), then hold x14 |
| DUEFPWG/0@7824 | 89, $1,179; 2 farms, 2 Chipper 0-0, Ace 0-0 | t8292: P 0.842, leak 75; 89 lives, $884. Before: passes | t9011, $1,613 | R5 eco send x28 from S; R2 "lethal": Ace flight path, Chipper 1-0 ($250), two targeting rows, Ace 0-1 ($200) |
| DUDOXEH/0@8698 | 117, $1,600; 3 Buccaneers, no farm in the loadout | t9016: P 0.069, leak 34.5 (a free targeting row "passes" at 0.003); t10354: P 0.47-1.0 from here on, leak 80; 102 lives, $319 | t10760, $734 | R5 eco send x29; R2: 4 free targeting rows; nothing bought |

Ticks before the death at which the hold first failed for good: LCK 307, EUL 454 (316 at P 0.84), GAM 244, LLS
1,135, FPWG 719, XEH 406.

What the forks lacked before that [V] inputs:

- LCK: his rush is RainbowGroup regrow (t13351), 5 ZebraGroup1 (t13387-13459), 3 WhiteGroup1, 2 PinkGroup1
  (to t13558), paid by selling a farm at t13325. The THREAT rows were at most 21 spaced Zebras (pd 0.003). The
  root in use at t13454 was from t13328; the first root after the rush started is t13466.
- EUL: 9 YellowGroup1 from t9948 to t10101, one every 10 ticks, against 25 lives and one Sub 0-2. The fork at
  t9958 has the first groups on the field and reads P 0.017; the stream is not continued in the fork (T2).
- GAM: Jam Packed (Bloon power) at t14471, then PinkGroup1 every 3-10 ticks from t14489 past t14900 (60+
  groups). The forecast turns 127 ticks after the stream starts; nothing in the THREAT rows is a stream.
- LLS: two LeadSpaced1 at t13184 / t13205 (after the takeover decision). Seen at the next decision.
- FPWG, XEH: his sends were not listed (one count only); the death is in the natural fork in both.

### 7.2 The menu at the decision where the death was seen, and the real answer

| pid | rows forked (of the enumeration) | kinds seen | best row against the hold | pro's answer in the window [V] inputs | in the menu? |
|---|---|---|---|---|---|
| LCK | 2 at t13466, 31 by t13670 (204 ticks); none above about $700 until two sell rows at t13742 | targeting 3, upgrade 2, upgrade+targeting 6, place 2, place_chain 1-4, economy 3, power 1; sell_fund 2 (late) | Boost: leak 65.3 against 84.0. Every other row: fork loses 85 | (a) t12488-12742: Apprentice 0-0 to 0-3, the third tier paid by selling both Tacks; (b) t13432-13568: sells 3 farms, new Tack, 4 tiers on path 2, fires its ability, sells it at t13651 | (a) no: 3 tiers on one tower is no row (`chain` is 2), and a defence sale is never allowed (R1); and the hold passed then, so no row was forked at all. (b) no: `place_chain` is 2 tiers, and no row fires an ability the row itself buys |
| EUL | 2, 6, 10 at t9988-10036; 17 by t10372, all at most $900 | targeting 3, economy, sell_fund 13 (upgrade, chain, place, place_chain, compound) | t9988: `sell:4483|chain:57.0->22` leak 0.02 against 0.69: dropped by `min_leak_drop` 1.0. From t10144: every row loses 25 | Sub 0-2 to 0-3 at t10028 ($1,750), one step | yes as a single step, sell-funded after the two farms; never forked ($1,750 is behind 17 cheaper rows) |
| GAM | 2 at t14616, 59 by t14790 | targeting, upgrade, power (DamageBoost), compounds, sell_fund (`sell:59|up:145.1->23` seen) | none: every logged row loses 87, the sell-funded Chipper 2-3 included | sells a farm t14623, Chipper 2-2 to 2-4 (t14642, t14649), fires its ability t14677; later sells it and rebuilds | the 2-tier chain is a row if it was enumerated (not in the 20 logged); firing the new ability is not |
| LLS | 2, 6, 9, 13, 16, 19 to t13471; then 9-13 a root | targeting 9, upgrade+targeting 6-8, upgrade 2 ($90), one at $140. Nothing dearer, ever | none real (all lose 63); the five rows taken were older-root rows read against a newer hold | one upgrade at t13516: tower -9 path 0 ([I] the 3-0 Dart to 4-0) | yes, a single step; never forked |
| FPWG | 3-14 | targeting / flight path, upgrade, compound; no power row in any record | flight path: leak 66.4 against 74.9 | Ace 1-0 at t8358, Lightning Bolts at t8471, 17 flight-path commands | Ace 1-0: a single step, not seen forked; the power: not offered; repeated flight-path changes: blocked by one targeting change per tower a round |
| XEH | 2-6 until t10354, then 9-14 | targeting, cheap rows; no power row in any record | targeting: leak 73.7 against 80.0 | Buccaneer 0-1 to 1-1 at t9652, Lightning Bolts at t10264 | upgrade: a single step (cash went to eco sends); the power: not offered |

Cost against cash + sellable: the logged rows cost $0-900 (LCK to $1,400) against cash $204-1,170 plus one to
five farms; no logged row came near the budget. The rows that would use it (single steps above about $1,000,
sell-funded chains) are last in the cost order.

`lab/answers.py` as read [V]: generators `_upgrade_drafts` (one tier, and `chain` = two tiers of one path),
`_place_drafts` (place, place + 1 or 2 tiers), `_targeting_drafts`, `_ability_drafts` (only abilities ready on the
standing board), `_power_drafts` (held defensive powers the engine accepts now), compounds of two rows.
`_funding` turns any row dearer than the cash into a `sell_fund` row with the shortest prefix of the sell order:
farms, then banks, then defence towers by lowest value. So farm sales can fund any row, and a defence-tower sale
can appear in a row, but `rules.py` `emergency_sells_ok` (l.761-766) refuses every row that sells a defence
tower. No path of 3-4 tiers on one tower, no place + 3-4 tiers, no "upgrade, then fire the ability it gives".
`MAX_SPECS` 300 never binds; the lab's fork count does.

### 7.3 Classification

| pid | forecast late | eco spending before | cut by the lab's order / budget | menu lacks the answer | forecast of a row wrong | other |
|---|---|---|---|---|---|---|
| LCK | yes (rush not among the threats; seen 115 ticks after it started) | yes ($8,100 of eco sends while the pro built Apprentice 0-3) | yes (no row above about $700 in 204 ticks) | yes: 3-tier jump with a defence sale; new tower + 4 tiers + its ability | not shown | every row dies in the fork: no partial credit |
| EUL | yes (stream, T2) | yes ($2,200 of farms in the first 42 ticks, forecast 0.006-0.017) | yes (Sub 0-3 never forked) | no | `min_leak_drop` dropped the one row that lowered the leak at t9988 | 25 lives |
| GAM | yes (stream after Jam Packed) | yes (42 eco sends) | no (59 rows) | yes: chain to tier 4 + its ability | unknown: Chipper 2-3 reads dead; not checked against a replay | no partial credit |
| LLS | no (1,135 ticks) | farm at S only | **yes, alone sufficient** | no | not reached | older-root rows read as savings |
| FPWG | no (719 ticks) | yes (28 eco sends) | yes (at most 14 rows) | the power; flight-path repeats | not shown | older-root rows |
| XEH | no (first at t9016) | yes (29 eco sends with a hold leak of 34-73 lives and P passing) | yes | the power | a free targeting row "passed" at 0.003 with leak 3.6, lives then fell | no farm to sell |

Rule ordering (R2 held with a helping row on the table): not seen in any of the six. Where R2 held, no row on
the table lowered the leak.

### 7.4 T1, T2, T3 of §5 after the logs

- **T1 (falling lives fail the hold): no use in any of the six.** The hold had already failed 244-1,135 ticks
  before the first life was lost.
- **T2 (his send stream in the forks): EUL and GAM yes; LCK partly** (a 200-tick burst, also a root 126 ticks
  old); LLS no; FPWG, XEH not determined.
- **T3(a) (several rows a decision): no use as written**: with every row reading "saves 0" there is nothing to
  rank. It needs B4 below first. **T3(b) (economy waits while lives fall): no use**: lives fall last. The eco
  that cost the games was bought while the hold passed. A variant on the hold's expected leak instead of fallen
  lives would act in XEH only (leak 34-73 with P passing).

### 7.5 Changes, ranked by positions

Lab cost unit: one row = 13 forks on these boards; the fast tier is 40 forks a decision.

| # | positions | brief |
|---|---|---|
| B1 | LLS, EUL, XEH, FPWG, LCK | `bloonsim/lab/defence.py` `_submit_answers` (l.810): when the hold fails, order the rows by what they can do, not cheapest first. New `DefenceLab` field `urgent_order` ("strong_first" default, "cost" = today): first, per standing defence tower and path, the dearest single step or chain that cash + farm / bank sales pay; then the place rows the same way; then at most `urgent_free_rows` (start 2) free rows; compounds of an upgrade with a targeting change last. In `refresh` (l.638-643) a new root whose hold still fails keeps the order position: rows already read on the previous root go to the back. Lab cost: none, the same forks in another order. |
| B2 | LCK, GAM, FPWG, EUL, XEH (the passing phase of all five) | Same file: when the hold passes and its expected leak is above 0, or the cash is above `answer_cash_trigger` x the round's reserve (start 3), give the answers `answer_forks_min` rows a decision (start 1) ahead of the offence lab, in B1's order, so R3 has rows. Lab cost: 13 of the 40 forks a decision taken from the offence lab. |
| B3 | LCK, GAM (+ any all-in) | `bloonsim/lab/answers.py`: new `_deep_drafts(c)` called from `enumerate_answers` after the chains: per standing non-eco tower and path the chain to every legal tier 3 and 4 steps on (kind `chain`), per loadout type place + 3 and + 4 tiers (kind `place_chain`), priced tier by tier, kept only when cash + the allowed sales pay it. Parameters: `DEEP_MAX_TIERS` 4, `DEEP_MAX_ROWS` 8 (deepest affordable first). Lab cost: up to 8 rows = 104 forks = 3 decisions on the fast tier, once per root; with B1 they run first. |
| B4 | LCK, GAM | Same file: a row whose last tier gives the tower an ability slot (`engine.abilities.tower_ability_slots` on the tier after the upgrade) gets `UseAbility(tower, slot)` appended one human gap later; `apply_answer` binds it for a new tower as it does the tiers. Parameter `FIRE_NEW_ABILITY` (bool). Lab cost: none (the same rows). Needs a design answer if the engine arms a bought ability with a cooldown first. |
| B5 | LCK, GAM, LLS, EUL | No partial credit in a dead fork. `defence.py` `_answer_row` / `rules.py` `expected_leak` (l.1384): when the fork ends dead, read the leak uncapped (the lives the fork would have lost, or the tick of death) so a row that delays the death ranks above the hold; then T3(a) can stack rows. Field `uncapped_leak: bool`. Needs a check that the fork record carries either number; if not, this is a design question. Lab cost: none. |
| B6 | LCK only | Defence-tower sales inside a row: `rules.py` `emergency_sells_ok`: field `swap_defence_sells: bool` (start off): a row may sell defence towers other than its target when the defence value it buys is at least `swap_min_x` (start 2.0) x the value it sells. `answers._funding` already orders them last. Lab cost: none. |
| B7 | EUL | `rules.py` l.803: `min_leak_drop` never drops a row whose P(death) passes the floor while the hold's fails. |
| B8 | LLS, FPWG, GAM, XEH (noise, 5 of LLS's decisions) | `rules.py` `decide`: an answer row whose `base_tick` is older than the hold's is not compared with that hold (`saved`, `pd <`); it waits for its own reading. |
| B9 | FPWG, XEH | A read, not a build: does the takeover seat hold the pro's powers (Lightning Bolts was the pro's answer in both; no power row is in either log)? `league/takeover.py` seat construction and `answers._power_drafts`. |

Order: B1 and B2 first (five positions each, no new rows), B8 and B7 with them (small), then B3 + B4 together,
B5, B6.

### 7.6 Not determined, never run, doubts

1. Rows outside the 20 logged per decision were not seen (LCK, GAM): whether `sell|chain` to Chipper 2-4 or a Tack
   2-4 step was enumerated or forked is unknown.
2. No changed build was run. Whether the pros' answers would read as helping in the forks once forked (LLS Dart
   step, EUL Sub 0-3, GAM Chipper 2-4) is unknown; B1-B4 put them on the table, they do not prove the forecast
   credits them.
3. LLS "tower -9 path 0 = Dart 3-0 to 4-0" is inferred from the placement ordinal and the end board.
4. FPWG and XEH: his sends were not listed; "the death is in the natural fork" is from the hold row only.
5. XEH t9016: a free targeting row read P 0.003 / leak 3.6 against the hold's 34.5 and the core relied on it for
   1,300 ticks. Whether that row's reading was right was not checked.
6. LCK: the natural fork goes from 0 to 85 lives lost between the roots of t13328 and t13466. The root age (126
   ticks at t13454) is part of "late"; the refresh cadence was not read.
7. Record ticks are the recorded ones; the replay re-times them to the simulator's round starts, so "N ticks
   after" between a recorded action and a log tick can be off by the re-timing.
8. The worktree `wt/def-leak` now has a merge commit of main (as instructed) and a rebuilt core; `tmp_check/` is
   untracked. The first run crashed on the stale build (`ForkPoolError`) and left no row under `results/`.
9. One process at a time was kept; no league command was run. The six runs took 6-53 s each.
