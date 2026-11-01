# The reacting pro opponent: a decision player on a full recorded line (design, 2026-10-31)

Status: design, not started. Follows `docs/strategy/results/pro_opponent_2026-10-31.md` ("Losses and early ends")
and the scorecard branch (`eval-pro-r14`, merged). Coordinator (Fable); implementation briefs at the end.

## 1. Why

The recorded-pro opponent (`bloonsim/players/pro.py`, harness spec `pro`) replays one recorded slot's inputs open
loop. The first run showed what that measures: 22 of the bot's 74 wins ended by round 6 with the pro at 0 lives
and hundreds of its inputs unplayed. The recorded pro built eco-first against an opponent who did not rush at
round 3-4; the bot's early rush kills a defence that was never meant to hold it, and the replay cannot answer.
The pro reached round 14 in about 39 of 80 games. So the win rate measures the replay's inability to react, not
the bot. (Measure 1 below, run 2026-11-01 as `docs/strategy/results/pro_scorecard_2026-11-01.md`, corrected the
killer: with the kill finder off the same records die at the same rounds to the bot's eco stream through rounds
2-3, which their openings leaked on purpose because the real opponent did not send. The conclusion is the same.)

Two measures follow from that, in order:

1. **Defence and economy only** (built): the round-14 scorecard (`--score-round 14`) with the bot at `attack=0`
   (preset `defence_only`), so the pro's recorded sends arrive on schedule. It answers "does the bot's build and eco
   hold a real pro's send timing at rounds 13-14", which is where the bot loses to the br rusher and to the pro.
   It cannot say anything about the bot's attack.
2. **A pro who defends** (this design): the same recorded pro, but one that buys defence when the bot's affordable
   rushes threaten it, so the bot's attack is judged against a pro's build and eco rather than against a corpse.

## 2. Candidates

**A. The replay player plus a vulnerability guard.** Keep `ProReplayPlayer` and add a per-round check: run the
vulnerability finder against the bot's affordable plans on the pro's board and buy the fix it names. Rejected: it
re-implements, inside a second player, what `SearchPlayer` already does (the fix need, its hold on eco, the
reaction policy's powers and sells, the cash model), and the two copies would drift.

**B. A decision player on a full recorded line.** The recorded slot becomes a `Line` covering the whole game, and
the existing `SearchPlayer` with `attack=False` plays it: the line is its spend prior (build order, eco rate,
scheduled rushes), the finders add the fixes. Everything is existing machinery: `Planner.line_for` installs the
line, `LineMixin` plays its steps and eco windows, `ScriptConfig.rushes` fires scheduled sends, the finders and
reactions are the bot's own. Chosen.

**C. A cloned pro policy** (behaviour cloning on the 285 matches). Out of scope: no training until the base comes
from pro data, and the question here is a yardstick, not a bot.

## 3. The full recorded line

Built from the dataset's `sequences` row of the slot (`dataset_tables.SEQUENCE_COLUMNS`: `steps`, `eco_sends`,
`sends_by_round`) and its rush events (`dataset_tables.rush_events`), by a new `prolines full` builder. Per field:

| line field | source | note |
|---|---|---|
| `build` (place / upgrade / sell / target) | every step of the slot in recorded order | not the k=6 opening: the whole game |
| step `min_round` | the step's recorded round `r` | eligible from the round the pro bought it |
| step `by_round` | `NEVER_ROUND` = 999 (decided 2026-11-01; None would make the step urgent at once in `LineStep.deadline()`) | never urgent: the pro's purchase is a prior, the finders' fixes are the urgent buys |
| step `min_cash` | the step's recorded `cash_before` | reproduces the pro's saving: a step is bought when the free cash reaches what the pro had when buying it |
| step `position`, `position_side` | the recorded `x`, `y` and side | as the pro-line-spots branch does; `book_slot` fallback |
| step `mode` | recorded targeting mode | |
| `eco` windows | `prolines.eco_windows([slot])` | the one-member rate windows (3-round smoothing, off windows for 3-round gaps) |
| `base.rushes` | one `Rush` per rush event of the slot | `round` = the event's round, `delay_s` = its offset in the round, `sends` = the event's waves (bloonset, camo, regrow, count), `window_s` = the event's span, `min_cash` = 0, `max_wait_s` short (the pro sent when it sent). Decided 2026-11-01: eco-only events are not rushes (`ECO_RUSHES = False`); 1974 of the 3245 own rush events are eco-only, and counting them as rushes would drop a median 47 % of the steps as reactive (10.8 % without them), see `pro_reacting_build_2026-10-31.md` |
| `base.towers` | the slot's loadout | lottery tower dropped as in `pro.py` |

**Reactive steps are dropped.** A recorded placement, upgrade, sell or power use made in answer to the recorded
opponent's rush would double the defence (the finders will buy their own fix against the bot's rushes). The
dataset already labels these: a step inside a rush event's window of the *other* slot (`RUSH_WINDOW_TICKS` after
the rush's last wave) is a reaction sample. Rule: steps whose tick falls in an opponent rush window are left out of
the line, counted in `meta.pro.reactive_steps`. Steps outside those windows are the pro's plan and stay. Power uses
are never line steps (the reaction policy owns powers).

What this loses, by design: the pro's in-round timing beyond `min_cash` (a step fires at the first decision its
cash allows), the pro's reactions (replaced by the bot's), and the pro's sends that were themselves reactions
(counter-rushes inside an opponent rush window: kept, since a scheduled rush that finds no cash simply waits and
expires; revisit if they dominate).

## 4. Plumbing

* **Builder:** `python -m bloonsim.decision.prolines full --match <id> --slot <k> [--out DIR]` writes
  `decision/plans/pro_full/<match>_<slot>.json` (one line per slot, `meta.pro = {match_id, slot, name, rank,
  reactive_steps, rush_events}`), and `full --all` writes every pro slot of the dataset (285 matches, ~570 slots;
  small files). `prolines evaluate` is not run on them: they are opponents, not candidates.
* **Player spec:** `search:defence_only,line=pro_full:<match>/<slot>` — a new player param `line=<path or
  pro_full:ref>` that makes `Planner.line_for` return that stored line (with its rushes: `rushes=True`) instead of
  the map's. `loadout` follows the line's towers.
* **Harness opponent:** `proline[:<match_id>/<slot>][,k=v]`, kind `proline` in `eval/players.py`. It reuses
  `harness.pro_game` for the draw (same seeded candidate per map and side, same side swap, same record stamps
  `pro_match_id` / `pro_slot` / `pro_side`), builds the line if the file is missing, and plays the record's rules
  like `pro`. Both seats are then decision players: budget twice a `pro` game; `--workers 8`, nothing else running.
* **Scorecard:** unchanged; `--score-round 14` works on these games too.

## 5. Validation before it is used as a measure

1. **It survives the early game.** `proline` vs the bot at `attack=0`: the proline seat must reach round 14 in
   >= 90 % of games (the open-loop pro did in ~49 %). If not, the dropped reactive steps or `min_cash` gating starve
   its defence; inspect the first ten early deaths.
2. **It still plays the pro's game.** On the recorded match itself (the yardstick's replay states, `tools/pro_positions.py
   score --follow-loadout` with the proline seat), "same tower" on place decisions should be near 1 outside the
   reactive windows and the spot median near the pro-line-spots figure, since the steps are the pro's own.
3. **It defends.** `proline` vs the bot at full attack: the bot's early-rush kills (end round <= 6) must fall from
   22 / 74 to a handful; a kill that remains is a genuine one (the fix finder found nothing), worth a look.
4. **Pros win games.** Against champion 0 the proline opponent should win a visible share (the open-loop pro won
   2 / 80). The number itself is the first strength figure against pro play; it has no truth value yet, so report
   it as a floor-to-ceiling range: open-loop pro (floor) .. proline (closer).

## 6. Measures the harness reports for a `proline` run

The existing win rate and pairs; the round-14 scorecard (survival, lives / cash / income / tower value differences
over both-alive games, dead-before counts); and the end-round histogram of the bot's wins (the early-rush share).
Report file: `docs/strategy/results/pro_reacting_<date>.md`.

## 7. Cost and order

Builder + player param + harness kind: one Opus implementer, about a day, unit tests only (a two-step hand-made
sequence row -> line; a reactive step dropped; the spec parse; the harness draw). Then one 80-game run at 8
workers (hours; both seats search). Order: after the Arena paired run and the first scorecard run of measure 1, so
the two measures can be read side by side.

## 8. Open

* Reactive-window rule: `RUSH_WINDOW_TICKS` (1800 ticks, 30 s) after the opponent's last rush wave may be too
  long on maps with slow routes (the pro's post-rush farm buys would be dropped). Check the reactive share per
  slot in `meta.pro.reactive_steps`; above ~40 % the window is eating the plan.
* `min_cash` from `cash_before` assumes the sim's economy tracks the record's; the pro-opponent run showed the
  pro's deferrals are few (1730 of 29704 inputs) so the cash paths are close, but a line whose early steps wait on
  `min_cash` while the finders spend the cash on fixes could stall; cap `min_cash` at the step's price x 1.5.
* Two Engineers / sentries, Ace re-path bursts, Knock Out targets: not line steps; the decision player's own
  commands replace them (the Ace stays on its default path: a small coverage loss, see
  `replay_ace_modes_2026-10-31.md`).

## Status 2026-11-01 (first run)

`docs/strategy/results/pro_reacting_2026-11-01.md`: the bot with the kill finder off beat the reacting pro 77-0-3.
The pro-copy's income at round 14 is a median $153 below the recorded pro's own at that tick (median $322 vs $477,
49 games): the one-row eco windows run as a quota the decision player's holds veto, so the record's eco is not
reproduced, and the seat over-builds (tower value $8-10k at round 14) and loses in rounds 19-32. **Open item before
`proline` is part of the champion gate (review 2026-11-01, `AGENT_RULES` §4 (b)):** replay the record's eco sends
as a schedule (the send the pro made, at the pro's tick, cash permitting), never as a quota; keep the reactions
the bot's. Acceptance: pro-copy income at round 14 within one send of the record's on the records that reached
round 14. Also seen: the bot without the pro lines ecos to $508 at round 14 (above the pro median), which confirms
that the stored lines, not the finders, froze the pro arm's income in the paired runs.

## Status 2026-11-01 (eco schedule)

Branch `proline-eco` (the open item above; ROADMAP forward order item 4). What changed:

* **The line.** `prolines.full_line(..., eco_schedule=True)` (the default; the only callers are `prolines full` and
  `resolve_line("pro_full:...")` through `build_full` / `ensure_full`, so no other stored line changes) turns the
  slot's own eco sends (the record's `sends` rows with `p` = slot that `dataset_tables._is_eco_send` calls eco) into
  scheduled sends (`full_eco_schedule`): one `Rush` per run of identical sends (bloonset, camo, regrow) each at most
  one decision period (`think_every_ticks`, 6 ticks) after the previous one in the same round, `count` = the run's
  length. A run is what one decision of ours would send together anyway; nothing is merged across a longer gap, so
  every send keeps the pro's tick. `round` = the recorded round, `delay_s` = the run's first tick less the round's
  start tick in the record's `rounds` (the row's `dt` when the round has no start), `min_cash` 0,
  `max_wait_s` = `ECO_SEND_MAX_WAIT_S` (3 s), `window_s` = the run's span + 3 s: a send the pro could afford and we
  cannot (or with our send queue full) is skipped after 3 s, never queued. The entries sit with the attack rushes
  in one (round, delay) order and are named `pro_eco@<tick>` (`decision.player.LINE_ECO_PREFIX`). The eco windows
  are off (one window from round 0, policy `enabled` False): nothing runs as a quota. The attack rushes
  (`full_rushes`) are unchanged, except that they never carry an eco wave now (the schedule has it; with
  `eco_rushes=True` an eco-only cluster still opens an opponent window but makes no rush). `meta.pro.params`
  records `eco_schedule` and `eco_send_max_wait_s`, `meta.pro.rush_events` the scheduled `eco_sends` and their
  `eco_entries`. `eco_schedule=False` builds the line as before the branch.
* **Stored lines.** `ensure_full` rebuilds a stored `decision/plans/pro_full/<match>_<slot>.json` whose
  `meta.pro.params.eco_schedule` is not true, so the lines built for the first run are rebuilt (from the dataset,
  in the harness's process) the first time a `proline` run draws them; nothing to delete by hand.
* **The player.** The line's scheduled rushes already fired before the arbiter's rungs (`SearchPlayer._line_rush`,
  from the cash the reaction actions leave), so no hold (fix hold or buy, save-for-kill, the danger pause, the
  rush response) ever vetoed them. New: a scheduled eco send stands down while sends are on our field
  (`_field_danger`: a rush event's danger pause or the fix need it created) or a kill order is out, the eco floor's
  stand-downs (`SearchPlayer._fire_rush`, only for `pro_eco@` entries; it sends nothing on that decision and its
  3 s wait goes on; `spend_stats["line_eco_off_field"]` / `["line_eco_off_order"]`). Attack rushes keep today's
  rule. `actions.py` is unchanged. The player report's `line_rushes.eco` gives the entries, the sends scheduled /
  sent, and the entries missed (their round passed before they started) / skipped (their wait ran out with sends
  left); an orders line `line eco pro_eco@<tick> skipped|missed` marks each.
* **Known limit.** The scripted rush machinery plays one rush at a time: while an attack rush fires (its span +
  2 s) the eco entries after it wait and then go out late, and an eco entry waiting for cash (at most 3 s) holds
  the next entry back. The schedule slips under a cash shortage instead of dropping everything; an entry whose
  round is two rounds past is missed.

**Measurement (the coordinator, one `proline` run as in the first run; not run on the branch).** On the records
that reached round 14, the round-14 scorecard's pro-copy income against the recorded pro's income at the same
tick (the first run's median $322 vs $477). Acceptance: the median difference within one eco send's income gain
(the `eco` of the record's own eco sends in rounds 12-14). Read with it the seat's `line_rushes.eco`
(sent / scheduled; the skipped share says whether cash, i.e. the over-building, is what still holds the income
down) and the tower value at round 14 against the record's.
