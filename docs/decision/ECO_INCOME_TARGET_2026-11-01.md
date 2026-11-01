# Eco income target: the pro income curve as the eco floor's licence (design, 2026-11-01)

Status: designed, implemented (last line of this paragraph). Decided by the coordinator (Fable) while the Arena paired run of the floor build
(`docs/strategy/results/pro_paired_2026-11-01.md`) was running; it is the next lever if that run still loses to
champion 0. Implementation goes to an Opus branch `dec-eco-target` after the run (rules: `docs/AGENT_RULES.md`).
Implemented 2026-11-01 on `dec-eco-target` (`decision/income_curve.py` + `.json`, `PriorityArbiter._eco_target_floor`,
`tests/decision/test_eco_target.py`); the n >= 200 rule gives `flat_from_round` 22, not 23 (round 22 has n = 198 in the
table above), so the plateau is round 21's value (p50 918, not 1093); `--min-slots 198` rebuilds the 23 cut-off.

## 1. Why

The pro arm of every Arena paired run so far has lost on income, not on defence or on the build order
(`pro_paired_2026-10-31.md` "Why": income $250 -> $299 by round 9 and still $299 at round 20 while the rusher
reaches $650; `pro_eco_floor_2026-10-31.md` §4: with the eco floor $290 at r10, $381 at r17, rusher $634). The eco
floor (`eco.floor`, `actions.PriorityArbiter._eco_floor`) made the pro line's **own** eco windows binding, but those
windows are the smoothed send rate of a few members (most lines: one), so a line whose medoid did not eco in rounds
3-7 has no floor there at all, and a quota of 0.67 cheap sends per round adds $3-4 income a round. The pro who
played that line still had a growing income: the dataset's income curve says what a pro has at every round, whatever
the line. That curve, not the line's windows, is the right licence for the floor.

## 2. The pro income curve (dataset of 2026-11-01: 320 matches, 640 slots)

Income at the **start** of round r over the slots still alive then (`series` sample at or before the round's start
tick; `scratchpad income_curve.py`, to be re-done by the builder of §4):

| round | n | p10 | p25 | p50 | p75 | p90 | | round | n | p10 | p25 | p50 | p75 | p90 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 639 | 250 | 250 | 250 | 250 | 250 | | 16 | 402 | 355 | 440 | 574 | 791 | 1121 |
| 2 | 636 | 250 | 250 | 250 | 250 | 250 | | 17 | 386 | 382 | 488 | 641 | 844 | 1198 |
| 3 | 636 | 250 | 250 | 257 | 266 | 277 | | 18 | 354 | 394 | 534 | 689 | 917 | 1314 |
| 4 | 636 | 250 | 251 | 262 | 284 | 312 | | 19 | 340 | 429 | 567 | 747 | 1009 | 1435 |
| 5 | 628 | 251 | 260 | 276 | 316 | 370 | | 20 | 290 | 467 | 624 | 824 | 1153 | 1783 |
| 6 | 624 | 255 | 265 | 288 | 347 | 418 | | 21 | 244 | 433 | 650 | 918 | 1367 | 2296 |
| 7 | 624 | 260 | 274 | 310 | 379 | 483 | | 22 | 198 | 446 | 694 | 1093 | 1734 | 2700 |
| 8 | 614 | 264 | 283 | 335 | 422 | 544 | | 23 | 190 | 368 | 729 | 1164 | 1938 | 2921 |
| 9 | 590 | 273 | 310 | 375 | 497 | 610 | | 24 | 166 | 282 | 726 | 1473 | 2418 | 3972 |
| 10 | 578 | 278 | 316 | 394 | 511 | 648 | | 25 | 154 | 275 | 833 | 1759 | 2891 | 4600 |
| 11 | 564 | 287 | 329 | 413 | 550 | 695 | | 26 | 124 | 269 | 1001 | 2307 | 3645 | 7521 |
| 12 | 548 | 301 | 353 | 436 | 571 | 754 | | 27 | 116 | 317 | 1200 | 2862 | 4324 | 8392 |
| 13 | 534 | 310 | 367 | 455 | 591 | 788 | | 28 | 110 | 246 | 1255 | 3274 | 5083 | 9510 |
| 14 | 482 | 328 | 386 | 488 | 628 | 862 | | 29 | 108 | 200 | 1300 | 3689 | 5504 | 10122 |
| 15 | 421 | 332 | 410 | 531 | 716 | 1001 | | 30 | 100 | 246 | 1368 | 4088 | 6339 | 11000 |

The pros' **eco send by round** (the most frequent bloonset of all sends in the round, same dataset; the share is
of all sends that round, rushes included): r0-3 `RedGroup1` (94 / 92 / 73 / 79 %), r4-5 `BlueGroup1` (54 / 72 %,
`PinkSpaced1` second at 40 / 23 %), r6-7 `GreenGroup1` (61 / 63 %, `BlackSpaced1` second at 29 / 27 %), r8-9
`YellowGroup1` (88 / 89 %), r10 `PinkGroup1` (60 %, `YellowGroup1` 21 %), r11 `WhiteGroup1` (41 %, `PinkGroup1`
35 %), r12-14 `PinkGroup1` (36-42 %, `WhiteGroup1` / `ZebraGroup1` / `RainbowGroup1` 15-18 % each), r15-30
`PinkGroup1` (50-98 %, `WhiteGroup1` / `LeadGroup1` / `BlackGroup1` the rest). So pros climb to the newest cheap
group send as it unlocks and settle on Pink groups from round 10 (Pink groups stay the eco send to round 30).

Reading: the median pro ecos slowly to round 8 (+$85 over 7 rounds), then about +$20-30 a round to round 15 and
+$50-90 a round to round 22; the best-response rusher's $650 at round 20 sits between the pro p25 and p50. Past
round 22 fewer than 200 slots are alive, the interquartile range is wider than the median and the growth comes from
the players who are already winning (and from farms, which the `income` field does not count but which fund the big
sends), so the median stops being a norm there.

## 3. The mechanism

A new plain behaviour key, read where the eco floor is:

| key | read by | default |
|---|---|---|
| `eco.target` | `actions.PriorityArbiter._eco_floor`: the floor's licence is the larger of the window's quota and the **income deficit** against the pro curve's quantile (`"p25"`, `"p50"`, `"p75"`) at the start of the next round | `""` (off: the quota alone, today's floor) |

Definitions, in `SearchPlayer` (next to `_eco_quota_left`):

* `target_income(r)` = the curve's value at the start of round `r` for the key's quantile, **flat from round 23 on**
  (the §2 rule: the last round with n >= 200 is 22, so `target_income(r) = curve(22)` for `r >= 23`; the builder
  stores the cut-off round in the file, the player does not hard-code it).
* `_eco_target_deficit(obs)` = the number of eco sends needed to bring `obs.me.income` up to
  `target_income(obs.round + 1)`: `ceil((target - income) / gain)` with `gain` = the `income_change` of the send the
  floor would make (the eco candidate's bloonset, or §3.2's choice), 0 when `income >= target`, None when the key is
  off or `income` is unknown.
* The floor's licence `left = max(quota_left or 0, deficit)`; everything else in `_eco_floor` is unchanged: right
  after the reactions, before every hold, from the cash the reactions leave and above `eco_reserve`, standing down
  while sends are on our field or a kill order is out, per-decision cap `eco_sends_limit`. The deficit is a licence,
  not an order: when the cash is not there the floor sends what it can and the deficit stays for the next decision.

### 3.1 Why the next round's value, and why no interpolation

Reaching the start-of-round value of round r+1 by the end of round r is what "being at the pro median" means; the
sends happen at the first decisions of the round (as the quota floor does today, `pro_eco_floor_2026-10-31.md` §4),
so a round's deficit is spent early in the round and the income gain is in hand for the whole round. Interpolating
inside the round would spread the same spend over the round for no gain and one more mechanism.

### 3.2 When the line's eco window is off

Today `_eco_floor` returns 0 when `c.eco is None or not c.eco.open` (the window is off or has no candidate). The
target applies regardless of the window: a line whose members did not eco in rounds 3-7 still owes the curve. When
the window is off and the deficit is positive, the floor builds its own candidate: `EcoOneAction` on the unlocked
`send_menu` option with the highest `income_change / cost` that passes the policy's `min_eco_per_dollar`, with the
window's `reserve` / `max_sends` and gate `GATE_TARGET = GateRef("eco", "floor", "target")` (a second gate so the
decision log tells the two licences apart; the quota's sends keep `GATE_FLOOR`). `_eco_quota_sent` counts these
sends too (the quota, when there is one, is consumed first).

**Which send.** The pros' modal eco send of the round (§2's ladder, stored per round in the curve file as
`eco_send`) when it is unlocked and passes `min_eco_per_dollar`; otherwise the unlocked option with the highest
`income_change / cost` that passes it. The deficit's `gain` is that send's `income_change`. (When the window is on,
the window's own candidate is the send, as today: the line's members chose it.)

### 3.3 What does not change

The rungs, the quota, `eco.above_fix_hold` / `eco.in_danger`, champion 0 (`default.json` never has the key, so the
digest pins hold: this must be shown by `test_actions`' non-slow digest check in the branch's tests), the pro lines
(no rebuild, no re-evaluation: the target lives in the behaviour, not in the lines).

## 4. The curve as a checked-in file

`bloonsim/decision/income_curve.json` (next to `bounds.json` / `loadouts.json`), built by a new sub-command
`python -m bloonsim.decision.prolines income_curve [--dataset DIR] [--out PATH] [--min-slots 200]`, from the match
records' `rounds` (start tick) and `series` (tick, cash, income, lives): one row per round 1..30 with `n` and the
quantiles p10/p25/p50/p75/p90 (nearest-rank with linear interpolation, as `scratchpad income_curve.py`) and
`eco_send` = the round's most frequent sent bloonset over the `sends` rows with `r` = that round (§2's ladder), plus
`meta` = dataset manifest sha (as `meta.pro.dataset` of the lines), the slot and match counts, `min_slots` and the
resulting `flat_from_round` (23 today). Loaded once per process (cached, hashed into the behaviour hash through the
key's value only: the file is data of record, like `bounds.json`). A test asserts the checked-in file matches the §2
table at the rows named below.

## 5. Tests (unit only; the implementer runs no evaluation)

* `tests/decision/test_actions.py` (or a new `test_eco_target.py`): with `eco.target = "p50"` and a stub observation
  (income 299 at round 9 -> deficit `ceil((394 - 299) / gain)`), the floor's licence is the deficit when the quota is
  smaller / None; `income >= target` -> deficit 0 and the quota alone; round 23 and 30 -> the round-22 value; the
  window-off case emits `EcoOneAction` with `GATE_TARGET` and the best eco-per-dollar unlocked send; stands down on
  field danger / a kill order exactly as the quota floor.
* `test_behaviour.py`: the key is documented in the plain-key table and absent from `default.json`.
* The checked-in `income_curve.json`: p50 at rounds 5, 10, 15, 20 = 276, 394, 531, 824; `flat_from_round` 23; n at
  round 1 = 639 (re-derive if the dataset changes, then update this doc).
* The fast digest check of `test_actions.py` (search:default vs meta pin) is unchanged, which shows champion 0 is.

## 6. The run that decides (coordinator, after the branch merges)

The same paired Arena run as `pro_paired_2026-11-01.md` with `behaviour=pro` carrying `eco.target = "p50"` in
`pro.json` (both arms on the same draws, ablation champion 0), 40 games x 2, `--score-round 14`; md
`docs/strategy/results/pro_eco_target_2026-11-0x.md`. Read: pro-arm income at rounds 10 / 15 / 20 against the §2
p50 (the floor should put it within a send or two of the target whenever the bot is alive and not under rush), and
the pair result against champion 0. If p50 starves the defence (deaths earlier than the floor build's on the same
draws) the fallback is `"p25"`, one key change, no code.

## 7. Decisions taken here (revisit after the first run)

* p50, not a per-map minimum rate (the other option named in `pro_eco_floor_2026-10-31.md` §5): the curve is one
  table, map-independent, and self-correcting (ahead of it the floor is silent), where a rate keeps sending.
* Flat past round 22 (n < 200 rule), so the floor never chases the late, farm-funded medians before every hold.
* The deficit licence counts against the quota's send count; the quota is never the floor's ceiling when the target
  is on (`max`, not `min`).
* The floor still yields to field danger and a kill order; it does **not** yield to the fix hold or the danger pause
  (that is the eco floor's point, `pro_eco_floor_2026-10-31.md` §2). The §5 risk there (a fix unaffordable when the
  rush comes) grows with a larger licence; the decisive run's death rounds measure it.

## 8. Plan change (review 2026-11-01)

`docs/REVIEW_FRESH_2026-11-01.md` §7.5 promotes this design from one eco key to **the profile tracker**: the same per-round table carries income,
tower value, farm count, lives and lives lost, first-rush round and rush rate / size, and the modal eco send
(`docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` §3b); the arbiter tracks the income and tower-value floors, the
finders' tolerance and lattice prior read lives and rush rates. The curve file becomes the profile file (`prolines
income_curve` -> `profile`); its filters follow the 2026-11-01 rules decision (normal-rules games; special-rules matches excluded, to confirm). Judged by the D9
pro-position score and the `proline` scorecard before any paired run (`docs/AGENT_RULES.md` §4). Section 6's run is
the one weekly paired run when it comes, not before the filters are settled.
