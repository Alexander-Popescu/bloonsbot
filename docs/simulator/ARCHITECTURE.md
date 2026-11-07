# bloonsim architecture

Status: wave 1 (architecture + skeleton), 2026-10-09. It is aligned with `docs/simulator/engine_semantics.md` ("ES"), the static reverse engineering of the 6.24 engine. Wave 2 implements it; see `WORK_BREAKDOWN.md`.

`bloonsim` is a deterministic simulator of **Bloons TD Battles 1, Steam/macOS v6.24, Assault mode, Boosts Only arena rules**. It has three users:
1. **Headless matches** (bot vs scripted AI, bot vs bot), run as fast as the CPU allows.
2. **A pygame desktop window** where the user plays against the bot, drawn with the game's own art.
3. **The bot's analyzers** (`docs/strategy/01_architecture.md` components 4a/4b/4c, 7, 8). They clone a game state and run hundreds of short what-if simulations in parallel.

It plays the role of the "L2 full sim" in `docs/strategy/01_architecture.md`. The L0/L1 approximations belong to the bot and are calibrated against bloonsim.

## 0. Sources and precedence

1. **`docs/simulator/engine_semantics.md`** (ES): engine runtime behaviour read from the binary. It wins wherever it conflicts with research.
2. **`game_data/`**: every number. It is loaded, never copied into code.
3. **`research/`**: data meaning, formulas, and cross-checks.

What is still open has exactly two homes:
- `bloonsim/unknowns.py` (`UnknownsConfig`): every behaviour that ES or research lists as UNKNOWN or INFERRED-and-contested. Each is a named knob with a documented fallback, and a strict mode raises instead of falling back.
- `bloonsim/constants.py`, `PROVISIONAL`: constants with a value that still needs a dynamic (lldb) confirmation.

No module may hard-code a game number that the data contains, and no module may hide an assumption in code.

---

## 1. Package layout

```
pyproject.toml
bloonsim/
  __init__.py            version, game version
  __main__.py            headless CLI: python -m bloonsim ...                         [WS5]
  constants.py           engine constants from ES (+ PROVISIONAL registry)            [WS0]
  unknowns.py            UnknownsConfig: every UNKNOWN as a named knob               [WS0]
  rng.py                 MINSTD (tower/round), Lehmer 16807, ReSeedTowers, streams    [WS0]
  f32.py                 float32 arithmetic helpers                                   [WS0]
  data/                  read-only game data from game_data/ (no engine logic)        [WS1]
    locate.py jsonc.py rules.py bloons.py sends.py rounds.py towers.py
    upgrades.py          incremental upgrade application (purchase order) -> ResolvedTower
    powers.py maps.py mask.py gamedata.py
  engine/                one player's field (= one engine CGame)
    state.py             SideState, SpawnModifierInstance, RoundSlotState, IdAllocator  [WS0]
    phases.py            Phase enum, PRE/SLOT/POST orders, StepContext, round hooks     [WS0]
    paths.py             RuntimeRoute: distance <-> position                            [WS2]
    bloons.py            BloonTable (SoA, vector order), the BLOONS phase, pops, regrow  [WS2]
    spawning.py          natural waves + sent-wave queue (ROUND_SPAWNING)               [WS2]
    freeplay.py          round 44+ generator                                            [WS2]
    towers.py            TowerState/WeaponState, the TOWERS phase, reseed               [WS3]
    weapons.py           weapon state machine (wind-up / cooldown / idle), firing       [WS3]
    targeting.py         grid, range, target modes, camo, spotting                      [WS3]
    projectiles.py       projectile live tasks: collide, then move                      [WS3]
    damage.py            ApplyDamage, immunity masks                                    [WS3]
    placement.py         can_place: mask + bounds + overlap                             [WS3]
    tasks/__init__.py    fire-time handler + live-task registries, the TASKS phase      [WS3]
    tasks/core.py        Projectile, MultiFire, AreaOfEffect, Damage, ... (+ live aoe/timer) [WS3]
    tasks/special.py     TowerModifier (+ live tower_modifier), Collectable, IncomeChange, ... [WS4]
    tasks/powers.py      power-weapon tasks                                             [WS4]
    status.py            bloon statuses (per-bloon seam used by the BLOONS phase)       [WS4]
    modifiers.py         modifier stack, village auras                                  [WS4]
    abilities.py subtowers.py collectables.py                                           [WS4]
  match/                 two players, two fields, the network model, the API
    config.py state.py actions.py events.py                                             [WS0]
    network.py           cross-client messages with latency                             [WS5]
    rounds.py            round-start timers, round start, per-field completion, host scheduling [WS2]
    economy.py sends.py match.py observation.py snapshot.py scenario.py parallel.py runner.py [WS5]
    powers.py            power trackers, activation, the PROFILE phase                  [WS4]
  players/  base.py idle.py [WS0]  replay.py [WS5]  scripted.py bot_adapter.py [WS7]
  maps_ai/  spots.py (legal grids + path coverage, .npz cache) layout.py (greedy build-order layout)
            book.py + book.json (opening book, 66 maps x 2 sides, used by ScriptedPlayer) [MAPS]
  ui/       assets.py render.py catalog.py overlay.py table.py (pygame imported lazily; the app: archive/pygame_app/) [WS6]
tests/
  conftest.py test_smoke.py [WS0];  data/ engine/ match/ players/ ui/ [owners];  conformance/ [WS8]
```

## 2. Ownership and boundaries

- **One owner per file.** The `[WSn]` tag in each file's docstring names it. Only the owner edits a file. Others propose patches in their PR description.
- **WS0 files are contracts.** These are `constants.py`, `unknowns.py`, `rng.py`, `f32.py`, `engine/state.py`, `engine/phases.py`, `match/config.py`, `match/state.py`, `match/actions.py`, `match/events.py`, the types in `match/observation.py`, `players/base.py` and `players/idle.py`. Wave 2 may only **append** to them (new fields with defaults, enum members, constants), tagging each addition `# [WSn]`.
- **Entity types live with their owner.**
  - `BloonTable` is in `engine/bloons.py` (WS2).
  - `TowerState`/`WeaponState` are in `engine/towers.py` and `ProjectileState` in `engine/projectiles.py` (WS3).
  - `StatusInstance`, `ModifierInstance` and `CollectableState`/`BankState` are WS4's.
  - The fields already declared are the public contract.
- **Seams.** Cross-workstream calls go through functions that ship with working wave-1 defaults for the trivial case (`WORK_BREAKDOWN.md` §3). Each workstream can therefore test before its dependencies land.
- **Layering.** `data` ← `engine` ← `match` ← `players` ← `ui`. Lower layers import upper layers only under `TYPE_CHECKING`. Phase functions and hooks are bound by dotted path.

## 3. Core data types

All runtime state is plain data: dataclasses with `slots=True`, numpy arrays, lists, and dicts keyed by integer id. It holds no `GameData`, callables, generators or pygame objects. Derived caches, such as the spatial grid, live in `StepContext.scratch`.

| Type | Module | Holds |
|---|---|---|
| `GameData` | `data/gamedata.py` | Everything loaded from `game_data/`, read-only, one per process. `RulesInfo`, bloons, sends, rounds, towers/upgrades/weapons (`TaskSpec` trees), powers, lazily loaded maps, memoized `ResolvedTower` per `(tower, purchase sequence)`, and a `fingerprint`. |
| `MatchState` | `match/state.py` | `players[2]` (`CGameProfile`: float64 cash/income/clock, float32 timers, lives, power trackers, net-synced view of the opponent), `sides[2]`, `RoundState` (host round timers, round seed, round RNG), in-flight `NetMessage`s, `RngStreams`, `IdAllocator`, pending actions, `EventLog`, result, config. |
| `SideState` | `engine/state.py` | One player's authoritative field (engine `CGame`). `BloonTable` in vector order; towers in placement order; live tasks in insertion order plus `pending_tasks`; spawner (natural waves + sent queue); `SpawnModifierInstance`s; `RoundSlotState`. |
| `TowerState` | `engine/towers.py` | `upgrade_seq` (purchase order), MINSTD `rng_state`, children (aircraft/sub-towers), per-slot `WeaponState` (phase, float32 timer, target), modifiers. |
| `ResolvedTower` | `data/upgrades.py` | The static definition after applying a purchase sequence incrementally. |
| `Action`, `ActionResult` | `match/actions.py` | The one action API (§9). |
| `Observation` | `match/observation.py` | A visibility-filtered deep copy for one player (§10). |
| `NetMessage` | `match/state.py` | A cross-client effect in flight (§5). |

## 4. Game loop (ES §1.1, §2.1–2.4)

### 4.1 Timestep and precision

- **dt** is fixed at **1/60 s as float32 (0.016666668)** (`constants.DT`).
- **Precision:**
  - float32: positions, path distances, speeds, ranges, radii, bloon health, and every timer.
  - float64: cash, income, the match clock.
  - int: pierce, damage after modifiers, lives.
- Scalar game-float arithmetic rounds after every operation (`bloonsim.f32`). Bloon columns are numpy float32. This is required to land on the same tick boundaries as the game. Examples:
  - the first income payout and the round-1 start are both on tick 360;
  - the first boost is ready on tick 901;
  - a 12 s window lasts 721 ticks.
- No module reads a wall clock. Only `match/runner.RealtimePacer` (UI pacing) does. It turns frame time into a number of ticks the way the game does: at most 6 ticks per frame at 1× speed.

### 4.2 One tick

```
PRE  (match level, ctx.slot = None):
  APPLY_ACTIONS        players' stamped actions (sim convention: real input is handled between frames)
  NETWORK              deliver due NetMessages (sends, Bloon Boost, round messages, net ticks)
  ROUND_START_TIMERS   CGameScreen::UpdateRoundStartTimer; may start a round on both fields
for slot in SLOT_ORDER (0 then 1; slot 0 = host, INFERRED):     ctx.slot = slot
  BLOONS               CBloonManager::Process: spawn-modifier upkeep, trash, per bloon in vector order:
                       leak check -> statuses + move (float32 Euler) -> pop if marked / regrow; append children; grid
  TASKS                CWeaponTaskManager::Process: live tasks in insertion order (projectiles collide then move,
                       AoE-with-duration, timers, timed tower modifiers, collectables); new tasks appended after
  TOWERS               placement order: recombine modifiers if dirty; per weapon: FindTarget, state machine, Fire
  ROUND_SPAWNING       CRound, natural waves, head of the sent queue (new bloons don't move this tick)
  AIRCRAFT             aircraft weapons, then motion
  CLEAN_TARGETS        drop dead tasks / stale targets
  PROFILE              power trackers Update(dt), match clock, global power lock
  ROUND_END_CHECK      this field's round completion -> ROUND_END_HOOKS for this field -> host scheduling
  INCOME               CPlayerGameController::FixedProcess (income timer, payout)
POST:
  END_CHECK            game_over players -> MatchResult
```

Consequences that implementations must keep (ES §2.2):
- Damage in tick N only marks a bloon. The pop and its children happen in tick N+1's BLOONS phase, after the bloon moved once more, and the bloon can still leak then.
- Children don't move in their first tick, but can be hit.
- A projectile first collides one tick after it is fired, with a zero-length sweep at its spawn point.
- Towers target after bloons moved and before new bloons spawn.

### 4.3 Rounds (ES §2.4; corrects `research/economy_and_rules.md` §6)

- **Round 1** starts `InitialRoundDelay` = 6 s after the match starts, on tick 360.
- **Start of round r** happens on both fields. The host:
  - reseeds every tower (`rng.tower_reseed_states`);
  - seeds both round factories with the round seed (freeplay);
  - adds the fail-safe timer `window(r) + 10 + r`.
- **A field completes its round** when all of these hold:
  - its natural waves have finished spawning;
  - **every top-level natural bloon has been popped or has leaked** (`PauseBetweenRounds` true; sent bloons and children never count);
  - the game is not over.

  The bank and other `FiresOnRoundEnd` effects run then, **per field**.
- **Next round:** `start(r+1) = min(hostDone + 4.5, guestMsgArrival + 4.0, hostDone + 2.0 if the guest was already done, fail-safe)`. All timers are float32 accumulators.

## 5. Two players, two fields, network model (ES §1.3)

The real game is **not lockstep**:
- Each client simulates its own field authoritatively plus a *mirror* of the opponent's.
- The opponent's commands apply when they arrive, with no tick stamp.
- The mirror's cash and income are overwritten from the opponent's 2 s net tick, and its lives come from lives events.

The sim models this as follows:
- **Both authoritative fields live in one `MatchState`.** `players[i]` owns `sides[i]` (engine slot i). Each field is simulated exactly as its owner's client would.
- **Every cross-field effect is a `NetMessage`.** It is delivered `UnknownsConfig.network_latency_s` later (default 0; in all cases at the earliest the next tick):

  | Effect | Message | On arrival |
  |---|---|---|
  | A send | `sent_wave` | enters the receiver's queue. The sender already paid, and its eco applied at purchase. |
  | Bloon Boost | `bloon_boost` | a `SpawnModifierInstance` on the receiver's field; its 12 s window starts on arrival. It affects sent bloons that **spawn** inside the window. |
  | Guest round completion | `round_complete` | the host schedules the round timers. |
  | Host round start | `host_start_round` | (same game time when clocks are in sync) |
  | Net tick | `net_tick` (2 s) | updates what each player's mirror knows of the opponent's cash and income. |
- **Mirror divergence and empty-region sync are not simulated.** Observations of the opponent's board read the authoritative field (`UnknownsConfig.observe_opponent_field`).
- The sender's queue-full check uses its mirror (CONFIRMED, ES §8.1): the receiver's queue as it will be when the purchase arrives (queued and in-flight waves still spawning on the arrival tick; `UnknownsConfig.sender_queue_check = "mirror"`). The receiver never refuses a wave, so a real queue can exceed 5.
- **Leaks** cost the field owner the file RBE. Lives ≤ 0 sets `game_over`, and END_CHECK produces the result.
- **Coordinates are side-local** (240×320 mask px). Only the UI maps them to the screen. The `.map` side of player 0 is `UnknownsConfig.player0_side`.
- **Host:** `UnknownsConfig.host_slot` (INFERRED 0). It decides round scheduling and the order of the tower reseed.

## 6. Determinism and RNG

**Engine RNG (ES §7, CONFIRMED), reproduced exactly:**
- **Per-tower MINSTD** (`TowerState.rng_state`, ×48271 mod 2³¹−1), copied to sub-objects.
  - Uses: projectile spread, MoveToPath/Tornado chance, banana value, Income/MoneyChange tasks, aircraft launch, motion curves, chain visuals, ScreenWipe shuffle, power towers. Cosmetic draws advance it too.
  - **Reseeded at every round start** in global tower order (slot 0's towers, then slot 1's): Lehmer-16807 from 1, one extra step per sub-object.
  - Buying an upgrade advances it one step.
- **RandomFire:** a Lehmer-16807 RNG seeded from the tower RNG.
- **Round RNG:** MINSTD seeded from the host's round seed, identical on both fields.

**Non-reproducible engine inputs** come from named, seeded `rng.Stream`s and are flagged by knobs:
- the `clock()` seed of towers placed mid-round (`new_tower_seed`);
- libc `rand()` jitter (`libc_rand_source`);
- the host's round-seed origin (`round_seed_source`);
- the track-power seed (`track_power_seed`).

Within one round, a mid-round tower's random draws therefore cannot match the real game bit for bit. They become exact again from the next round start.

**Rules:**
1. No `random`, `numpy.random` global state, `time`, `uuid` or Python `hash()`.
2. **Container orders follow the engine** (ES §10):
   - bloons: vector order = creation order (ids ascending; no slot reuse; stable compaction);
   - tasks: insertion order;
   - towers: placement order;
   - statuses: ascending bit;
   - modifiers: level, then insertion id.

   Never iterate a set.
3. Ids come from `MatchState.ids`, so a clone allocates the same ids.
4. **Action log.** `(tick, player, seq, action)` plus `MatchConfig` reproduces a match (`players/replay.py`). UI input is stamped the same way.
5. **Unknown and unimplemented behaviour is visible.** `StepContext.report_unknown` and `report_unimplemented` emit one event per knob or type per match, and raise in strict mode.

## 7. Clone, snapshot and parallel what-ifs

- **`snapshot.clone_state`:** the reference implementation is a pickle round trip. A hand-written fast clone must pass the same test: equal digests, and equal digests after stepping both copies identically.
- **`state_digest`:** sha256 over a canonical walk of the state. Floats are hashed via `float.hex`, arrays as dtype + shape + bytes, sets sorted.
- **`Match.fork()`** clones the state and shares the `GameData`.
- **`scenario.Scenario` → `build_state()`:**
  - inputs: map, round, time into the round, both players' cash/income/lives, towers with **purchase sequences**, power uses/elapsed, queued sends, optional bloons;
  - the bot uses it to turn its World Model, including bounds on the opponent's cash, into a simulatable state.
- **`parallel.run_what_ifs`:**
  - a process pool whose worker initializer loads `GameData` once;
  - jobs are pickled states plus scripted actions plus a horizon;
  - it returns compact results, in job order.
- **Performance targets** (measured by WS5/WS8; not gating until the engine exists):
  - clone of a round-30 state < 2 ms;
  - early rounds ≥ 1000× real time headless;
  - bloon movement and range queries vectorized over float32 numpy columns.

  Collision follows the engine's 24×16 grid scan order, so projectile-heavy late rounds will be the hot spot to profile.

## 8. Upgrades (ES §6.1)

- Upgrades are applied **incrementally at purchase, in purchase order** (`CTowerFactory::ApplyUpgrade`). A tower therefore carries `upgrade_seq`, and `GameData.resolved(type, upgrade_seq)` memoizes per sequence by building on its memoized prefix.
- The research rebuild model stays only as `data.upgrades.rebuild_model`, to diff against. Every combo where the two disagree is reported. Wiki-derived numbers built on the rebuild model, such as Ring of Fire 0.202 s, must be re-checked against the incremental result.
- A swapped-in weapon is a new idle weapon, while in-place edits keep the timer (INFERRED; `UnknownsConfig.weapon_on_swap`).
- Combos are legal per the sprite `UpgradeLevels` (21 per tower).

## 9. Player protocol and actions

```python
class Player(Protocol):
    name: str
    def reset(self, info: MatchInfo) -> None: ...
    def act(self, obs: Observation) -> Sequence[Action]: ...
```

- The runner calls `act` every `decision_period_ticks`. The actions are stamped for `obs.tick + reaction_delay_ticks` and applied at APPLY_ACTIONS of that tick. Results come back in the next observation.
- Human UI (`ui/human.py`), the bot (`players/bot_adapter.py`) and scripted AIs all emit the same actions:
  - `PlaceTower`, `UpgradeTower`, `SellTower`;
  - `SetTargeting`, `SetAimPoint`, `UseAbility`, `TowerCommand`;
  - `SendBloons`, `ActivatePower`;
  - `CollectAt`, `WithdrawBank`.
- The match validates everything: cash, mask/overlap, loadout, legal combo, unlock round, queue, power readiness. Bananas must be collected with `CollectAt`; `UnknownsConfig.assist_auto_collect` is a non-faithful convenience.

## 10. Observation API (only what a real player can see)

`build_observation` returns a frozen deep copy.
- **Always visible:** the observer's own state (cash, income, lives, own towers with readiness, own powers, own pickups, own action results); round, time, next income tick; send menu prices and unlocks; bloons on the observer's own track.
- **Gated by `VisibilityConfig`:** the opponent's items. Each field is `EXACT`, `HIDDEN` or `NET_SYNCED` (the value as of the last 2 s net tick, which is what the real client's mirror holds).

| Field | Default | Status |
|---|---|---|
| `opponent_cash`, `opponent_income` | HIDDEN | the client holds them (`NET_SYNCED`, ES §1.3); whether the HUD shows them is UNKNOWN |
| `opponent_lives` | HIDDEN | the client receives them (lives event 9); display UNKNOWN |
| `opponent_towers`, `opponent_bloons` | EXACT | both fields are drawn (the mirror); verify |
| `opponent_tower_targeting`, `opponent_send_queue`, `opponent_power_state`, `opponent_collectables` | HIDDEN | UNKNOWN |
| `opponent_power_activations` | EXACT | banners with left/right positions (`powers.md` §9) |
| `opponent_loadout` | HIDDEN | `LobbyRules.ShouldShowOpponentsTowers` false (meaning inferred) |
| `bloon_health` | HIDDEN | the game shows damage-state sprites only (visual, ES §3.6) |

The UI renders the human's Observation. Its debug overlay of the full state is an explicit opt-in.

## 11. Headless and rendered modes

- **Headless:** `runner.run_headless` steps ticks back to back, without pygame. It serves training, tests and the CLI.
- **Rendered (archived):** the WS6 pygame app (`ui/app.py`, `botgame.py`, `human.py`, `replay.py`, `dev.py`, `hud.py`, `python -m bloonsim.ui`) and its tests are archived in `archive/pygame_app/` (last run at bbeff39a; `archive/README.md`).
  `ui/` keeps `catalog.py`, `overlay.py`, `table.py`, `render.py` and `assets.py`, which the live bot and `screen/layout.py` import.
- **Art:** `game_data` has only the sprite definitions (JSON). WS6 extracts the textures read-only with `tools/extract_jet.py` into the git-ignored `assets_local/`, and falls back to vector shapes until then. The atlas format is UNKNOWN until inspected.

## 12. Boosts Only power rules (ES §9; data)

Layering: `Default.mode` → `Difficulty/Medium.mode` → `Modes/Assault.mode` → `Modes/FreePowerups.mode` → `Modes/BoostsOnly.mode`.

| Rule | Value | Source |
|---|---|---|
| Loadout | forced `TowerPower_Boost`, `BloonPower_Boost`, `TrackPower_RedHotSpikes` | `BoostsOnly.mode` |
| Uses | `Count` = 3 each (`*Limit` keys in Assault.mode are never read) | data, ES §9.1 |
| Energy / global cooldown | 0 / 0 | `FreePowerups.mode` / `BoostsOnly.mode` |
| Cooldown | `max(MaxCooldown − Σ reducers, MinCooldown)` = **30 s**. `PowerCooldownMultiplier` is **never read** | ES §9.1 |
| Initial charge | elapsed = MaxCooldown × 0.5 (boosts ready on tick 901). RHS ready at once | ES §9.1 |
| Tower Boost | 12 s timed modifier (live task, real time). Cooldown and FireDelay ×0.55556 on the caster's towers existing at cast, plus their children (aircraft: `UnknownsConfig.boosts_affect_aircraft`). Running cooldowns shorten at once. Projectiles in flight keep their snapshot; abilities are unaffected. It stacks multiplicatively. | ES §9.2 |
| Bloon Boost | Arrives at the opponent's field after the latency. Sent bloons that spawn while the modifier is alive get a ×1.2 speed status lasting the window's remaining time. Children re-copy it at full original duration (INFERRED). | ES §9.3 |
| Red Hot Spikes | Placed on path pixels (radius check: `UnknownsConfig.track_power_uses_placement_radius`). 20-pierce Plasma, **Continual** collision (a bloon is hit every tick, 1 pierce each), **never expires**. LimitedAmount and the spread seed are knobs. | ES §9.4 |

Powers run from their `.power` + weapon data through the task registries. Nothing in the engine is specific to Boosts Only, and other powers report `UNIMPLEMENTED` until they are implemented.

## 13. Data-layer contract (a game update needs no code change)

1. `load_game_data(root=None, mode="Assault", ruleset="FreePowerups_BoostsOnly")`:
   - locates `game_data/Assets/JSON` (env `BLOONSIM_GAME_DATA`, or by walking up from the package, which works from worktrees);
   - parses it leniently;
   - memoizes the result per process.
2. All numbers come from the files. Lists come from `CacheList.json` where the game uses one.
3. The only engine-side numbers are ES-confirmed engine constants in `constants.py`, each cited.
4. **Raw is kept.** Every def keeps its `raw`, and `TaskSpec.params` keeps every field. Unknown task types or live kinds report `UNIMPLEMENTED` and never crash. The conformance report lists what is new after a data update.
5. Upgrades are resolved incrementally (§8). Rules are merged per key, except that `RoundFiles` appends.
6. `GameData` is read-only (WS8 checks digests before and after a match) and is never stored in a state. `GameData.fingerprint` versions caches, goldens and replays.

## 14. Discrepancies and corrections

1. **`SpeedModifier`:** 0.05 merged from `Medium.mode` vs 0 in several research files. ES confirms the formula (`BaseSpeed × (SpeedMultiplier + max(1, 1+(r−31)·0.2) × SpeedModifier)`) and calls the value a data question. The data layer reports the merged value and its source. Timing tests read it, and the literal check is `pending`.
2. **`TargetRound`:** 75 in `Default.mode`, 43 in `Medium.mode`; merged 43. It gates the Freeplay status (Ceramic HP 38, single child) for rounds > 43.
3. **Corrections from ES:**
   - round flow (§4.3);
   - upgrades are incremental (§8);
   - FiresWeaponsInSequence: non-sequenced slots never fire;
   - sends: no time multipliers, first bloon at 2×Interval;
   - `PowerCooldownMultiplier` unused;
   - RHS persist;
   - sent-MOAB children full HP;
   - the attack interval is rounded up to whole ticks per phase (Dart 0/0 = 58 ticks = 0.967 s);
   - pierce is spent even on immune hits, and Lead/frozen bounce sets pierce to 0.

## 15. Open items (all knobs or PROVISIONAL constants)

- ES UNKNOWN list:
  - child spacing per type (`child_spacing_px`);
  - Euclidean path lengths;
  - `CanTargetUnderground` flags;
  - `PercentageChance` for other statuses;
  - ReturnToSender/MoveToTouch and aircraft motion;
  - aircraft and Tower Boost;
  - farm placed between rounds;
  - grid cell size (PROVISIONAL);
  - fail-safe window;
  - the profile +0x240 timer;
  - RHS LimitedAmount/radius/seed;
  - exact first-boost tick;
  - host slot;
  - Bloon Boost child inheritance.
- Research UNKNOWNs:
  - opponent visibility in the HUD;
  - local `.map` side;
  - bank order and cumulative income;
  - sell value basis;
  - camo/regrow unlock offset;
  - natural spawn node without a pattern;
  - link underground bit;
  - lottery tower.
