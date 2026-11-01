# The reacting pro opponent: build notes (branch `eval-proline`, 2026-10-31)

Implements sections 3 and 4 of `docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md` (on main) with section 8's two
safeguards. Unit tests only; no evaluation was run. The first `proline` run is described at the end, not run.

## What was built

* **Builder** (`bloonsim/decision/prolines.py`, "full recorded lines"): `full_line(rec, slot)` turns one recorded
  slot into a `Line` that covers its whole game. It reads the match record from `matches.jsonl` and runs
  `dataset_tables.sequences` (the slot's `SEQUENCE_COLUMNS` row) and `dataset_tables.rush_events` on it, so the rows
  are the ones in the pro tables.
  * steps: every place / upgrade / sell / target step in recorded order. `min_round` = the recorded round.
    `min_cash` = the recorded `cash_before`, capped at 1.5 x the step's price under the record's rules (section 8);
    sells and targets get 0. A place step carries the recorded `position` and `position_side`, with `book_slot` as
    the fallback (as in `build_steps(spots=True)`). A target step carries the recorded mode.
  * **`by_round` is `NEVER_ROUND` = 999, not None.** `LineStep.deadline()` with `by_round=None` returns
    `min_round`, which makes a step urgent from its own round on: its cost is reserved, eco is held and `min_cash`
    is ignored (`LineMixin._line_open` / `_line_step`). The design means "never urgent", so the line stores a
    deadline that no game reaches.
  * reactive steps are dropped: a step whose tick falls inside an opponent rush window, from the other slot's event
    `first_spawn` to its `window_end` (`RUSH_WINDOW_TICKS` after its last wave finished spawning; this is the
    window of the dataset's reaction samples). They are counted in `meta.pro.reactive_steps`. A dropped placement
    also drops the later steps on that tower (`dependent`). Power uses are never steps.
  * lottery tower: `base.towers` = `players.pro.record_slot` towers (the lottery tower removed). A placement of the
    lottery tower is dropped with every later step on it (`outside_loadout`, `dependent`).
  * eco: `eco_windows([slot row], meta policy)`.
  * rushes: one `Rush` per rush event of the slot. `round` = the event's round. `delay_s` = its `dt` / 60. `sends`
    = its waves in order, with consecutive equal waves merged into a count. `window_s` = span / 60 + 2 s of slack:
    the queue limit and the decision cadence spread a burst, and a span of 0 would end the window at its first
    decision. `min_cash` = 0, `max_wait_s` = 5.
  * **eco-only rush events are not rushes** (`ECO_RUSHES = False`; `full_line(..., eco_rushes=True)` gives the
    literal rule). The rush rule's cost test (cost >= income) also passes for a cluster made only of eco sends. On
    the real dataset 1974 of the 3245 own rush events of the pro slots are eco-only. Under the literal rule the
    opponent's eco spam marks the pro's steps as reactions: across all 536 slots the median reactive share is 50 %
    (mean 47 %, p90 80 %), and 332 slots are above section 8's 40 % alarm. With eco-only events left out (no window,
    and no scheduled rush, because those sends are already in the eco windows) the median reactive share is 10.8 %
    (mean 18 %, p90 50 %), 98 slots are above 40 %, and a median 81 % of a slot's steps are kept (40 % under the
    literal rule). Eco waves inside a mixed event are left out of its `Rush` for the same reason.
  * `meta.pro` = `{match_id, slot, name, rank, side, map, mode, ruleset, towers, reactive_steps, steps: {recorded,
    kept, reactive, outside_loadout, dependent, other, reactive_share}, rush_events: {own, eco_only, rushes, rounds,
    opponent, opponent_eco_only}, opp_rush_windows, params, dataset}`.
  * CLI: `python -m bloonsim.decision.prolines full --match <id> --slot <k> [--out DIR] [--dataset DIR] [--dry]`
    and `full --all` (every slot `players.pro.pro_candidates` accepts, over all maps: 536 slots of 268 matches). It
    writes `decision/plans/pro_full/<match>_<slot>.json` atomically. That directory is in `.gitignore` because the
    files are generated.
* **Player param** `line=<path | pro_full:<match>/<slot>>` on a `search` spec (`harness.split_line`;
  `eval/players.py`; `planner.install_line`). The player's `Planner` (one is built from its base strategy if it has
  none) returns that line on every map, with its rushes. The player's `cfg.towers` become the line's towers, which
  is what `eval.players.loadout` and the harness use as its loadout. A `pro_full:` file that is missing is built
  first (`prolines.resolve_line`). `line=` cannot be combined with `loadout=`. `variant_spec` keeps the base arm's
  `line=`.
* **Scheduled rushes in the decision player.** Before this branch `SearchPlayer` never fired `ScriptConfig.rushes`:
  `Planner.attach` dropped them, and the spend decision has no rush rung. A line installed with rushes sets
  `player.line_rushes`. `SearchPlayer._spend` then runs `ScriptedPlayer._rush` before the arbiter, on the cash the
  decision's reaction actions leave, and takes what the sends cost out of the budget. One rush fires at a time, a
  wave waits inside the window for its cash, and a rush whose round has passed is missed. `orders` logs
  `line rush <name> firing|done|missed`, and `report()["line_rushes"]` counts them. Every other player has
  `line_rushes = False`, so nothing changes for it.
* **Harness opponent** `proline[:<match_id>/<slot>][,powers=0|1][,preset=<name>]` (`harness.parse_proline`, the
  `pro` grammar):
  * `pro_game` draws the record as for `pro`: the same seeded candidate, the side swap, the record's rules, its
    loadout and its powers (`powers=0`: none).
  * The opponent is `search:<preset or defence_only>,line=pro_full:<match>/<slot>`. Its line file is built when the
    jobs are built (in the main process, before the workers read it).
  * It keeps the harness's jitter draws, since it is a decision player and not a replay of recorded ticks.
  * Records carry `pro_match_id`, `pro_slot`, `pro_name`, `pro_rank`, `pro_side`, `pro_mode` / `pro_ruleset` and
    `pro_line`, and no `pro_stats`.
  * `_pro_summary` already tolerated missing `pro_stats` (their counters count 0). Its block gets `lines` (the number
    of proline games), and the markdown prints a proline line instead of the replay counters.
  * Records of every existing spec are unchanged (`test_empty_specs_byte_equal_harness_run` passes).

## Builder output on two real slots (built into `tmp_scratch/pro_full`, not committed)

`tmp_scratch/two_slots.py` picks the first pro slot of park and of the_rift whose line schedules a rush. The first
slot of each map scheduled none, because all of its rush events were eco-only: DUDOBOO/0 and DUDODGR/0.

| slot | map, side, loadout | steps kept / recorded | reactive | outside loadout / dependent | rush events (eco-only) -> rushes | opp. windows | eco windows |
|---|---|---|---|---|---|---|---|
| DUDOBOO/1 'BH alesso' | park, right, BananaFarm+MonkeyApprentice+MonkeyBuccaneer | 28 / 30 (6 place, 19 upgrade, 3 sell) | 0 (0 %) | 2 / 0 | 4 (3) -> 1: r14 +18.7 s, 5 x RainbowGroup1 then 3 x ZebraGroup1, window 4.5 s | 0 | r0 off, r2 on @4/round, r4 @1.67, r7 @7 |
| DUDODGR/1 'Cristian' | the_rift, right, GlueGunner+BananaFarm+HeliPilot | 44 / 45 (9 place, 30 upgrade, 4 sell, 1 target) | 0 (0 %) | 1 / 0 | 7 (0) -> 7: r16, r17, r18 x2, r19, r20 x2 (Lead groups, a regrow Lead burst, MOAB r18, 2 x BFB r20), windows 4-12 s | 0 | r0 off, r2 @2, r4 @4.33, r10 @0.33, r12 @2.33, r14 off, r17 @0.67 |
| DUDOBOO/0 | park, left, MonkeyEngineer+BananaFarm+SpikeFactory | 30 / 43 | 12 (28 %): inside DUDOBOO/1's r14 rush window | 1 / 0 | 3 (3) -> 0 | 1 | r0 off, r2 @3, r9 off, r12 @4.67 |
| DUDODGR/0 'Professor Evil' | the_rift, left, BananaFarm+MonkeyAce+Bloonchipper | 35 / 80 | 44 (55 %): 7 windows of DUDODGR/1's late Lead / MOAB / BFB rushes | 1 / 0 | 1 (1) -> 0 | 7 | r0 off, r7 @2.5, r8 off |

In all four lines `min_cash` > 0 is set on every place / upgrade step (25 of 25, 38 of 38, 26 of 26, 26 of 26), and
every place step carries its recorded spot. First steps of DUDOBOO/1: BananaFarm r1 min_cash 1150; upgrade t2.0 r2
600; Buccaneer r2 675; upgrade t3.1 r3 574. DUDODGR/0 shows the window problem that remains: the opponent's seven
late rushes take 44 of its 80 steps, the late-game farm and defence buys. That is above section 8's 40 % alarm.
Across the dataset, 98 of 536 slots are above 40 % even with eco-only events left out.

## Tests

* `tests/decision/test_prolines.py` adds 5 tests, all on a hand-made two-slot match record. They check: the steps,
  the `min_cash` cap, `position_side`, the dropped lottery tower and its dependent step, two reactive steps dropped
  and counted, the eco windows equal to `eco_windows` of the row, one `Rush` from the slot's rush event while its
  eco-only cluster gives none, the literal rule (`eco_rushes=True`), the other slot, the atomic save round trip,
  the refs, and the `full` CLI with `resolve_line` building on demand.
* `tests/eval/test_proline.py` adds 5 tests:
  * the spec parse;
  * `line=` / `split_line` / `variant_spec`;
  * the draw equals the `pro` draw (record, slot, sides, loadouts, powers, rules, bot draws), the opponent is a
    `search:defence_only` with the `pro_full` line and keeps its own jitter, and `powers=0` works;
  * the spec resolves to a `SearchPlayer` with the fixed line, its rushes and its towers;
  * one 3-round harness game (2 games through `evaluate`, `workers=0`, plus 1 game through `play_match`): the
    records carry the stamps and no `pro_stats`, the summary has `lines`, and the proline seat buys the farm and
    sends exactly the line rush's two RedGroup1.
* Results:
  * `tests/decision/test_noise.py::test_empty_specs_byte_equal_harness_run` and `tests/decision/test_prolines.py`:
    32 passed.
  * `tests/players` and `tests/eval`: 33 passed.
  * `tests/decision/test_loadouts.py`, `test_planner.py`, `test_mixture.py` and `test_spend.py` with
    `-m "not slow"`: 38 passed.

## The first `proline` run (design section 5, measure 1; not run)

Before `proline` is used as a measure, it must survive the early game against the bot at `attack=0`: the proline
seat should reach round 14 in at least 90 % of games (the open-loop pro did in about 49 %). Use the maps, seed and size
of the first open-loop pro run (`pro_opponent_2026-10-31.md`). Both seats are decision players, so the cost is about
twice a `pro` game. Run it with 8 workers and nothing else running:

```
python3 -I tools/venv_run.py . tools/evaluate.py --bot search:defence_only,behaviour=pro --opponent proline \
  --maps park,the_rift,offside,interchange,snowy_castle --seed 1 --max-games 80 --batch 40 --workers 8 \
  --no-sprt-stop --score-round 14 --json docs/strategy/results/pro_reacting_2026-10-31.json \
  --md docs/strategy/results/pro_reacting_2026-10-31.md
```

Optionally build every line first with `python -m bloonsim.decision.prolines full --all` (one process; the run
builds any missing file itself). Read: the proline seat's survival to round 14 (scorecard `opp` dead-before count), and the
end-round histogram of its deaths. If it dies early, the first ten early deaths show whether dropped reactive steps,
the `min_cash` gate or a missed rush starved its defence. `meta.pro.steps.reactive_share` gives the share per slot.

## Open

* Lottery-tower slots: a pro who built around the lottery tower loses those steps and everything on them, as the
  open-loop replay does (refused `not_in_loadout`). DUACGGB/0 (battle_park, 5 MonkeySubs) keeps 6 of 34 steps.
  `meta.pro.steps.outside_loadout` / `dependent` flag such slots; the harness does not skip them.
* Rush timing: the scripted rush fires at `delay_s` into the sim's round, and the sim's rounds may not start at the
  record's ticks. The rush competes with fixes for cash: it runs before the fix rung and only keeps the reactions'
  cost. Revisit if proline seats die right after their own rushes.
* Powers: the proline seat gets the record's powers, as `pro` does. Its reaction policy uses only the three
  `PowerNames` powers, so another recorded power is carried but never used.
* In the smoke game the decision player's own reaction policy re-issued a refused PlaceTower
  (`insufficient_cash`) on several decisions and sold the line's farm. That is existing reaction behaviour under
  Arena prices, not line code, but it is worth a look before the run.
