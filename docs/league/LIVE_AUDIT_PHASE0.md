# Live audit, Phase 0 (Task 0.1 of `docs/goldenPlan.md`), 2026-11-27

Read: `docs/RESULTS.md`, `docs/league/NET_BOT_2026-11-27.md`, the `reading.md`, `act.jsonl`, `summary.json` and
`nav/nav.jsonl` of the five sessions, and the code named below. Nothing was run. `dec.jsonl.gz` was not read (no
allowed command opens it), so every statement about what a decision row held is marked unverified.

Sessions: glacier r7 `arena_20261126a`, park r10 `arena_20261124_plan`, swan_lake r35 `arena_20261126d`,
mine r26 `arena_20261126e`, N2 / N10 `arena_20261127_net8`.

## 0. The four loss labels are the reader's, not the matches'

All five readings say "0 of 0 decision rows differ from the trace" and "Rush events the bot opened: 0": the reader
checked no decision row in any of them. "perception" (glacier, park) comes only from `tools/match_reading.py:802-806`;
"actuation" (swan_lake, mine) only from `:815-825` and `:843-847`. What each trace shows is in sections 1 and 2.

## 1. glacier r7 and park r10 (labelled perception)

**glacier r7: the lobby loadout pick failed; the match was played without Farm and Chipper.**
- Evidence: `nav/nav.jsonl:149` (`pick_loadout` detail): BananaFarm and Bloonchipper picked and read back, then the
  slots read `[MonkeyApprentice, null, null]`, `not_found BananaFarm / Bloonchipper: no chevrons`,
  `forced: no picker after 25 s`, `readied: false`. `nav.jsonl:155` `loadout_check`: wanted Farm, Chipper, Apprentice,
  got Apprentice, Mortar, Village, Ace, `ok: false`. `act.jsonl`: 6 Apprentice placements and 9 upgrades, nothing
  else; income 250 all match.
- Code: `bloonsim/live/navigator2.py`, the pick step (`:1380-1447`) and `_page` (`:1480-1509`). The lobby left the
  tower select after the picker had shown (slots cleared), and `_page` gave a tower up for good when the picker had no
  chevrons yet (`:1504-1506`).
- State of the fix: already in the code, tagged `[arena_20261126a]`: the restart at `navigator2.py:1381-1388` and the
  settle wait at `:1500-1503`. net8 (2026-11-27) was played with Farm, Chipper, Apprentice (its reading, line 6).
  Whether the restart branch itself has run live: unverified.
- Still open: `bloonsim/live/run.py:497` drops the result of `check_loadout` (`bloonsim/live/practice.py:1648-1662`,
  which only logs `ok: false`). Minimal fix: none needed for the pick. If the coordinator wants the fault visible,
  `run.py:497` writes the `ok: false` result into the session summary block (one line); the match is still played
  (the bot never leaves a match).

**park r10: not a perception fault in the trace; a send paid by sold defence that did not kill.**
- Evidence (`reading.md` section 2, `act.jsonl` rows 11-49): no farm in 10 rounds; round 8: `SellTower` x2, then 33
  `YellowGroup1` regrow sends ($2,475) over rounds 8-9; his lives 150 to 122; our board $850 against his $9,250 at
  round 9; we lost 116 lives to 10 regrow Whites and a Lead in rounds 9-10.
- Code: that session ran the player of 2026-11-24, since rewritten; its location is unverified. The same mechanism
  exists today: `bloonsim/decision_core/react.py:846-858` `funds` (level 3: every tower sold) used by `kill`
  (`:1049`, `:1116`). That park's sends were a `kill` order: unverified.
- Fix: item 3 (the kill's forecast of his answer). No perception change.

## 2. swan_lake r35, mine r26, N10 (labelled actuation)

**swan_lake r35: no failed action caused the loss.**
- Evidence: the label's three lines are a `CollectAt` skip ("no own pickup ... (collected since)"), an
  `UpgradeTower` "disarmed: match ended" issued after the game was over, and one upgrade verified 2.7 s late. 77 of
  77 upgrades and 19 of 19 placements before the end are ok. Income 401.8 from round 15 to 35 (his 250 to 3,010);
  cash $10,917 to $29,707 unspent in rounds 20-30; first life lost in round 32.
- Root: economy and idle cash (Phase 2's subject), plus the reader's rule (item 4). No actuation fix.

**mine r26: 371 refused farm placements, then a failed 2-BFB send.**
- Evidence: `PlaceTower(BananaFarm, 220, 20)` refused 371 times from tick 1446 to 30333 ("lies under the HUD
  widget"); no farm all match, income 250. Round 23: `BFBGroup1` x2 ($5,000), his lives stay 150, our income 250 to
  0 from round 24; all 147 lives lost in round 26.
- Code: the refusal is `bloonsim/live/enact_ui.py:2178-2181` (`_plan_PlaceTower`, `_hud_cover` at `:1189`). The
  player of that day issued the same step again every think.
- State of the fix: already in the code. `bloonsim/maps_ai/placement.py:580-590` (`under_hud` inside `legal`),
  `bloonsim/decision_core/player.py:56` and `:466-534` (a refused spot is avoided, the step dropped after
  `PLACE_TRIES`), and `plans/mine.json` now holds the farm at 220,56 / 56,20. None of these has run live on mine:
  unverified.
- For Task 0.2: `map_spots.py` must take every spot through `placement.legal` (it carries `under_hud`), not the
  mask alone.
- The BFB send is item 3.

**N10 (net8 t39561): one click on a tower, no panel in 0.5 s, the upgrade dropped with no second click.**
- Evidence: `act.jsonl:378`: `UpgradeTower(54208, path=1)`, `attempts: 1`, `frame_to_input_ms: 1487.86`, abort
  "no tower panel within 0.5 s after clicking tower 54208 (MonkeyApprentice) at game 373.7,214.0".
- Code: `bloonsim/live/enact_ui.py:1764-1792` `_run_select`: one `io.click` (`:1776`), one wait of `select_wait_s`
  (`:1780`, 0.5 s at `:924`), then `UIAbort` (`:1782`). The abort is caught at `:848-852` and the ticket is finished
  as failed. No retry exists in `enact_ui.py`, `enact.py` or `transaction.py`.
- Already there: the open panel's identity is checked against the tower (`:1784-1791`) and the panel is re-read
  before the upgrade click (`_panel_now`, `:1794-1799`). Only the second click is missing.
- Why that click opened no panel (a widget over the point, the click arriving 1.5 s after the frame): unverified.
- Minimal fix, in `_run_select` only: wrap `:1772-1780` in a loop of at most 3 tries (the first click and 2
  retries); each try takes a new snapshot through `_clear`, clicks, waits `select_wait_s`; the `UIAbort` at `:1782`
  is raised after the third. The identity check stays as it is. Nothing changes in `enact.py` or `transaction.py`.
- The lost upgrade came 429 ticks after the fatal leak began (t39132): it did not decide net8.

## 3. N2: the kill called guaranteed that took no life (net8 round 23, 3 BFBs, $7,500)

- The kill does model his answer: `react.py:1085-1086` forks the send again with `_answer` (`:1182-1246`), his
  powers are used in every `foe` fork (`run`, `:310-314`), and `_race` (`:920-941`) forks his counter-rush. The
  claim "no model of his reaction" is wrong; the model is weaker than what he did.
- What he did (net8 `reading.md` rows 22-24): between rounds 22 and 23 a BananaFarm 2-4 and a 3-0 are gone and his
  SuperMonkey goes 1-1 to 2-3; he holds `TowerPower_IntenseBoost`; his lives stay 89.
- Where `_answer` falls short of that, from the code:
  1. `:1199` and `:1221`: he spends only `human.spend_draw(0.5)`, the median recorded share of the cash he has
     had, never all of it. Sale cash is cut by the same share.
  2. `:1230`: he takes the first affordable entry of `answers`, which is sorted cheapest first (`:500`): one
     next tier at a time (`:463-471`), never the costly tiers he really bought.
  3. `:1237-1239`: a farm is sold only when nothing is affordable, one farm per order (51 ticks,
     `plan.py:101`).
  4. His cash in `state` is a network copy that lags (the reading's note under its round table; $404 at round 23's
     start, $11,030 at round 24's). What the live state held at t29124: unverified.
  5. Tower Boost is used only if `state.players[him].powers` lists it (`powers`, `:503-524`). Whether the live
     state fills his powers: unverified.
- Which of these made the forecast wrong in net8, and whether his towers' damage to BFBs in the simulator is right
  (`OPEN_ISSUES` 179): unverified (the decision log was not read).
- The same call sold our income: `kill` has no term for the income a MOAB-class send takes (net8 399 to 134, mine
  250 to 0). A kill that kills needs none; listed because every failed one costs it.
- Minimal fix, `react.py` only:
  1. `_answer` gets `all_in: bool = False`. With it: `frac = 1.0` (`:1199`); at his first order every farm of his
     is sold at once (in place of the one-per-order fallback, `:1237-1239`); among the affordable entries the
     costliest is taken (`max` by `cost` in place of `next`, `:1230`). The pace of one order per
     `ANSWER_PACE_TICKS` stays: it is the buy-speed cap.
  2. `all_in=True` at the kill's three calls: `:1085`, `:1126`, `:1173` (`kill_holds`). `:1054` (his board without
     our sends) stays.
  3. Check that the live state lists his powers; if it does not, the fork assumes a Tower Boost for him.
- A decision for the coordinator before the build: `goldenPlan` Task 0.3 names "70 % of sellable farm value".
  `_farm_sales` already returns the game's sale value, so the text above adds no 70 % constant.

## 4. N6: `tools/match_reading.py` labels

- Perception: `:802-806` makes every rush in the fatal window that has no rush event in the log perception
  evidence. `rush_events_seen` (`:579-584`) reads `summary.rush_events` or the decision rows' `events`; the current
  player's summary row is `{"type": "summary", "decisions": n}` (`bloonsim/decision_core/player.py:132`) and no
  session read here has one rush event, so every rush is "missed" (`:1157-1160`). The real check
  (`perception_check`, `:587-620`) matched 0 rows in all five sessions; why no row matches (the row type or its
  `ids.tick`): unverified.
- Actuation: `:819-820` counts every not-ok row in the fatal window, including `CollectAt` "skipped: ... (collected
  since)" and "disarmed: match ended" rows issued after the game was over; `:821-825` adds any verify later than
  `LATE_VERIFY_S`. swan_lake's label is only these.
- `pick` (`:942`) takes the first class with any evidence, so either rule above hides a strategy loss.
- Minimal fix:
  1. Delete `:802-806` (the count stays in the `checked` line, `:807-808`).
  2. When `pc["rows"] == 0` the `checked` line says "not checked: no decision row matched the trace".
  3. At `:819`: skip a row whose kind is `CollectAt` or whose reason starts with "disarmed: match ended".
  4. `:821-825`: a late verify is appended only when the window has a not-ok row (it is no evidence alone).
- With these four, from the readings: glacier stays actuation (its one failed placement), park and swan_lake become
  strategy, mine stays actuation (371 refusals). glacier's real cause (the lobby) is outside what the reader sees.
- The second half of N6 (no `reading.md` for some sessions) was not examined: unverified.

## Unverified, in one list

- Every decision-log fact (`dec.jsonl.gz` unread): what the kill rows at net8 t29124 held, whether park's sends
  were a `kill` order, why the reader matches 0 decision rows.
- Why the N10 click opened no panel.
- Whether the live state carries the opponent's powers and how stale his cash is.
- The live run of three fixes already in the code: the lobby restart (`navigator2.py:1381-1388`), the HUD rule in
  `placement.legal`, the refused-spot drop in `player.py`.
- The simulator's damage of his towers against BFBs (`OPEN_ISSUES` 179).
