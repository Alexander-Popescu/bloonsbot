# Defence audit for Phase 3 (Task 3.1 of `docs/goldenPlan.md`), 2026-11-27

Read on branch `p2_eco_v2` (worktree `wt/p2_eco_v2`). Paths below are under `bloonsim/` of that worktree unless
they start with `docs/` or `game_data/`. Nothing was run; every statement is from the code or the named document.
Tier notation as in `docs/league/SIM_CHECK_PHASE1.md`: first number path 0, second path 1. Apprentice x/3 Dragon's
Breath, x/4 Summon Phoenix; Chipper 3/x Super Wide Funnel, 4/x Omni-Shredder, x/4 Supa-Vac.

## 1. Abilities (Summon Phoenix, Supa-Vac)

Simulator:
- The action exists: `UseAbility(tower_id, slot=None)` (`match/actions.py:61-66`), applied by `match/match.py:901-922`
  -> `engine/abilities.py:135 use_ability(begin=True)`; native in the C++ engine (`cpp/full/fs_actions.cpp:1382`
  `do_ability`; `fast/rollout.py:6-8`), so a fork that submits one stays native.
- Ready state of a tower: `engine/abilities.py:240 ability_status(ms, gd, tower)` -> `[(slot, seconds left)]`, 0.0 =
  ready; an empty list = no ability.
- The bot never uses one: no `UseAbility` in `decision_core/` (`react.py`, `player.py`, `plan.py`: no occurrence).
  `react.answers` (`react.py:392-479`) lists purchases and `powers` (`react.py:482-503`) lists Tower Boost / Red Hot
  Spikes only; `run` (`react.py:149-303`) submits what it is given.
- Upgrade paths: `answers` group 1 (`react.py:443-451`) offers the next tier of both paths of every standing
  defence tower, one tier per answer (two when the tier only adds camo targeting: Apprentice x/2, `react.py:447`).
  `lab/answers.py:70-119 price_actions` drops an illegal combination. So 2/4, 3/2, 4/2 and x/4 are reachable, but
  only one tier per think, each tier chosen by its own fork; no fork ever holds the chain (0/1 -> 2/4 is five
  answers). Prices (`SIM_CHECK_PHASE1.md` section 1): Apprentice 2/3 total 5,250, 2/4 total 9,250; Chipper 3/0
  5,250, 3/2 6,000, 4/0 11,250, 2/4 13,600.
- Supa-Vac excludes the ZOMG (`SIM_CHECK_PHASE1.md:29`); Phoenix plane lives 23.0 s, cooldown 60 s (`:33-34`).

Live:
- `UseAbility` is a live kind (`live/enact.py:92-93`). Plan: `live/enact_ui.py:2387-2412 _plan_UseAbility`: no tower
  panel; it refuses `NO_ABILITY` / `ABILITY_NOT_READY` from the tower's `ability_ready`, then clicks the
  `CAbilityButton` named "Ability" whose sprite (or a child's, or the walker's `extra["icon"]`) is one of the tower
  type's icons from `ScreenDefinitions/AbilitySelectionScreen/AbilityIcons.json` (`enact_ui.py:1421-1458`).
- The button fires the type's next ready weapon, not the tower named (`enact_ui.py:2398-2399`,
  `screens_spec.json:15789`): with two 2/4 Apprentices the tower that fires live can differ from the fork's.
- Verify: the tower's ability timer rises by 0.5 s (`live/actuate.py:1503-1514`); feed predicate
  `live/transaction.py:278-284`. The loop's guard treats it as free (`live/loop.py:82`, `:563-573`); it still goes
  into the decision's transaction (`transaction.py:58`: not an unpaced kind).
- Ever run live: never with an `ok` result on record. E10 match 9b: 15 uses refused (button not found,
  `enact_ui.py:1445-1447`; the lookup was widened after it). `SIM_CHECK_PHASE1.md:113`: no ability action by the
  bot in any session. The fixed-point layout still lists the button as pending (`screen/layout.py:453`); the
  UI-tree planner ignores that (`enact_ui.py:991-992`).

## 2. Targeting (`Strong` on 3/x and 4/x Chippers)

Simulator:
- The action exists: `SetTargeting(tower_id, mode)` (`match/actions.py:46-49`), `match/match.py:848-874`; native
  (`fs_actions.cpp:1267`). Allowed modes of a Chipper: First, Last, Close, Strong (`match/match.py:627-645`;
  `unknowns.py:265`; `Bloonchipper.tower:27` has `TargetingMode` First and no `AvailableTargetModes`).
- Default: a new tower's `targeting` is the data's `TargetingMode`, First (`engine/towers.py:293`). A weapon aims by
  the tower's mode unless it has `SelfTargetMode` (`engine/weapons.py:118`); `BloonchipperMoab.weapon` has none.
- What the suck picks: of the bloons in range 110 that pass the filter (not ZOMG, not already sucked / shredded /
  on a curve: `BloonchipperMoab.weapon:10-17`), First = least distance to the end, tie the higher RBE
  (`engine/targeting.py:380-388`); Strong = highest file RBE, tie the least distance to the end (`:396-400`). On
  First a ceramic ahead of a MOAB is taken first; no grab while a MOAB-class bloon is stored
  (`SIM_CHECK_PHASE1.md:60`).
- Open simulator issue 235 (`docs/league/OPEN_ISSUES.md:181`): Strong's order among bloons of equal RBE is not the
  game's grid scan. Not blocking.
- The bot never sets a mode: no `SetTargeting` in `decision_core/`.

Live:
- `live/enact_ui.py:2297-2311 _plan_SetTargeting`: tower panel -> `NextTargetMode` clicked until the box text reads
  `Target: <mode>` (`_run_target`, `:1880-1926`) -> Escape, or the panel kept open for the next order on the same
  tower (`PANEL_REUSE`, `:2241-2258`). When the ability button lies over `NextTargetMode` it uses `PrevTargetMode`
  (`:1897-1906`, E10 match 4): this case appears exactly when an ability tower is on the board.
- Verify: `tower.targeting` from memory (`live/memstate.py:157`, `transaction.py:270-272`).
- Ever run live: yes by the bench probe (`live/run.py:905-950`) and in E10; never by `PlanPlayer`.

## 3. Where the four rules attach

### 3a. Board-retention value

Where candidates are compared now: `defend`'s `rank` (`react.py:574-575`) = `plan.score(economy_of(fork end), lives
left after the margin, lives at the round's start, ticks)`. `plan.score` (`plan.py:213-221`) is an order, not a
price: dead below everything; alive, every life lost past `plan.spare` (`plan.py:224-227`, a third of the lives
above 75 per round) outranks any economy; within the spare the economy alone. `economy_of` (`react.py:311-326`)
counts cash + the sale value of every tower (`_sale`, `react.py:1266-1269`) + income and farm output to the horizon.
`rank` is read at `react.py:675`, `:702-704`, `:731-733`, `:744-748`; `good` uses the economy alone (`:727`, `:738`).
Otherwise the first answer that holds in the list order wins (`:671-674`, `:738`).

Attach: one new function in `react.py`, `retained(ms, side, gd, pr) -> float`, added to the economy inside `rank`
and inside `fork`'s `eco` (`react.py:574`, `:615`) only. Do not change `economy_of`: the plan search
(`tools/ladder_lib/search.py:280-284`) and the arena (`tools/league_lib/arena.py:268`) read it, and the project
rule ranks a board there by sale values.
- `retained` = sum over `_defence(ms, side)` of (rate x cumulative cost - `_sale(t)`), where the rate is
  `RETAIN_CORE` 0.9 for a tower at or above a core tier pair, `RETAIN_SPARE` 0.6 for a tower with both tiers at
  most 1 beyond the two of its type that cost most, and the sale rate (term 0) for every other tower. Three new
  `plan.Params` fields: `RETAIN_CORE`, `RETAIN_SPARE`, `CORE_TIERS = (("MonkeyApprentice", 2, 2), ("Bloonchipper",
  3, 2))` (at least those tiers on both paths). Cumulative cost: the spend `engine.towers.sell_value` reads
  (`engine/towers.py`, above `:716`; not read here).
- LivesPenalty: the code never prices a life. What it has: `plan.score`'s levels, `react.within`
  (`react.py:114-124`: lives left at least max(60, 0.55 x lives)), `plan.past` (`plan.py:233-239`) and the
  half-lives gate on powers and sales (`react.py:700`, `:708-713`, `:726`, `:736`). LivesPenalty is therefore
  `plan.score`'s existing life term, unchanged. A dollar figure per life would break the project rule ("nothing is
  priced in dollars that is not money").
- BoostPenalty: the same rule forbids a price. What the code has: a power is forked only when no cash answer
  holds and the best line ends below `HALF_LIVES` (`deep`, `react.py:700-710`), and it is taken as `good` / `bestp`
  (`:726-737`). Keep that order; in the bundle stage (3d) a bundle without Tower Boost is forked before the same
  bundle with it and wins a tie. No number.
- Fork cost: none (it reads fork ends already run).

### 3b. Phoenix and Strong in the candidate set

In `react.answers` (`react.py:392-479`), so `defend`, the forks' own thinks (`run.player.ponder`, `react.py:231-239`)
and `reserve` all get them:
- Ability: for each defence tower type, the first standing tower (id order) with `ability_status` slot at 0.0 ->
  `Answer("<name> ability", (UseAbility(id),), 0.0, group=1)`. One per type, because the live button is per type.
  Free and repeatable, so it is a cash answer (stage "cash"), not a power: the existing loop forks it and takes it
  when it holds. No condition on what the rush contains: its fork decides. One fork per ability type per think.
- Strong: when an answer's upgrades bring a tower to a tier whose weapon targets a MOAB-class bloon (Chipper path 0
  tier 3) and `"Strong"` is in `match.match.allowed_target_modes`, append `SetTargeting(id, "Strong")` to that
  answer's actions (same panel live, `PANEL_REUSE`). Zero extra forks. For a standing such tower not on Strong: one
  free answer `SetTargeting(id, "Strong")`, listed only while a MOAB-class bloon is on our track or in a wave to
  come (a `_moab(sd)` beside `_camo`, `react.py:385-389`).
- Needed with it: `react.PANEL_KINDS` (`react.py:33`) gets `"SetTargeting"`; `PlanPlayer._key` (`player.py:449-464`)
  gets each tower's targeting and ability-ready flag, else a think is not rerun when an ability comes off cooldown;
  `player.REFUSED_FOR_GOOD` already has `invalid_target_mode` (`player.py:64-65`). `LANDED_KINDS` needs no change (a
  result clears both kinds, `player.py:506-511`).
- Limit: an answer cannot upgrade a tower it places (the id is not known before the placement lands), so a bundle
  holds upgrades of standing towers and new towers at 0/0.

### 3c. Threat-envelope readiness = `react.reserve`

It is the same fork. `reserve` (`react.py:943-981`) already asks "his worst rush on our board as it stands": rush =
`_counter(state, me, gd, (), 0, pr)` (`react.py:898-915`, candidates `_threats`, `:918-929`, from `rushes`,
`:764-797`); 0 if the fork holds (`:971`), or holds with Tower Boost used when his bloons arrive (`boost`,
`:965-969`); else the cost of the cheapest single purchase whose fork holds, less all farm sale value
(`:973-981`). Differences from the envelope, each a small change to the one function:
1. Tier: `rushes` takes only sets unlocked in the current round (`quote(...).unlocked`, `react.py:786-787`). Add a
   `rnd` argument passed to `quote(..., round=rnd)` (`match/sends.py:107-108`; used that way at `plan.py:401`).
   `_threats` adds the rows for round + `AHEAD_ROUNDS` (new `Params` field, 1 or 2).
2. Money: `reserve` calls `_counter(..., until=0)`. Pass the ticks to that round's start (`plan.table_start` or
   `react.next_end`); `_threats` then counts his cash + farm sales + income x payouts (`react.py:925-926`).
3. Our side: a single purchase with the cash raised to its cost (`react.py:975-977`). Replace by the bundle list of
   3d (cash + farm sales + Tower Boost).
4. Result: return `(reserve, promote)`. Holds as it stands or with a bundle: reserve as today (bundle cost less
   farm sale value, at least 0), `promote` None. No bundle holds: `promote` = the purchase toward a core tier
   whose fork ranks best by 3a, as `(actions, price)`; reserve = its price.
Player: `_defense_reserve` (`player.py:715-728`) keeps the cache and returns both; in `_act` (`player.py:388-392`)
`late = self._late(st, me)` becomes the `promote` value, same `(actions, price)` shape, so the dispatch and
`_economy(..., late)` (`player.py:609-615`) stay as they are. Then `_late` (`player.py:730-752`) and
`Params.LATE_SET` (`plan.py:58-61`) are deleted (`btv/picker.py` also matches the name `LATE_SET`: check it is its
own).
Fork cost: `_counter` one fork per candidate row (rows with RBE x 1.25 at least our lives; at most 4 per set,
`RUSH_N` 3 sets plus one per immunity), each up to `RUSH_TICKS` 3,600; twice now (this round, the ahead round);
then 1-2 forks, then the bundle list (3d, about 6). Cached per towers / lives / round / threat rows / boost ready
(`player.py:722-724`); add the ahead round's rows to the key. `reserve` has no deadline (only `defend` has,
`player.py:883`): live it runs inside `act`.

### 3d. Atomic emergency bundle and the desperation race

Where the one-purchase limit lives: only in `react`. An `Answer` is one purchase plus the farm sales that pay it
(`react.py:465-476`; group 0 is a prefix of plan steps, `:430-442`) and `defend` returns one (`:738-752`). Not in
the player: `_think` issues every action of the answer (`player.py:897`), `_issue` takes a list
(`player.py:426-441`). Not in the live layer: all paced actions of a decision are one transaction
(`live/loop.py:1146-1209`, `live/transaction.py:173-204`), steps in order, a non-send step only after the one
before is final (`transaction.py:12-13`), the rest cancelled after a failed non-send step (`:26-27`) and reported
(`not_run` -> `PlanPlayer.not_enacted`, `player.py:546-558`: decided again on the real board). A new transaction
starts only while the runner is idle (`loop.py:1212-1226`).

Bundle stage in `defend`, entered where a sale answer is tried today (no cash answer holds, the waiting fork does
not hold, `deep`: `react.py:700-713`), replacing the single sale answers:
1. `answers` also lists, per standing defence tower, the chain to its next core tier pair as one answer (several
   `UpgradeTower`, as the camo pair at `react.py:447`; priced by `price_actions`, which takes tiers in order).
2. Factor the pay loop `react.py:469-476` into `_paid(acts) -> Answer | None`: fewest farms (least value first,
   `_farm_sales`, `:337-343`) whose sales with the cash cover `price_actions(acts)`; None when everything sold
   does not pay. This is "sell the exact number of farms".
3. Order, no new search forks for the ranking: the singles already forked this think (cash stage and the waiting
   forks, `react.py:686-694`) sorted by lives lost, then by `rank`. Bundle k = the purchases of the first k
   singles merged (per tower in path order), k = 1 .. `BUNDLE_N` (new `Params` field, 4); a k `_paid` cannot pay
   is skipped. Fork each; when it does not hold and Tower Boost is ready, fork it with the boost appended. Stop at
   the first k that holds (without boost before with). At most 2 x `BUNDLE_N` forks, under the stage's `late()` /
   `turn()` memo key (`react.py:590-603`) for the live deadline (`defend_s` 1.0 s, `player.py:1061`).
4. A bundle's fork must land its panel actions one after another: `run` puts every `ours` at `t0 + delay(a)`
   (`react.py:213-214`), all at tick 50. Pass them as `issued` with cumulative `delay` (`react.py:216-217`) and
   read refusals by action (`x.action in acts`, as `_answer` does at `react.py:1211-1213`) instead of
   `res[:len(ours)]` (`:616-617`).
5. Player: `_think_at` after an answer is `max(delay) + 6` (`player.py:919`) and a pending action's landing tick
   is `issue tick + delay` (`player.py:865`); both must use the cumulative delay of the bundle, or the next think
   forks the bundle's later steps too early.
None holds: `defend` returns a marker (a row with state "no bundle holds") and its best line as today.

Desperation race, what `kill` needs (`react.py:984-1153`):
- Today it is called only when our side holds with one row and nothing is pending (`player.py:908-909`), live on a
  thread with a re-check a think later (`_kill_live`, `player.py:945-969`). A `race: bool` argument, called inline
  from `_think` (also when `kill_job` is set) when the best line `defend` forked is dead (`plan.dead` of its rank).
- In race mode: `wait=False` and an empty `seen` (no `_open` gating, no later start); candidates as `_top`
  (`react.py:828-836`) with `need` = his lives (no `KILL_MARGIN`); funding levels as `funds` (`:800-812`: cash,
  farms sold, every tower sold); the test is `first` alone (`:1087-1096`) with `won = hurt >= need and lost <
  lives` (no `DEFEND_MARGIN`): `_race` (`:874-895`) forks the real position, so the rush on our track is in it.
  Of the candidates that win, the one whose race fork ends soonest (`run`'s ticks, returned by `_race`'s `n`).
  None wins: None, and the think plays `defend`'s best line.
- Player: a kill started this way must not be called off by `player.py:888-894` (our side loses all lives: that is
  its premise); one flag set at its start, cleared with the stream.
- Fork cost: per candidate and level one race fork of up to `KILL_LAG + RUSH_TICKS` (4,050 ticks) plus `_counter`'s
  forks once per level; keep the `KILL_FORKS` 12 cap (`react.py:1105-1109`).

## 4. Gaps, smallest first

1. `react.PANEL_KINDS` lacks `SetTargeting` (`react.py:33`).
2. `PlanPlayer._key` does not see targeting or ability readiness (`player.py:449-464`).
3. No ability answer and no targeting action in `react.answers` (3b).
4. No retention term in `defend`'s `rank`; three `Params` fields (3a).
5. `rushes` / `_threats` cannot look a round ahead; `reserve` passes `until=0` and returns only dollars (3c).
6. `_late` / `LATE_SET` still in the dispatch (`player.py:388-392`, `:730-752`; `plan.py:58-61`).
7. No chain-to-core answer, no `_paid`, no bundle stage; bundle forks land all actions at once; the player's
   pending landing ticks and next-think tick assume one action (3d).
8. `kill` has no race mode and is unreachable while our side does not hold; the call-off rule would cancel it.

Engine changes: none. `UseAbility` and `SetTargeting` are applied by both engines; every change above is in
`decision_core/`. No file under `engine/`, `cpp/`, `fast/` or `match/` needs to change, so no engine checks.
`live/` needs no change for the build; its two paths are unproven (below).

## 5. Decisions for the coordinator before Task 3.2

- 3a: LivesPenalty and BoostPenalty as order levels, not dollars (project rule). The goldenPlan formula writes them
  as subtracted terms.
- 3c: `promote` buys an upgrade before a rush is on the track. `CLAUDE.md` says "it buys nothing against a rush that
  is not on the track"; `LATE_SET` already breaks that and this replaces it. Owner's word needed on which stands.
- 3a: the core tier table names tower types. It is the plan's own list; stated as a `Params` field.

## 6. Not verified

- Live `UseAbility`: never clicked with an `ok` result; which tower fires when two of a type are ready.
- Live `SetTargeting` with an ability bar on the screen (the `PrevTargetMode` branch) on the bot's own Chipper.
- Phoenix and Supa-Vac values in a game (`SIM_CHECK_PHASE1.md` section 4, open).
- Fork wall time: not measured here (no runs); whether 2 x `BUNDLE_N` forks and the second `_counter` set fit the
  live 1.0 s is unknown.
- How the headless harness lands a multi-action answer (same tick or one after another): not read.
- The sale rate and the field holding a tower's cumulative cost (`engine/towers.py sell_value`): not read.
- Whether any bundle within 16,936 holds three BFB groups on in_ruins (`P2_TWO_STRIKE_ANALYSIS.md:177`): not forked.
