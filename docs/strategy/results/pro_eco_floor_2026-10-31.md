### Pro eco floor and non-urgent pro line steps (branch `dec-eco-floor`, 2026-10-31 / 11-01)

Why: `search:default,behaviour=pro,loadout=map` loses 0-0-40 to the br rusher under Arena rules while champion 0 wins
22 of the same draws; its income never grows (coordinator's diagnostic: $250 r1, $261 r9, $264 r19, rusher $606).

## 1. Why `eco.above_fix_hold` / `eco.in_danger` did not help (one diagnostic game, park, Arena/FreePowerups_BoostsOnly)

`tools/evaluate.py --max-games 1` plays a full block (1 map x 2 sides), so the "before" run is two games (`23bffb5`,
seed 1): g0 (left) died r21, g1 (right) died r10. g0's `spend_stats`: `eco_above_danger` 741, `eco_above_fix` 112,
`eco_held_fix` 826, `eco_held_response` 313; **11 eco sends in the whole game** (r2: 4, r8: 3, r18-19: 4).

* **"eco held: X" in the analysis table is not "eco was blocked".** `Arbitration.eco_held` keeps the reason that
  *would* have held eco even when a key let eco run (`PriorityArbiter._margin` docstring). In 741 "danger" decisions
  eco did run (`eco_above_danger`) and still sent nothing.
* **What actually ate the cash**, per hold (g0, rounds 8-17, the line's eco windows on): in every "danger" decision
  and in the no-hold decisions the **urgent line step's reserve** (`hold step line:7:place:BananaFarm $1100`,
  `line:6:upgrade:t2 $1500`). A pro line step had `by_round` = p75 of the members' rounds (= `min_round` for a
  one-member cluster), so from its round on it was urgent (`LineStep.deadline()`), reserved its price, and rung 6 got
  no free cash. The keys only unblock eco, which then spends the cash *above* every hold: zero.
* **Fix being bought** (`eco_held_fix` 826, mostly the `need` hold: an unaffordable fix reserving its cost): blocked
  by design, no key covers it. **Response** (`_responding`: the reaction policy triggered within `react.window_s` =
  8 s, or still has actions queued): no key covers it (313 decisions).
* **Danger**: `_danger_until` is set by an unsafe threat report without a fix. The pause carries no field flag before
  this branch; its source is either the periodic threat think (the opponent *could* afford a break) or a rush
  event's re-check (sends on our field). Fix needs: 39 `threat`, 2 `event` (g1: 19 / 7).

## 2. The floor rule (behaviour key `eco.floor`; True in `pro.json` and `pro_book.json`, absent from `default.json`)

`PriorityArbiter._eco_floor`, right after the reaction actions (rung 1) and before every hold: the eco window's sends
up to its quota (`EcoPolicy.sends_per_round`, `ScriptedPlayer._eco_quota_left`), from the cash the reactions leave,
above the window's `eco_reserve` (choice gate `eco/floor/quota`). It runs above the fix in its hold and buy states,
the rush response, save-for-kill, the cash-only danger pause and an urgent line step. It stands down while **sends are
on our field** (`SearchPlayer._field_danger`: the danger pause set by a rush event's re-check, tracked in
`_danger_field_until`, or a fix need of source `event`) and while **a kill order is out** (our own rush: the floor
would spend the order's cash; not asked for, my call). A window without a quota (eco off) has no floor. Above the
quota the rungs are unchanged (rung 6 takes what the quota leaves: nothing). Counters (created on first use, so
champion 0's `spend_stats` keep their keys): `eco_floor_<why>` (the hold it went above, `none`), `eco_floor_off_field`,
`eco_floor_off_order`.

## 3. Pro opening lines: never urgent

`prolines.build_steps`: `by_round` = `NEVER_ROUND` (999) and `min_cash` = the medoid step's recorded `cash_before`
capped at 1.5 x the step's price (`_capped`, the full builder's rule; 0 for sells / targets / no price), `min_round`
unchanged. Rebuilt all 339 lines (`prolines build --k 6 --k0 3 --max-edit 2`; meta params now also record
`never_round` / `min_cash_cap`). Against the old files only `by_round` / `min_cash` / meta changed: eco windows,
members, medoids and every other step field identical (1105 -> 31299 steps with a `min_cash`). The dataset manifest
sha in `meta.pro.dataset` changed (`3202677...` -> `8ce6aad...`: the dataset was rebuilt since; same rows' lines).
**`meta.eval` is gone**: `test_stored_lines_record_the_default_budget[plans/pro]` fails until `prolines evaluate`.

## 4. One game before / after (park, left side, game 0 of seed 1: the same draw)

| | income r5 | r10 | r15 | r17 | eco sends | end |
|---|---|---|---|---|---|---|
| coordinator's diagnostic (before) | - | $261 (r9) | - | - | - | $264 at r19 |
| before (`23bffb5`, g0) | $254 | $261 | $261 | $261 | 11 | died r21 (rusher income $578 r15, $614 r20) |
| after (this branch) | $254 | $290 | $339 | $381 | 48 (all floor) | died r17 (rusher $609 r15, $634 r17) |

After: `eco_floor_none` 31, `eco_floor_fix` 17, no `off_field`; the floor sends at the first decisions of each round
until the quota is spent, so it never had to go above the danger pause or the response. Income grows from r9 but
stays far under the rusher's, and the bot died 4 rounds earlier on this draw (killed by `LeadSpaced+c+r +boost` at
r15-17). One game says nothing about win rate. Two limits are visible: **the quota is the pro line's own windows**
(this line: eco off r3-7, 0.67 sends / round r10-12), so r3-7 has no floor at all; and the cheap eco sends of the
quota (Yellow / Pink groups, ~$75-90) add ~$3-4 income each.

## 5. Open risks (the paired run decides)

* A fix the finder wanted may be unaffordable when the real rush comes: the floor spends the cash the fix hold kept
  (the after-game's death came 4 rounds earlier than the before-game's on the same draw).
* The quota follows the one-member windows of most lines; a sparse window gives little floor. A per-map minimum rate,
  or the meta line's eco policy under the pro build order, would be the next lever.
* The field-danger exemption includes event-sourced fix needs (6 of 37 in the after game), a judgement call.
