# The searched counter table (G4 stage 2, branch `train-counter`)

Spec: `docs/training/G4_PLAN_2026-10-21.md` §3.6 (and §4.7, §5.2). Code: `bloonsim/decision/counters.py` (keys, fix
candidates, the table, the hook helpers), `bloonsim/match/forks.py` (`FixSpec`, `_FixUnit`), `tools/counter_table.py`
(label / build / coverage / check-human / show / defender), the three hooks in `bloonsim/decision/player.py`
(`_prep_threat`, `_candidates`, `_defender_model`, `_counter_table`, `_counter_reserve`), the defender's purchase
choice in `bloonsim/decision/killfinder.py`. Tests: `tests/decision/test_counters.py`.

The table answers one question offline so play does not have to search it from scratch: *on a board like ours, at
this point of the calendar, which purchase holds the rushes that break us, and what does it cost?* It is a
learned-free, searched artefact: every entry is the outcome of fix forks (each one a full-match fork on the native
engine), aggregated over many positions. It **orders and prices**; it never replaces a verdict (the live fix search
still forks every candidate, G4 decision "the decision tick stays exact").

## 1. Keys

All keys are pure functions, the same string from a `MatchState` offline and from an `Observation` in play
(`test_families_equal_from_state_and_observation`).

| Key | Function | Rule | Example |
|---|---|---|---|
| board family | `board_family(towers, gd)` over `towers_of_state(ms, side)` / `towers_of_obs(obs[, opponent])` | defence towers sorted, `<type>:<p1><p2>`, `x2` for two at those tiers, `x3+` for three or more; then the farm bucket `F0` / `F1-2` / `F3-5` / `F6+`; `B` when a bank stands (a farm at path-2 tier >= 3, or a `MonkeyBank`) | `Bloonchipper:20,MonkeyApprentice:11x3+,F0` |
| plan family | `plan_family(plan)` | the composition's bloonsets without counts and variant numbers, `+c` / `+r` kept, then the spacing kind (`allout` / `spaced` / `delay` / `seen` / `recorded`) and `|boost` (the `eval.players.key_family` rules re-implemented: `decision/` never imports `eval`) | `ZebraGroup+c+RainbowSpaced|spaced|boost` |
| round bucket | `round_bucket(r)` | the largest calendar round <= r of `4, 8, 10, 12, 13, 15, 18, 20, 22, 25, 30` (0 before round 4) | round 14 -> 13 |

## 2. Fix candidates and labels

`fix_candidates(ms, side, gd, max_n=10)` (pure on the state: no belief, no player): one- and two-tier upgrades on
each path of every defence tower (legal combos only), a new tower of every defence type of the side's loadout at the
coverage spot (`reactions.placement_candidates`: the first free book spot of that type, else the `SpotPlanner`
coverage spot), and "sell every farm + the dearest upgrade the cash and the sales buy". Prices: `fix_price` =
`analysis.eco.step_cost` of the purchases less the sale value (never below 0). Cut to `max_n` by (cost, label).

A fix **label is portable** (tower type and tiers, never a tower id), so one label is the same purchase on every
board of a family, and `resolve_fix(label, ms, side, gd)` turns it into actions on any board:

| Label | Purchase |
|---|---|
| `up:<type>:<p1><p2>.<path>` | one tier on `path` of the first tower (by id) of `type` at tiers `p1 p2` |
| `up2:<type>:<p1><p2>.<path>` | two tiers on `path` of that tower |
| `new:<type>` | a new tower of `type` at the coverage spot (the type must be in the loadout) |
| `sell_up` | sell every farm, buy the dearest affordable upgrade with the cash plus the sales |

## 3. The labels: `FixSpec`

`FixSpec(levels=("cash",), max_plans=12, sets=("joint",), candidates=10, tolerance_frac=0.10, sim_s=15.0)` is a
`VulnSpec` with a third phase; its unit `_FixUnit` subclasses `_VulnUnit` (so phases 1-2 are the vulnerability
unit's own code):

1. the no-rush baseline (its leaks: the M1 allowance per plan);
2. every (plan, joint) fork: `opponent_plans` at the level, the joint monotone reaction set;
3. for every plan the joint set did not hold (`dead` / `broken` / `unresolved`; `error` left out, as
   `fix_with_reactions` leaves it out), every candidate: a `VulnForker` with `defender_cash_bonus = cost`, the
   candidate's actions stamped with `submit_base`, the eco stream, `allowance = baseline lives lost`, the plan at
   its start offset with the joint set and the arming's trigger (`_Triggers.live()` after every joint fork was
   noted: the trigger `find_vulnerabilities` arms and `fix_with_reactions` reads from the report), set key
   `<joint key>|<label>`. This is `vulnfinder.fix_with_reactions`' candidate job line for line (the one code path).

Each candidate is its own base; the unit puts the per-candidate sessions behind one session object
(`_FixUnit.Sessions`) so `iter_forks` schedules them unchanged.

Records (`declog.ForkRecord`, kind `vuln`): `ids.query_id = batch:fix:<level>@<position id>`, role `batch`; every
record carries `question.board_family`, `plan_family`, `round`, `round_bucket`; a phase-3 record has `set_name =
"fix"` and `question.fix = {label, kind, cost, actions}` (actions as `[class, field values...]` of the concrete
actions on that board).

Pinned by `test_fix_spec_records_equal_fix_with_reactions_inline_and_on_three_workers`: on 2 meta positions (Park,
round 13, player 1, opponent cash 3 000) x 2 failing plans x 3 candidates, every candidate's (cost, held, lives
lost with the death / unresolved penalties) from the records equals `fix_with_reactions`' table row for the report
built from the unit's phase 1; the records are equal inline and on a 3-worker pool (`verify_recipes`, no recipe
fallback). Measured on that test: 46 forks in 1.4 s inline (2 positions, levels cash and 3 000, 6 plans, 3
candidates).

## 4. The table

File `bloonsim/decision/counters/<name>.json.gz` (canonical JSON, gzip without a timestamp: the bytes are a pure
function of the labels; `CounterTable.hash` = sha16 of the file bytes). Schema §4.7, plus `rows[].flagged` and
`built.plan_families` (every plan family any labelled position forked, held or not: the human check's "lattice
gap"):

```json
{"schema": 1, "name": "v1",
 "built": {"labels": [["<file>", "<sha16>"]], "positions": 6000, "split": "train", "engine": "...", "commit": "...",
           "behaviour_hash": "...", "fix_spec": {"kind": "fix", "...": "..."}, "plan_families": ["..."]},
 "rows": [{"family": "Bloonchipper:20,MonkeyApprentice:11x3+,F0", "round": 10, "plan_family": "PinkGroup|allout|boost",
           "n": 14, "fix": {"label": "up:Bloonchipper:20.1", "kind": "up", "cost": 300.0,
                            "actions": [["UpgradeTower", "Bloonchipper", "20", 1]]},
           "held_frac": 1.0, "lives_lost_max": 3, "leak_margin_ticks": 412, "flagged": false,
           "alternatives": [{"label": "new:MonkeyApprentice", "cost": 500.0, "held_frac": 0.86}]}]}
```

Build rule per cell (board family, round bucket, plan family): a position of the cell *holds* under a label when
that fix held every failing plan of that family in the position; `held_frac` = positions held / `n` positions. The
row's fix is the cheapest label holding in every position, else the label with the largest share (`flagged`);
`cost` is the largest price seen, `lives_lost_max` the worst lives lost of its forks, `leak_margin_ticks` the
earliest leak after the position's tick (None: none leaked); `alternatives` the next three by (share descending,
cost, label). The split (`--split train|holdout`) is by game: sha256 of the match tag and the position id's
`<kind>:<match>` prefix, parity of the first byte, so every position of one game is in one half.

API: `CounterTable.load(name)` (a name -> `decision/counters/<name>.json.gz`; a path as given, relative to the
repository root; cached per file), `.lookup(family, round_bucket, plan_family)` (exact keys only: an unseen family
returns None and the live fix search runs as before, never the nearest row), `.rows_for(family, round)`,
`.top_fixes(family, round, k)` (the defender model's fixes: unflagged first, then the number of plan families they
answer, cost, label), `cover_fix(rows)` (the reserve's fix), `.hash`.

## 5. The tool

```
python3 -I tools/venv_run.py . tools/counter_table.py label --positions <set>.positions.jsonl --workers 16 --out <f>.fixforks.jsonl.gz
python3 -I tools/venv_run.py . tools/counter_table.py build --labels <f>.fixforks.jsonl.gz --split train --out bloonsim/decision/counters/v1.json.gz
python3 -I tools/venv_run.py . tools/counter_table.py coverage --table v1 --labels <f>.fixforks.jsonl.gz --split holdout
python3 -I tools/venv_run.py . tools/counter_table.py check-human --table v1 --human docs/training/counters_human.json [--positions tests/decision/fixtures/d9_human_positions.jsonl]
python3 -I tools/venv_run.py . tools/counter_table.py show --table v1 [--family F] [--round R]
python3 -I tools/venv_run.py . tools/counter_table.py defender --table v1 --positions <kill positions> --n 300 --workers 16
```

* `label --resume`: an interrupted run's `--out` is kept, not overwritten. The tool reads the rows already there
  (it reads through a gzip stream a killed writer cut off), keeps every position whose rows are complete (the key is
  each row's `ids.position_id`; a position's rows are contiguous, so every position but the last one in the file is
  complete; the last one is labelled again), rewrites the file to its first header plus those rows, labels the
  remaining positions and appends them as a new gzip member (`declog.iter_log` reads concatenated members). With
  `--summary`, the `file` block counts the rows and positions of the whole final file (`stats` is the new run only).
  Pass the same `--positions`, `--n` and spec flags as the first run. Without `--resume` an existing file is
  overwritten as before (`bloonsim/match/forks.py` `resume_positions`; `tests/train/test_label_resume.py`).
* `coverage`: the positions whose every breaking plan family has a row of their (family, bucket) (a position nothing
  breaks counts as covered; §5.2 success: >= 95 % of the held-out positions), the key coverage (any row for the
  position's family and bucket) and the breaking cells with a row.
* `check-human`: `docs/training/counters_human.json` holds 61 hand-transcribed counters of
  `research/strategy/counters.md` §1.1-1.6 (property, tower, tiers; powers and towerless answers left out). Each is
  `present` (a row of a plan family with that property whose fix or alternative leaves that tower at those tiers or
  more; with its price), `engine_gap` (the tower is not in `fast.bridge.NATIVE_TOWER_TYPES` or its tier sequence does
  not compile), `lattice_gap` (no labelled position forked a plan family of that property) or `table_gap` (such plans
  were forked; no row answers with that tower). With `--positions` (the D9 human positions of `train-human`) it also
  lists the plan families of the recorded human rushes and whether the table has rows for their bloonsets (the
  states are not in the fixture, so no board family: a lattice-coverage view of what humans sent).
* `defender` (§5.2 step 4): per position, `find_kill` with the player's defender model (`SearchConfig` reactions,
  p10 delay, placements, lookahead) without and with the table's top-3 fixes of the defender's family; reports the
  robust kills and the share that turn fragile or none with the fixes.

## 6. The hooks (behaviour parameters, absent in `default.json`)

All three read `behaviour.get("counter.<hook>", False)`: absent, every code path is the one before (no table is
loaded). `counter.table` names the table (default `v1`); a hook on with a missing table raises `FileNotFoundError`
(never silently off).

| Hook | Where | What | Changes |
|---|---|---|---|
| `counter.seed_fixes` | `_prep_threat` -> `counters.seed_fixes` | the table row's fix of every plan family of the prepared opponent plans (plan order, deduplicated, resolved on the belief for our side, priced by `fix_price`, at most cash + `fix_cash_payouts` payouts, on a rush event at most the cash now) ahead of `_defence_candidates`' list, deduplicated by actions, cut to `fix_candidates`; seeded labels `counter:<label>` | which candidates the fix search forks within its budget (they are also the reaction catalogue's emergency buys, so the armed set's key names the label); never a verdict: every candidate is still forked |
| `counter.reserve` | `_candidates` -> `_counter_reserve` | from `counter.reserve_window_s` (default 20) before the next round when it is a calendar round R until R starts: `HoldAction(reason="reserve", source="counter:<label>", gate=GateRef("fix", "counter@<table>:r<R>", "table"))` of `cover_fix(rows of (our family, R))` at the row's price; dropped once the fix is bought (our family changes, or an upgrade's source tower is gone) | eco stays above the reserve (the priority arbiter's reserve rung); no fork |
| `counter.defender` | `_defender_model` -> `KillFinder(defender_fixes=)` | the table's top-3 fixes of (the opponent's family, round bucket) as `(label, portable actions)`; passed by `queries._KILL_KW` / `_vote_kill` / `find_kill`, in the recipe's `ctor_kwargs` (only when non-empty); the `income` reaction's purchase choice offers the first unbought fix that applies and that the cash pays as option `fix`, ahead of the cheapest upgrade (with no lookahead budget it is taken first; with one, the lookahead sub-forks choose among all options) | **kill verdicts can change** (the modelled defender is stronger): off in every behaviour of this wave until §5.2 step 4 measures it |

Byte-equality off: `test_hooks_off_change_nothing` plays `b3:base` and `spend:fixhold` with the default behaviour and
with a behaviour naming a planted table and every hook false: no candidate, choice, status, think, order, fork order
or verdict differs; the gate's fixture / digest tests (`test_declog`, `test_resident`, the actions digests) are
unchanged.

Effective on planted boards (`tests/decision/test_counters.py`, planted table: player 1's B3 `base` family at round
10 with `up:Bloonchipper:20.1` for every plan family of the opponent lattice, player 0's family with
`up:MonkeyApprentice:01.0`, the empty board at calendar round 20 with `new:Bloonchipper`):

* seed (B3 `base`, hooks 1-2 on): 3 of the 5 threat thinks run on the planted family and fork
  `counter:up:Bloonchipper:20.1` first (it replaces the player's own `up:Bloonc#2.1->21`, the same action); the
  threat thinks fork the same number of forks (46 and 44); before / after: the fix chosen stays `plan:0 $600`
  (the early-defence rule now prefers the held plan step over the seeded purchase); choices identical, 0 verdict
  diffs; the differences are the armed-set name (`buy:counter:up:Bloonchipper:20.1`) in 19 statuses and 2 think
  outcomes, and one early-defence order line;
* reserve (spend board at round 19, $700, round 20 in 10 s): the hold `counter:new:Bloonchipper` $600 until the
  round start is in `choices.holds`; eco sends $0 with it vs $90 without; no hold outside the window or before a
  non-calendar round;
* defender (B3 `base`, player 1 attacking): `_defender_model` carries the fixes, the `KillFinder` and its recipe
  hold them, an `income` fork buys `up:MonkeyApprentice:01.0` (choice `fix:...` at the first income check), the
  fork without the hook buys none; the recipe rebuilt on a 2-worker pool (`verify_recipes`) gives the same record.

## 7. Champion registry

`champions.stamp` / `register` fill `counter_table` with `{name, sha16}` (`counters.table_stamp`) when the behaviour
names a table (`counter.table`, or `v1` when any counter hook is on); champion 0 names none (`null`, unchanged).
`register(counter_table=<name>)` overrides the behaviour's table.

## 8. For the stage-2 run (coordinator)

* §5.2 steps 1-2 run `label` / `build` / `coverage` / `check-human` as written; `c1.json` is written with
  `write_behaviour("c1", overrides={"counter.table": "v1", "counter.seed_fixes": true, "counter.reserve": true,
  "counter.defender": false}, ...)`.
* Label cost (an estimate, not measured at scale): phase 3 adds (failing plans x candidates) forks per position;
  at 10 candidates and, say, 3-5 failing plans of 12 that is 30-50 fix forks on top of the 13 vulnerability forks,
  about 4x a plain `VulnSpec` unit, so the 12 000-position run takes several hours at 534 forks/s rather than the
  ~1 h of §5.2 step 1 (positions nothing breaks cost only the 13). `--candidates 6` or `--plans 8` roughly halves
  it. The fix forks of one candidate share one base, so each candidate is one batch message per position.
* Open: whether `sell_up` belongs in the candidate set (it sells the bank the opponent's rush is often aimed at);
  the rows' `cost` is the largest price seen in the cell (village discounts vary by spot).
