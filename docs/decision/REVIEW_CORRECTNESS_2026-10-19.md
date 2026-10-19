# Correctness review of the decision-layer wave (2026-10-19, main e698001, range 5180e4b..e698001)

Adversarial read of `bloonsim/decision/` (finders, reactions, fork pool, bounds, belief, checkpoints, planner, player,
config), `match/observation.py` + `cpp/full/fs_obs.cpp` (`own_field_sends`), `match/pool.py`, `bloonsim/eval/` and
the decision tests. Two findings were confirmed by running code (scratch scripts, noted inline); the rest by reading.

## Summary

- **1 blocker**: a vulnerability report that ran out of budget before judging every plan reads as *safe*; the live
  player, the checkpoint judge and the planner all consume it (the_rift "feasible" rests on 3 such checkpoints).
- **4 important**: counter-rush "survive" verdicts assume reactions the live player never arms; event-tick forks run
  without the reaction fired on that tick (simulator != live path); kill / counter-rush orders are never re-checked
  for affordability; the kill finder's "robust" uses the lenient estimate for the *defender's* sell-and-upgrade cash.
- **6 minor**: allowance horizon mismatch, rejected sends counted as "in", a one-tick gating race, a wall-time
  assertion in the default suite, a test that excuses the live/simulator divergence, the head's `-1` entry.
- Verified sound: determinism across worker counts, B4a, the 1800-tick lookback, bounds clipping, budget accounting,
  the counter-rush event matching (details at the end).

## Status (branch `dec-fixes`, 2026-10-19)

| Finding | Status |
|---|---|
| B1 exhausted report reads as safe | fixed in a15bc0e (`VulnReport.complete` / `status`, no-reaction forks first; player, checkpoint judge, planner treat incomplete as not held); the_rift is **not** feasible: r10 broken with a complete judge (DESIGN §9.5) |
| I1 survive verdicts on reactions never armed | fixed in 83d05dd (`find_vulnerabilities(live_armed=True)`: the live armed set only) |
| I2 event-tick forks without the tick's reaction | fixed in 867a8bc (reaction stamped into the belief state; results delivered in the fork; simulator == early path) |
| I3 kill / counter-rush orders not re-checked | fixed in 6c45b26 (funding less spend since the think, boost check, drop and re-think; reaction purchases out of the kill think's cash and budget) |
| I4 kill finder's defender on the lenient estimate | fixed in 9f286a8 (`build_belief(consumer="kill")`: `cash_hi`) |
| M1 allowance horizon | fixed in 0ec1e87 (per-plan allowance from the baseline's leak ticks; event re-check from the last baseline) |
| M2 rejected sends counted as in | fixed in 0ec1e87 for the vulnerability finder (`unresolved`, never `held`); kill finder: n/a (a refused send only weakens the attacker: conservative for a kill) |
| M3 kill due before the event | fixed in 0ec1e87 (kill dues apply after the rush-event detection) |
| M4 wall-time assertion | fixed in 0ec1e87 (printed only) |
| M5 test excuses the divergence | fixed in 867a8bc (the early run compares the full orders and vuln trace) |
| M6 head `-1` entry | n/a for Boosts Only (no interval spawn modifier); assertion added in 0ec1e87 (`ReactionPolicy.observe`) |
| B1 / I3 / I4 in the verdict cache (`dec-reuse`) | fixed in the dec-reuse merge commit: `VerdictCache.threat_status` (no "safe" from an exhausted think), "verdict-kill" orders through the affordability check, the loop's kill defender on `cash_hi`; open: no frozen-defender cap in the loop's kill forks |
| (coordinator) park search-vs-meta kills that never killed | fixed in 6589e61: the frozen defender (no-rush cap at the first leak, `income` reaction), not I3 / I4 |

## Findings

### B1 (blocker). An exhausted vulnerability report is "safe"

`bloonsim/decision/vulnfinder.py:159-165`: `VulnReport.safe = not self.failing`, and `failing` only lists plans that
were evaluated. The plan loop stops silently when the budget is gone (`vulnfinder.py:592-595`: `rep.exhausted = True;
break`), so every plan after the cut is simply absent. Nothing downstream reads `exhausted`:

- live player: `_threat_safe = rep.safe` (`player.py:788-789`), then `_skip_threat` repeats the "safe" answer for up
  to `threat_skip_max` periods while the signature holds (`player.py:822-837`); `_apply_due` clears the danger pause on
  `rep.safe` (`player.py:903-905`); the rush-event field verdict `_field_verdict = (event.tick, rep.safe, ...)`
  (`player.py:892`) and the counter-rush gates `rep.safe` (`player.py:874-875`, `893-895`) are the same property, so an
  event re-check cut after the field plan clears a counter-rush with the opponent's lattice unjudged;
- checkpoint judge: `return rep.safe, ...` (`vulnfinder.py:843-844`), i.e. `Checkpoint.held` and the eco reserve;
- planner: `checkpoint_check` returns `rep.safe` as `held` (`planner.py:456`, `461`).

Reproduced (park round-10 meta board, 12 plans, cash 6000, tolerance 15): `VulnBudget(max_forks=1)` ->
`safe=True exhausted=True evaluated=0`; `max_forks=2,3` -> safe with 1-2 held plans; `max_forks=200` -> **not** safe,
3 failing plans. Planner trajectories of the stored lines under their recorded config (`vuln_forks=32`, 16 plans):
the_rift r10 `held=True exhausted=True evaluated=9/16`, r12 `13/16`, r13 `15/16`; park r10 `15/16`. The "the_rift
feasible (0 broken)" result in DESIGN 9.5 / the merge message is therefore unverified at three checkpoints.

Fix: make incompleteness visible and fail-safe: `safe` = no failing plan **and** every plan judged (or add
`complete` and have the player, the judge and the planner treat an incomplete report as unsafe / `unresolved`);
better, judge every plan's no-reaction fork before spending forks on reaction sets so a cut never skips whole plans.
Test: `find_vulnerabilities(..., VulnBudget(max_forks=1))` on the park r10 board must not be safe; a planner
checkpoint with `evaluated < plans_total` must not be held; re-run the_rift gate and record `exhausted` per checkpoint.

### I1 (important). A "survive" verdict may rest on reactions the live player never arms

The survive re-check (`player.py:703-718`, `757-763`, `817-819`) runs the ordinary search: forks are copies armed with
the finder's candidate sets at `at` (`reactions.py:422-441`, `463-467`), including `sell_buy`, `buy:<candidate>` and
targeting sets from the catalogue (`reactions.py:290-332`; `candidates=cands` is passed at `player.py:761`), and
`rep.safe` is "every plan held under `rep.armed`" (`vulnfinder.py:642-703`). But the survive due only sets
`verified=True` (`player.py:864-876`); it never calls `reactions.arm(rep.armed, ...)`, so the live policy keeps the
event re-check's set. Scenario: the hold re-check failed with armed `Boost`; the survive forks find `Boost+sell_buy`
leaves >= 20 lives, `safe=True`; the counter-rush goes out one decision later while the live player never sells the
farms, and leaks past the margin (or dies) to the rush on the field. The test
`test_counter_rush_over_tolerance_but_surviving` passes because its field survives with the defaults.

Fix: in survive mode restrict the catalogue to the live policy's armed set (no candidates, no default set, no new
reactions), or arm `rep.armed` when the survive due applies. Test: a board where only `sell_buy` survives with a live
policy armed `Boost` only must not clear the counter-rush.

### I2 (important). Event-tick forks exclude the reaction fired on that tick; simulator and live path differ

In `_act` the reaction policy decides first (`player.py:265`), the thinks run next (`:274`), and the reaction actions
are returned at the end (`:315-317`). In the simulator they reach the match only after `act` returns, so
`belief_from_match` (`:323`) builds the fork base without them (`belief.py:690` keeps only pending actions already in
the match), while the policy copies carry `fired=True` and the action in `waiting` (`reactions.py:432-434`,
`495-507`): in the fork the reaction is neither applied nor re-issued, and its result never arrives (`vulnfinder.py:
372-389` only matches the fork's own submissions), so `waiting` never clears. Every rush event where the policy was
already armed is therefore judged on a board without the Tower Boost / sell-and-upgrade / purchase that the player
did fire at that tick: "not held" too often, a fix purchase (eco cost), `_field_verdict` not held, counter-rush
blocked. With a live runner's `early_submit` the actions *are* pending in the mirror, so the forks differ from the
simulator's: the evaluation harness does not evaluate the decisions the live bot makes.
`tests/decision/test_rush_reactions.py:292-298` records exactly this ("the forks start from a different base ... the
early run is compared on the event ticks only").

Fix: submit the decision's reaction actions to the forker's base (`base.submit(me, a, at_tick=obs.tick +
react_stamp_ticks)`) in both paths, and drop them from the fork copy's `waiting` (or let the fork deliver their
results). Test: the early-hook run of `test_reaction_does_not_wait_for_a_slow_think` must reproduce the full order
list, not only the `react issue` lines.

### I3 (important). Kill and counter-rush orders are never re-checked for affordability

`_counter_step` turns the stored result into an order on verification (`player.py:652-653`) and `_apply_due` does the
same for a periodic kill 30 ticks after the think (`:922-923`); `_kill_orders` then sends what the free cash allows
and reserves the rest (`:968-1002`), with defence orders served first (`:299-300`). Between the event kill think (cash
at the event tick, `:430`) and the send, the player buys the event's fix (`DefenceOrder` from the same event's
re-check), the policy's `buy:`/`sell_buy` reactions, and the survive wait can last 3 s: the verified plan is sent as a
trickle of whatever is affordable, eco and builds held meanwhile, and the opponent's reaction (modelled against the
whole plan) now faces a partial rush. The event kill think itself overstates its cash: a `buy:` reaction issued in the
same `act` is a `_Pending` of cost 0 (`:295`, `:430`).

Fix: require `free cash >= res.best.cost` (and the plan's boost still available) when the order is created, else
re-think or drop it; subtract the reaction purchases of the current decision from the kill think's cash.
Test: event kill with a fix purchase in between -> no partial send; `kill_trace` cash == cash after the reaction.

### I4 (important). The kill finder's "robust" verdict funds the defender's reactions with the lenient estimate

`build_belief` sets the opponent's cash to `live_cash(model, cfg)` for every consumer (`belief.py:653-656`); the kill
finder's `sell_buy` reaction reads that cash for the defender's upgrades (`killfinder.py:265-268`,
`reactions.py:112-120`), and `config.py:53-58` documents it. For the vulnerability finder a *lower* opponent cash is
the lenient direction; for the kill finder it is the optimistic one: a kill that is "robust" against a defender who
can afford one upgrade is fragile against the same defender with the worst-case cash, and `_kill_hot` / the counter-
rush then act on it. Fix: give the kill finder's defender the cash upper bound (`model.cash_hi(...)`, i.e. a
per-consumer cash in `build_belief` or `KillFinder(attacker_cash=..., defender_cash=...)`). Test: a board where the
exhaustive finder under `worst_case` reports fragile must not be `kill` under `lenient`.

### M1 (minor). The natural-leak allowance is measured over the longest horizon

The baseline fork runs to `max(horizon_end(p))` (`vulnfinder.py:577-590`) and its leaks are added to the tolerance of
every plan fork (`:270`), including short ones, and the event re-check reuses the last periodic baseline for a
different horizon (`player.py:758`, `770`). Natural leaks that fall after a plan's horizon pad that plan's tolerance.
Fix: allowance = the baseline's leaks before the plan's end tick (record the baseline's leak ticks).

### M2 (minor). A send rejected for a non-queue reason counts as "in" and the rush as held

`sends_in()` counts `rejected` sends as delivered (`vulnfinder.py:298-299`, `383-386`; `killfinder.py:401-402`), so a
plan whose send is refused (cash rounding, a lock) is judged on a weaker rush; for the vulnerability finder that is
the anti-conservative direction. Fix: a non-`queue_full` rejection -> verdict `error`/`unresolved` (never `held`).

### M3 (minor). One-tick race: a kill due applies before the event that should gate it

`_apply_due` (`player.py:261`) runs before `_rush_event` (`:271`); a periodic kill whose due tick coincides with the
decision that detects a new rush cluster is sent ungated (`:919-924`, `_unheld_event` sees the previous verdict).
Fix: detect the event first, then apply dues.

### M4 (minor). Wall-time assertion in the default suite

`tests/decision/test_vulnfinder.py:280-284` asserts `per_tenth >= 0.5` forks per 0.1 s: flaky on a loaded machine
(the project runs suites at load 40). Move behind `slow` or print only.

### M5 (minor). A test excuses the live/simulator divergence

`tests/decision/test_rush_reactions.py:292-298` compares the early-hook run on `react issue` lines only because the
orders differ (see I2). After the I2 fix it should compare `orders` in full.

### M6 (minor). The head's `-1` entry is never `new`

`observation.py:323-325`: under an interval spawn modifier the head is listed with first tick `-1` and `new=False`,
so neither the policy (`reactions.py:519-524`) nor the detector (`:626-629`) sees the wave until it finishes. Boosts
Only has no such modifier (documented); worth an assertion if other modes are ever run.

## Verified correct (checked, no action needed)

- **Determinism.** Fork records are pure functions of (base, job) keyed by `ForkJob.key` (`forkpool.py:97-103`);
  the finders consume in a fixed order and count on consumption; prefetch / follow-ups only fill the cache
  (`forkpool.py:374-410`, `593-607`); worker choice (`:532`) cannot change a record; `forker_spec` ships the same
  `_ms` (pending base submissions are exported, `rollout.py:214-217`, `264-281`) so `fix_with_reactions` and
  `checkpoint_judge` forks agree in-process and on the pool. `perf_counter` uses in `decision/` and `eval/` are
  reporting only; `counter_rush_wait_s`, latencies and windows are converted to ticks; `_dec_period` is tick-derived;
  the planner draws from `SearchRng(seed)`; eval jobs from `SeedSequence([seed, i])`. Escalated re-runs are counted
  twice by design and flow into `CycleBudget` through `res.forks` / `rep.forks`.
- **B4a.** Static audit + guarded-match test; `planner._MatchView` exposes `.state` only to the gateway; the pool
  binds the `Rollout`; `eval_report` / `Recorder` read player-local data and the Observation.
- **own_field_sends.** Lookback 1800 >= the longest head duration (719 ticks, `ZOMGSpaced1`, q = 1; computed over
  the catalogue); the head's SEND_STARTED is always the newest on the field, so the `pop` is safe, and an empty
  `starts` skips it; finished waves are listed exactly once by `since_tick <= f < tick`, the head once by
  `f >= since_tick`; the native builder mirrors the Python one including the mirror's log after an export
  (`rollout.py:461-464`, `fs_obs.cpp:471-528`, `test_since_tick_and_mirror_merge`).
- **Bounds.** `cash_now = min(max(cap, lo), c.hi)` and `est = max(lo, min(est, worst))` keep the estimate in
  `[lo, worst]` (`bounds.py:194`, `209`); `_eco_cap` uses the latest certain eco wave only; `from_priors` with no
  data returns the base; reserve caps are both in cash and the smaller wins (`bounds.py:225-232`,
  `checkpoints.py:315-318`); `estimate_at_round(rnd <= now)` is "now".
- **Budgets.** `CycleBudget.grant/spend/exhausted` (`forkpool.py:734-763`); one budget per `act`; the survive think
  only runs without an event; a kill-first cycle can defer the threat think by one act at most.
- **Counter-rush gating.** The held verdict must carry the same event tick (`player.py:617-618`); the send is one
  decision after `verified_at`; a new event drops pending kill dues and re-routes the kill through `counter`
  (`:350-358`, `:453-455`); the drop after `counter_rush_wait_s` is tick-based.
- **Tolerance arithmetic.** `leak_tolerance` caps at `lives - 1` and >= 0; survive tolerance `max(0, lives - 20)`;
  death is always `dead` regardless of the allowance (`vulnfinder.py:398-401`).
- **Policy copies.** Every fork job gets its own copy, `run_job` copies again, shared members are immutable or
  caches (`reactions.py:427-441`); no think mutates the live policy.
