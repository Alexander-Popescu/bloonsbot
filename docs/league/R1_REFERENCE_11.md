# Round 1, the 11 failing seats: the reference side (wave 3, 2026-11-14)

Working notes of the reference-side agent; filled as runs finish. Verdict: whole position at T(3), W = FW + 20 x
lives, P from the record. Bot games: `game_data/league/ladder/worktree-75d5590-44136fa3` (main 75d5590).

Runs are made from the worktree `wt/ref11` (detached at 75d5590, engine built there) with `--version worktree`:
the docs commit f4bee1e0 on main changed main's head, and `--version worktree` names the version by the head
commit, so from main it now resolves to `worktree-f4bee1e-44136fa3`, which has no ladder games; a version id
given by name is refused (no file under `game_data/league/versions`).

## 1. The verdict at 75d5590 (from `own/r1/fail/<seat>_r1.md`; bot / P)

| seat | bot loadout | P loadout | lives | FW near | W near | W end | bot board at T(3) | P board at T(3) | P income / farm rate |
|---|---|---|---|---|---|---|---|---|---|
| DUAATBU/1 | Farm Glue Heli | Farm Spike Glue | 133 / 130 | 5602 / 8524 | 8262 / 11124 | 23679 / 35816 | Glue00 Heli00 (no farm) | Farm10 | 354 / 180 |
| DUDLYPA/1 | Farm Glue Heli | Dartling Farm Glue | 150 / 130 | 6404 / 9629 | 9404 / 12228 | 24522 / 36812 | Glue22 (no farm) | Farmer Farm10 Dartling | 360 / 180 |
| DUEKUHP/0 | Farm Glue Heli | Farm Glue Dartling | 150 / 130 | 7072 / 9629 | 10072 / 12228 | 27482 / 36803 | Farm00 Heli00 | Farmer Farm10 Dartling | 360 / 180 |
| DUDOVLS/0 | Farm Dart Super | Farm Engineer Spike | 140 / 109 | 7550 / 9302 | 10350 / 11482 | 28146 / 34448 | Farm00 Dart12 | Farmer Farm10 Engineer01 | 338 / 180 |
| DUEKHUC/0 | Farm Glue Heli | Farm Dart Ace | 150 / 147 | 7281 / 7671 | 10281 / 10611 | 27421 / 28625 | Glue00 Farm00 Heli00 | Farmer Farm10 Dart03 | 255 / 180 |
| DUDOBHC/1 | Farm Glue Heli | Apprentice Farm Chipper | 150 / 150 | 5585 / 6277 | 8585 / 9277 | 24069 / 26677 | Heli00 (no farm) | Apprentice00 Farm00 | 250 / 120 |
| DUDOHXT/0 | Farm Glue Heli | Village Farm Heli | 109 / 130 | 7281 / 7779 | 9461 / 10379 | 26552 / 28463 | Farm00 Glue22 | Farm10 Heli00 | 256 / 180 |
| DUEKWLF/1 | Farm Glue Heli | Dartling Farm Glue | 148 / 150 | 6306 / 7037 | 9266 / 10037 | 24499 / 27153 | Heli00 (no farm) | Farmer Dartling Farm00 | 250 / 120 |
| DUDOPGU/1 | Farm Glue Heli | Farm Ace Buccaneer | 139 / 150 | 5969 / 6479 | 8749 / 9479 | 25106 / 27234 | Heli00 (no farm) | Buccaneer00 Farm00 | 260 / 120 |
| DUEKCRA/1 | Farm Glue Heli | Apprentice Farm Chipper | 139 / 146 | 7514 / 7914 | 10294 / 10834 | 28012 / 28910 | Farm10 Glue20 | Farmer Farm10 Apprentice01 | 256 / 180 |
| DUEKFRG/1 | Farm Glue Heli | Apprentice Farm Chipper | 130 / 141 | 7443 / 7746 | 10043 / 10566 | 27064 / 28341 | Farm00 Glue20 | Farmer Farm10 Apprentice10 | 251 / 180 |

First facts: P holds a Monkey Farmer at T(3) on 7 of the 11 seats (and placed and sold one on DUDOHXT/0); on 5
of the 11 the bot has no farm at T(3); P's farm is 1/0 on 8 seats, the bot's on 1.

## 0. Result: the class of each seat

"Passes" = at T(3) not V1 (W behind at both horizons) and not V2 (behind on lives and on FW at both), against P
at the same tick, life price 20. d = line minus P, W near / W end.

| seat | class | bot (ladder game, W near / end vs P) | best with `own` | best with `pro_p` | what it needs |
|---|---|---|---|---|---|
| DUAATBU/1 | loadout: the power Copy Eco | -2862 / -12137 | none passes; -2021 / -8227 (P's own moves with the bot's powers) | P's line, 0 / 0 | Copy Eco in the bot's powers (the owner: does the account own it); nothing in the core closes 2,000 |
| DUDLYPA/1 | loadout: Copy Eco; rest not shown | -2824 / -12290 | none; -2331 / -8763 | none; the bot with P's powers -985 / -4250 | Copy Eco; P's line cannot be replayed (Dartling) and the search added no line (F size 0): the last 985 is unexplained |
| DUEKUHP/0 | loadout: Copy Eco | -2156 / -9321 | none; -2226 / -8246 | [130, 10004, 34465] clears V1 (-344 / +299); round 3 not held by the continuation | Copy Eco |
| DUDOVLS/0 | decision core (and the bot's game differs run to run) | -1132 / -6302 | 6 of 6 pass; searched +2655 / +9690 at 144 lives; the bot's second game +1151 / +2132 | 10 of 10 | the bot's second game: farm 1/0 at 2168, Dart 0/3, 150 lives; the ladder game: farm 0/0, Dart 1/2, 140. Reproducibility first |
| DUEKHUC/0 | loadout, small: a cheap popper (Dart 0/3) beside farm 1/0 | -330 / -1204 | none; the bot's own items are the closest, -69 / -1278 | 8 of 11 pass, +3 to +168 near | within 70 W near of P with own towers; the far horizon (farm 1/0) needs a defence cheaper than Heli |
| DUDOBHC/1 | decision core | -692 / -2608 | 10 of 10 pass; +414 / +1349 (Salted Wounds 910, farm 1080, farm 1/0 1800) | not obtained (the search hangs with Apprentice + Farm + Chipper) | t2130: the farm is sold for a Heli 449 ticks before the first leak because wait is priced as never defending (issue 136) |
| DUDOHXT/0 | no passing own line; loadout by a small margin (P's powers) | -918 / -1911 | none alive; -240 / -182 (P's items + Heli); bot's rows 122 lives | 2 of 23 pass, -13 / +160 (Heli 1080, farm 2520, Eco Choke, Dual Eco Boost) | the core is 1,170 W near behind the best own line (Glue 2/2 and 109 lives against Heli + farm at 130); the last 240 is P's powers. P's own round-2 defence was the lottery Engineer |
| DUEKWLF/1 | decision core | -771 / -2654 | [120, 7927, 25446] clears V1 (-210 / +719) at 120 lives | the bot with P's powers passes, +425 / +1781 at 149 lives, farm kept | the ladder game ends with Heli 0/0 and no farm (the DUDOBHC shape) |
| DUDOPGU/1 | decision core (and run to run) | -730 / -2128 | the bot's second game passes, +222 / +561 (farm 1/0, Glue, 135 lives) | 4 of 10 pass | the ladder game: Heli 0/0, no farm (the DUDOBHC shape) |
| DUEKCRA/1 | no better line found with own; loadout suspected, not shown | -540 / -898 | none; -543 / -1464 (farm 720, Heli 2160, 148 lives) | not obtained (hang) | the search finds nothing above the bot with own; P's Apprentice + farm 1/0 line could not be searched |
| DUEKFRG/1 | decision core at T(3); round 3 not verified | -523 / -1277 | [130, 9558, 33252] at T(3): +1090 / +7548 (farm 720, Salted Wounds 902, farm 1/0 1440, Glue 0/0 1720, second farm 2880) | not obtained (hang) | the bot buys Glue 2/0 and stays on farm 0/0; the line's round 3 is unjudged (continuation) |

Counts: loadout 4 (three of them Copy Eco), decision core 5, no passing own line 2. No seat needed a move the
bot's options lack (no generator class): every passing own line is farm, farm 1/0, Glue, Heli, Salted Wounds,
eco sends, sales. No seat is explained by a "longer play" of P (`longer` None in every summary). The verdict is
not shown wrong on any seat.

Tool and simulator defects found: the bot's game differs between two runs of one commit; `search2 --loadout
pro_p` hangs before the search on the three Apprentice + Farm + Chipper seats (no output after the fixture line
in 1,200 s, twice); the continuation of round 3; the summary's best; `--version` by id; the weak search (below).

Smoke check (`tools/smoke.py`): passed on `wt/ref11` (75d5590) and on `wt/search-verdict` (7a5f3e68), the game's
digest 5cf091a03053af86 both times (run alone, the smoke game is the same game twice; the ladder game and the
search's bot game, run 3 at a time or with different settings, are not).

Not done: the defence drills (step 6).

## 2. The search through T(3) (`search2 --round 2`, tags `r1w`), `own` and `pro_p`

Command (from the main repo, one run at a time, 3 processes):
`tools/ladder.py search2 --version worktree --round 2 --fids <seats> --loadout own|pro_p --cap-s 720 --procs 3
--tag r1w` on the root `wt/ref11`. Results: `game_data/league/ladder/worktree-75d5590-44136fa3/<loadout>/r2/search2/
<seat>_r2.r1w.json`, logs beside them in `_proc/`.

Timing: one seat (DUDOHXT/0, own) 12.5 min wall (stage r1 148 s, then r2 and the finals); 21 more searches at
3 at a time: about 85-90 min.

What the window means (found on the first seat):
- `--round 2` searches rounds 1 and 2 from the round-1 start and scores every line at Tc = T(3): `v` = [lives,
  FW near, FW end] there. That is the round-1 verdict's moment; P at the same tick is `summary.P_record.
  vector_at_Tc`.
- The file's own `whole` / `beats_P_whole` of a `--round 2` run is the round-2 verdict (through round 3, at T(4)),
  not the round-1 verdict. It is used here only for `bot dead in round k+1`: a line that reaches a high FW at
  T(3) by selling its defence or farm and then dies in round 3 is not counted as passing.
- **Reader defect 1 (search tool):** the summary's "best" is the line with the most lives, then FW near
  (`ladder_summary`, `_best_line`), not the line that is best under the verdict (W = FW + 20 x lives, V1, V2). A
  line that passes the verdict with fewer lives is never reported as best.
- **Reader defect 2:** `search2-show --version worktree` looks in a folder named `worktree` (issue 142).
- Fix of both in progress: Opus agent, worktree `wt/search-verdict`, branch `search-verdict` (a `--verdict` table
  in `search2-show`: every scored line against P at Tc, V1, V2, dead in the next round).

### DUDOHXT/0, own (first run)

P at Tc [130, 8291.29, 25825.77] (W near 10891, end 28426); P record at its own tick [130, 7779.3, 25862.6].
Check M1 (adding defence is never worse): 24 violations of 290, worst 28,000. Forced lines do not beat F.
Bot's rows replayed on the record clock: [122, 7066.85, 21780.14] (the ladder game: 109 lives).

| line (found by) | v at T(3) | W near / end | against P at Tc | round 3 |
|---|---|---|---|---|
| greedy_defence + Glue@108,132 | [150, 7112, 23152] | 10112 / 26152 | behind both: V1 | lives, W behind at T(4) |
| pro_items + Glue@108,132 | [146, 7165, 21993] | 10085 / 24913 | behind both: V1 | W behind at T(4) |
| pro_items + Heli@108,148 | [130, 8052, 25644] | 10652 / 28244 | behind both by 239 / 182: V1 | alive |
| search (3 lines) | [120, 9431, 32103] | 11831 / 34503 | ahead both, lives -10: pass at T(3) | dead in round 3 |
| search (3 lines) | [123, 8834, 29663] | 11294 / 32123 | ahead both: pass at T(3) | dead in round 3 |
| search (3 lines) | [78-80, 9539-9610, 32883-32948] | about 11150 / 34500 | pass at T(3) | dead in round 3 |

Reader fix done: commit 7a5f3e68, branch `search-verdict`, worktree `wt/search-verdict` (not merged; one file,
`tools/ladder_lib/search2.py`: `search2-show --verdict [--life-price X]`, `--version worktree` resolved). The
tables below are printed with it:
`tools/ladder.py search2-show --version worktree-75d5590-44136fa3 --round 2 --fid <seat> --loadout <l> --tag r1w
--verdict` on the root `wt/search-verdict`.

### What `dead_next` means (found while reading the tables)

`bot dead in round k+1` is set by the search's own greedy continuation of round 3, not by the line. On DUEKFRG/1,
DUEKWLF/1 and DUDLYPA/1 the bot's own forced line (149 lives at T(3) on DUEKWLF/1) is also "dead" in round 3: the
continuation buys no defence against round 3's recorded sends (the same family as issue 136). Where the bot's
forced line survives round 3 (DUDOHXT/0, DUDOVLS/0, DUDOBHC/1, DUDOPGU/1, DUEKCRA/1, DUAATBU/1, DUEKHUC/0,
DUEKUHP/0) a `dead_next` line did leave a weaker board than the bot's; on the other three it says nothing.

### The bot's game is not the same game twice (found while reading the tables)

Each search plays the bot's own game again (same commit 75d5590, same seat, `<seat>_r2.r1w_main.jsonl.gz`). Its
position at T(3) differs from the ladder game's on every seat looked at:

| seat | ladder game at T(3) (verdict) | the search's bot game at T(3) |
|---|---|---|
| DUDOVLS/0 | 140 lives, Farm00 Dart12, income 267, farm at (220,132) | 150 lives, Farm10 Dart03, income 355, farm at (220,84): passes P |
| DUDOBHC/1 | 150, Heli00, no farm | 150, Farm00 |
| DUDOPGU/1 | 139, Heli00, no farm | 135, Farm10: passes P |
| DUEKHUC/0 | 150, Glue00 Farm00 Heli00 | 150, Glue00 Farm00, cash 1405 |
| DUEKCRA/1 | 139, Farm10 Glue20 | 131, Farm10 Glue20 |
| DUEKFRG/1 | 130, Farm00 Glue20 | 112, Farm00 Glue00 |
| DUEKWLF/1 | 148, Heli00, no farm | 149, Glue00 Glue12, no farm |

So the bot's decisions depend on something outside the position (wall-clock reading deadlines under load is the
likely cause: the searches ran 3 at a time; not traced). The seat counts of the verdict (76, 77) move with it:
DUDOVLS/0 and DUDOPGU/1 pass in this second game. For the decision-core owner; nothing here fixes it.

### Own loadout, all 11 seats (v = [lives, FW near, FW end] at T(3); d = line minus P at Tc)

| seat | P at Tc | passing lines | best line by the verdict | its d W near / end | note |
|---|---|---|---|---|---|
| DUAATBU/1 | [130, 9232, 33154] | 0 of 22 | search = P's items: SaltedWounds 910, farm 1080, farm 1/0 1800: [130, 7211, 24928] | -2021 / -8227 | P's own moves replayed give 7211, the record 9232 |
| DUDLYPA/1 | [130, 10349, 34175] | 0 of 15 | [126, 8097, 25492] (farm 720, Glue 1120, farm 1/0 1800) | -2331 / -8763 | |
| DUEKUHP/0 | [130, 10349, 34166] | 0 of 8 | [130, 8123, 25921] (farm 720, SaltedWounds 902, farm 1/0 1440, Glue 1716) | -2226 / -8246 | |
| DUDOVLS/0 | [109, 9978, 32231] | 6 of 6 | search [144, 11933, 41221]; the bot's second game [150, 10309, 33543] | +2655 / +9690; +1151 / +2132 | the searched line sells and rebuys the farm twice |
| DUEKHUC/0 | [147, 8181, 25648] | 0 of 6 | the bot's items [150, 8052, 24309] | -69 / -1278 | [124, 8519, 27772] (second farm) clears V1, dead next |
| DUDOBHC/1 | [150, 6777, 23630] | 10 of 10 | search [149, 7211, 24999]: SaltedWounds 910, farm 1080, farm 1/0 1800 | +414 / +1349 | the bot's second game (keeps Farm00) +200 / +200 |
| DUDOHXT/0 | [130, 8291, 25826] | 0 of 14 | alive: [130, 8052, 25644] (P's items + Heli); at T(3) only: [120, 9431, 32103] | -240 / -182; +940 / +6077 dead next | |
| DUEKWLF/1 | [150, 7537, 24127] | 0 of 11 | [120, 7927, 25446] clears V1 (-210 / +719), dead next (uninformative here) | | bot's items [150, 6775, 21508]: -762 / -2620 |
| DUDOPGU/1 | [150, 6999, 24206] | 1 of 6 | the bot's second game [135, 7521, 25067] (Farm 730, Glue 1574, farm 1/0, Glue up) | +222 / +561 | three more clear V1 at 130 lives, dead next |
| DUEKCRA/1 | [146, 8426, 25953] | 0 of 10 | [148, 7843, 24449] (farm 720, Heli 2160) | -543 / -1464 | bot [131, 8176, 25357]: V1, V2 |
| DUEKFRG/1 | [141, 8248, 25484] | 0 of 9 | at T(3) only: [130, 9558, 33252] / [108, 10684, 36047] (second farm at 2880) | +1090 / +7548 dead next (uninformative here) | bot [112, 7932, 24189] |

### DUDOBHC/1: where the ladder game leaves the passing line (scan `--around 2140 --lines`)

t2130 (round 2, 42 ticks before T(3) = 2172), cash 610, board Farm00, no defence, 150 lives. Line table, 47 rows:
`line:wait` -41,311 (dead at 3505: its continuation never buys defence, 150 lives lost in rounds 3-4, first leak
at 2579); chosen `line:react:buy:new:HeliPilot` -20,526 (sell the farm at 2136, Heli at 2142); the rows that save
for the Heli and keep the farm lose 103-112 lives. The passing lines keep the farm through T(3) (first leak 449
ticks later). The table holds no row "the same Heli, bought when it is needed": wait is priced as never
defending (issue 136), so buying now beats it by 20,785. The bot's loadout has no popper below the Heli's 1,200
(Glue does not pop); P's Apprentice lets him keep the farm. The same shape (farm sold for a Heli before T(3)) is
the bot's board on DUAATBU/1, DUEKWLF/1, DUDOPGU/1 and, with a Glue, DUDLYPA/1.

Note for readers: `scan --around --lines` prints the full rows of wait and the chosen line (about 700 lines for
one decision); `--top` does not shorten them.

### The pro's loadout (`pro_p`: P's three towers without his lottery tower, and P's powers)

A seat whose pro holds a Dartling (DUDLYPA/1, DUEKUHP/0, DUEKWLF/1) falls back to the bot's towers with P's
powers. `forced:bot` in these files is a bot game played with that loadout. First run at cap 720: DUDOBHC/1,
DUEKCRA/1, DUEKFRG/1 (all Apprentice + Farm + Chipper) timed out in the finals; re-run at cap 1200.

| seat | passing | best by the verdict | d W near / end | what it shows |
|---|---|---|---|---|
| DUAATBU/1 | 1 of 2 | P's own line: farm 1248, farm 1/0 1830, **Copy Eco** 1924 = [130, 9232, 33154] | 0 / 0 | P's line reproduces the record exactly with his powers and without the Farmer; with the bot's powers the same moves give 7211. The 2,021 FW near (8,227 end) is Copy Eco. F holds nothing but the forced lines |
| DUDLYPA/1 | 0 of 1 | the bot with P's powers [140, 9163, 29725] (Copy Eco 1685, Lightning) | -985 / -4250 | +1,066 FW near over the best own line from the powers alone; the search added no line (F size 0) |
| DUEKUHP/0 | 0 of 4 (1 clears V1, dead next) | search [130, 10004, 34465]: farm 720, Copy Eco 902 and 2704, farm 1/0 1440, Glue 1/1, farm 1/1 | -344 / +299 | own towers reach P's level with Copy Eco (own best 8123) |
| DUDOVLS/0 | 10 of 10 | search [83, 12959, 43801]; bot [150, 10381, 33615] | | passes with either loadout |
| DUEKHUC/0 | 8 of 11 | P's items moved by 120 ticks [150, 8289, 25467]; P's line itself = P + 1 | +168 / -121 | P's Dart 0/3 + farm 1/0 line; margins of 100-500 |
| DUDOHXT/0 | 2 of 23 | search [138, 8119, 25826]: Eco Choke 610 and 1820, Dual Eco Boost 910 and 2882, Heli 1080, farm 2520, farm 1/0 2880 | -13 / +160 | Heli and farm are in the bot's loadout too; the margin comes from 8 lives and P's powers. P's own line replayed gives 52 lives (the record 130): his round-2 defence was the lottery Engineer, dropped here |
| DUEKWLF/1 | 2 of 2 | the bot with P's powers [149, 7982, 25928] (farm 730, Glue 1342, Lightning x3, Super Eco Boost 1674, Red eco) | +425 / +1781 | own towers pass with P's powers; that game keeps its farm |
| DUDOPGU/1 | 4 of 10 | greedy defence [150, 7017, 24539]; P's line = P | +18 / +333 | Buccaneer (a cheap popper) keeps the farm |

**The Monkey Farmer gives P nothing the measure sees by T(3).** It is a free lobby inventory tower (not a
loadout slot, `match.py` INVENTORY_TOWERS, price 0) that collects bananas. P's line replayed without it, with
recorded collections, equals the record on DUAATBU/1 (0 / 0) and DUEKHUC/0 (+1 / +1). What makes the three
"loadout" seats is the power **Copy Eco** (P's income 250 -> 354-360 by T(3)), not the Farmer and not a tower.

### The search's weakness on these seats

- F size 0 on DUAATBU/1 and DUDLYPA/1 (`pro_p`): nothing the DFS found survives beside the forced lines; every
  pass of every stage is `capped: true, ended: false`; the root bound is 16,000-18,500 FW near against a best of
  9,200-10,000 (gap 17,000-18,500), so the bound cuts nothing and the capped depth-first pass stays near one
  path. The lines that pass come from the neighbourhoods of the seeds (P's items, the bot's items, greedy), not
  from the search proper, on 7 of the 9 seats with a passing or closest line.
- Check M1 (more defence is never worse) violated 24 of 290 on DUDOHXT/0 own (worst 28,000), 9 of 473 on
  DUAATBU/1 `pro_p`.
- The searched lines that lead at T(3) do it by selling the farm before a rush and rebuying it (twice in a
  window), and by buying a farm in the last ticks of the window: FW counts the farm from the purchase.
- The whole verdict of every line rests on a greedy continuation that does not defend round 3 (above).
- The summary's best line is chosen by lives first (reader fixed, 7a5f3e68).
Cause of the first: the bound's economy-power maxima (Copy Eco, Rubber to Gold, the multipliers) and the two
farm terms make the root bound about twice any reachable value, and the passes are time-capped depth-first. A
fix is a design change in the search (order by the bound's slack or iterate the neighbourhoods instead of the
DFS); not started, listed.

The searched lines that are ahead at T(3) sell the farm before the round-2 rush, rebuy it, sell again and rebuy at
the window's end (`sell:BananaFarm@116,20` at 1721 and 2652, `place:BananaFarm` at 2160 and 2880, two Glues): they
hold round 2 at 120-123 lives with FW +540 to +1140 over P and die in round 3 under the greedy continuation.
