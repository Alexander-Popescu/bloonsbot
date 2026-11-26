# Engine runtime semantics: Bloons TD Battles 1 (Steam/macOS 6.24)

This document covers what the simulator must reproduce that is **not** in the JSON data: the runtime behaviour of the engine. Everything here comes from static analysis of
`BTDB-Steam.app/Contents/MacOS/BTDB-Steam` (x86_64, unsigned, C++ symbols), using `nm`/`otool`/`objdump` read-only. The game was not run.
Scope: **Assault mode, Boosts Only arena**. Data-side facts (stats, rules, rounds, maps) are in `research/`. This file only adds or corrects engine behaviour.

Conventions:
- Addresses are unslid file VAs, with function names from the symbol table.
- `X+0xNN` is a field offset inside an object.
- Each claim is tagged:
  - **CONFIRMED**: read in the disassembly.
  - **INFERRED**: deduced, with the reasoning given.
  - **UNKNOWN**: not determined.
- The helper scripts and raw dumps are in the session scratchpad (`eng/dis.py`, `eng/gd.py`, `eng/vt.py`, `eng/out/*.txt`). They are not part of the repo.

## Summary for the simulator (read this first)

| Topic | Rule | Tag |
|---|---|---|
| Timestep | Fixed **dt = 1/60 s (0.016666668f)**. Up to 6 ticks per rendered frame; excess time is dropped. No fast-forward in multiplayer. | CONFIRMED |
| Network | **No lockstep.** Each client runs its own field authoritatively and a mirror of the opponent's. Commands (builds, sends, powers…) are applied when they arrive, with no tick stamp. Cash, income and lives of the mirror are overwritten from network messages. | CONFIRMED |
| Tick order per player | bloons (leak → move → pop) → projectiles/tasks → towers (target, then cooldown/fire) → round spawning → aircraft → clean-up → power timers → round-end check; then that player's income timer. Slot 0 runs fully before slot 1. | CONFIRMED |
| Pops | Damage only marks a bloon popped. The pop (and its children) resolves at the start of the **next** tick, after the bloon moved once more. | CONFIRMED |
| Children | `n` children spaced `s = min(half sprite width, 20)` along the path, centred on the parent: `d − floor(n/2)·s + i·s`. Small bloons: `s = Scale²·15` (Red 9.6 … Pink/Rainbow/Ceramic 15); MOAB-class 20. They inherit the parent's hit memory, so a pierce-once projectile never hits a descendant of a bloon it already hit. | CONFIRMED ([RE-BLOONS] values) |
| Overkill | Discarded unless MultiLayerDamage (every child takes the full overflow) or RBEDamage (pool = overflow; each child in order takes the pool, a popped child removes its TrueRBE from it). No children when the overflow reaches `TrueRBE − maxHealth` of the parent. Dead children pop in the same tick, breadth-first. | CONFIRMED |
| Weapon timing | State machine: wind-up (FireDelay) → fire → cooldown (Cooldown) → retry. The timer resets to 0 on every transition, so overshoot is lost. Interval in ticks = `max(1,⌈CD'/dt⌉) + max(1,⌈FD'/dt⌉)`, from a float accumulator. No banked shot while idle. | CONFIRMED |
| Units | World units = map/mask units = logical sprite units. Weapon `TargetRange`, AoE/DamageSpread/RandomFire/TowerModifier `Range`, projectile movement speeds and cut-offs, `TurnSpeed` and bloon `HitAddon` are multiplied by **0.625** when the game reads the JSON; everything else (bloon speed and radius, projectile radius, placement, aircraft speed/radius, sprite sizes, literals) is not (§1.5). | CONFIRMED [merge] |
| Targeting | Re-targets every tick. Range test `d² ≤ (range + HitAddon)²` against the bloon centre (HitAddon file values MOAB 45, BFB/ZOMG 65, else 0; ×0.625 in world units, §1.5). First = least remaining path distance (ties → higher RBE). Strong = highest **file** RBE (ties → closer to exit). | CONFIRMED |
| Collision | Circle–circle `d² ≤ (rProj + rBloon)²`, else a swept segment (previous position → current) against the bloon circle. Collision is tested **before** the projectile moves each tick. Every hit costs 1 pierce, even if immune. | CONFIRMED |
| Statuses | One per type per bloon, no stacking. Different types multiply speed. ZOMG never below 50 % speed. Freeze adds Piercing immunity. | CONFIRMED |
| Regrow | Every 3.0 s (half rate when glued; paused while frozen) the bloon grows back one step of its **own type history** (the type it popped from), never above the spawned type; the timer also runs at the spawned type. Regrown bloon at full health, timer 0; its statuses lose a layer and are copied with GetCopy, as on a pop (§3.5). | CONFIRMED |
| Round flow | A round "completes" for a player when its natural waves finished spawning **and** every natural (non-child) bloon is gone (`PauseBetweenRounds` true). The host starts the next round at the earliest of: host-complete + 4.5 s, guest-complete + 4.0 s, both-complete + 2.0 s (when the host finishes last), or the fail-safe start + spawnWindow + 10 + roundIndex s. Round 1 starts `InitialRoundDelay` = 6 s after game start. | CONFIRMED (corrects `research/economy_and_rules.md` §6) |
| Sends | FIFO, at most 5 queued; one wave at a time; bloon k spawns at (k+1)·Interval after the wave becomes head; no spawn-time multipliers. They reach the receiver's authoritative game one network latency after purchase. | CONFIRMED |
| Powers (Boosts Only) | Cooldown = raw `MaxCooldown` (30 s); `PowerCooldownMultiplier` is never read. Boosts start half charged (usable at 15 s). No global cooldown, no energy cost, 3 uses each. Tower Boost: CD and FireDelay ×0.55556 for 12 s on towers that exist at cast, effective on running cooldowns at once. Bloon Boost: ×1.2 speed status on sent bloons that *spawn* in the 12 s window, lasting only the window time left. Red Hot Spikes: 20 Continual-collision pierce, never expire. | CONFIRMED |
| RNG | Per-tower MINSTD (`x·48271 mod 2³¹−1`). Every tower is reseeded at every round start from a fixed sequence (Lehmer 16807 from 1, in tower-list order). New towers are seeded from `clock()` until then. Freeplay rounds use a host-sent seed shared by both players; it is the same value every round (`clock()` at app start). | CONFIRMED |
| Precision | float32 for positions, distances, health, all timers. float64 for cash, income, match clock. Integer pierce and damage (truncated after each modifier). | CONFIRMED |

---

## 0. Enumerations used throughout (CONFIRMED)

All of these are bit flags `1 << index`, with the index taken from static string tables.

| Enum | Values | Source |
|---|---|---|
| Bloon type (`SBloonInfo+0x30`) | TestBloon 0x1, Red 0x2, Blue 0x4, Green 0x8, Yellow 0x10, Pink 0x20, Black 0x40, White 0x80, Lead 0x100, Zebra 0x200, Rainbow 0x400, Ceramic 0x800, MOAB 0x1000, BFB 0x2000, ZOMG 0x4000 | `CBloonFactory::CBloonFactory` @0x100084cac (name list 0x100084d8b–0x100084ec4) |
| Status effect | Ice 0x1, Glue 0x2, GlueOnTrack 0x4, Napalm 0x8, MoveToPath 0x10, TempestTornado 0x20, Stun 0x40, CrippleMOAB 0x80, ViralFrost 0x100, IceShards 0x200, Regen 0x400, Camo 0x800, MultiLayerDamage 0x1000, Permafrost 0x2000, Slow 0x4000, Sabotage 0x8000, SignalFlare 0x10000, AbsoluteZero 0x20000, AbsoluteZeroPermafrost 0x40000, Foam 0x80000, BloonSpeedBoost 0x100000, BloonSpeedBoostEffect 0x200000, Freeplay 0x400000, ShredBloon 0x800000, MoveOnCurve 0x1000000, DazeEffect 0x2000000, VacStatus 0x4000000, BloonChipperSuck 0x8000000, DamageOverTime 0x10000000, Misdirection 0x20000000, DiminishingReturns 0x40000000, RBEDamage 0x80000000, HoldBloon 1<<32, DamageMultiplier 1<<33, MOABSlow 1<<34, MOABSpeedBoostEffect 1<<35, MOABHealthBoostEffect 1<<36, StrongGlueTop 1<<37, StrongGlueBottom 1<<38 | `LoadCategory(1, …, 40)` @0x100085301; cross-checked against `CRegenStatusEffect::GetType` @0x1001eab96 (0x400) and `CFreeplayStatusEffect::GetType` @0x1001c779c (0x400000) |
| Damage type (task+0x1d8; bloon immunity mask `CBloon+0x2a0`) | Piercing 0x1, Fire 0x2, Explosive 0x4, Plasma 0x8, Juggernaut 0x10, MOABMauler 0x20, Ice 0x40, IceViral 0x80, Foam 0x100; 0 = typeless (DoT ticks; bypasses every immunity) | weapon-factory static init 0x1000bea84–0x1000bede3; `CBloon::ApplyDamage` @0x100173696 |
| Targeting mode | First 0x1, Last 0x2, Close 0x4, Strong 0x8, AnyInRange 0x10, Any 0x20, ManualActive 0x40, ManualPassive 0x80, Arc 0x100, None 0x200, Submerged 0x400 | `CTowerFactory::CTowerFactory` @0x100036a92–0x100036c68 |
| Projectile CollisionType | Once 1, Continual 2, None 4 | `CBloonManager::HandleCollision(CBloon*,…)` 0x10010c8f5/0x10010ca1c |

Bloon type info (`SBloonInfo`, parsed by `CBloonFactory::Create` @0x100082870): +0x34 RBE (int), +0x38 Radius (default `Scale × 13`), +0x3c HitAddon (default 0), +0x40 BaseSpeed, +0x44 SpeedMultiplier (default 1.0), +0x48 CanGoUnderground (default **true**), +0xb0 InitialHealth. This confirms the earlier inference in `research/bloons.md` that +0x40/+0x44 are BaseSpeed/SpeedMultiplier.

---

## 1. Main loop, timestep, game speed, network model

### 1.1 Fixed timestep (CONFIRMED)

`CGameScreen::Process(SGameTime const&)` @0x1004ce6fe is the per-frame entry point for a match. It runs a fixed-step accumulator loop:

| Field | Meaning | Value |
|---|---|---|
| `CGameScreen+0x1120` (float) | step length | **1/60 s = 0.016666668f** (written once in `CGameScreen::CGameScreen` @0x1004bffd0 from the constant @0x100b21bd0 = {0.0166667, 0, 1, 1}; no other writer) |
| `+0x1124` (float) | accumulator | 0 |
| `+0x1128` (float) | simulation-speed multiplier | 1.0; written only by `CGameScreen::HandleEvent(CChangeSimulationSpeedEvent*)` @0x1004db02c, and only when `+0x1070 == -1` (spectator) |
| `+0x112c` (float) | network "process multiplier" | 1.0; written by `CGameScreen::HandleGameNetTick` @0x1004dc335 (time sync, §1.4) and `SetProcessMultiplier` @0x1004ceb00 |

Each frame (0x1004ce7da–0x1004ce90d):
1. `acc += frameDt × speedMul × processMul` (float).
2. `acc = min(acc, 6 × step)` (constant 6.0 @0x100b112d0). This allows **at most 6 ticks per frame**; frame time beyond 0.1 s is dropped, so a slow machine runs slower than real time.
3. `while acc ≥ step`: copy the frame's `SGameTime` with `dt = step`, then:
   1. `CGameScreen::UpdateRoundStartTimer(step)` @0x1004cc506 (round-start timers, §2.4);
   2. for player slot 0, then slot 1: `CGame::Process(step)` @0x100213f60 on `CGameScreen+0x1040[i]`, then that slot's controller `+0x1060[i]`, vtable +0x18 = `FixedProcess(step)` (income, §2.3; slot verified in `CPlayerGameController`'s vtable);
   3. `CGameScreen::ProcessSuddenDeath()`;
   4. `acc −= step`.
4. If the remainder is `< 0.001` (0x100b165c8), it is set to 0.

Frame time comes from `CApp::StartFrame` @0x10074833e: `min(now − last, CApp+0x110)`. `CApp+0x110` is DBL_MAX (`CApp::CApp` @0x1007480dd), so the 6-tick clamp is the only cap.

**Consequence:** every gameplay timer advances in exact steps of 0.016666668f. Weapon cooldowns, statuses, wave spawns, income and power timers all resolve on tick boundaries.

### 1.2 Game speed / fast-forward (CONFIRMED code path; INFERRED purpose)

- **No fast-forward in a live match.** The speed multiplier `+0x1128` changes only through `CChangeSimulationSpeedEvent`, and that handler does nothing unless the screen is in spectator mode (`+0x1070 == -1`). `CGameScreen::Process` uses the same `+0x1070 == -1` test to branch to `ProcessSpectating` @0x1004cb506. INFERRED: it is the replay/spectator speed control.
- **Only multiplier active in a match:** `+0x112c`. It drops below 1 only when this client's clock runs ahead of the opponent's (§1.4).

### 1.3 Two simulations per client, no lockstep (CONFIRMED)

`CGameScreen::Init` @0x1004c41a2 creates one `CGame` per player slot (0x1004c4985–0x1004c4a4e):

| Slot | `eSimulationType` | Role |
|---|---|---|
| Local player (`CGameScreen+0x1070`) | 0 | Authoritative simulation of your own field |
| Other slot | 1 | Mirror of the opponent's field |
| Spectator (`+0x1070 == -1`) | 1 for both | Two mirrors |

The type is stored at `CGame+0xe10` and gates authority:
- `CGame::ApplyPlayerDamage` @0x100216e76 returns at once for type 1 (0x100216e95), so leaks in the mirror cost no lives. Type 0 subtracts lives and sends network event 9 with the new total (0x1002170c8–0x100217111).
- `CGame::Process` @0x100213f85: only type 0 sends periodic updates:
  - collected-collectable ids every 0.2 s, as event 0x1f;
  - cash and income every 0.5 s, as event 0x42, only when they changed.
- `CGame::HandleEvent(CTowerUpgradedEvent)` @0x100218911: only type 0 advances the tower RNG on upgrade (§7).
- **Sim ([client], session P 2026-10-21):** `MatchConfig.local_slot` runs this split: the local field authoritative, the other a mirror fed by the trace (as a spectator's two mirrors are); the local player's sends enter the opponent mirror's queue in the purchase tick; a guest takes its round timers from the host's messages. `bloonsim/match/client.py`; the "Private match session P" entry in the verified section.

**What crosses the network.** Each player action is sent as one `SNetworkEventData`. The base class serialises only a 4-byte type (`SNetworkEventData::Serialise` @0x10005db94), with **no timestamp and no tick number**. The opponent slot's controller, `CNetworkGameController`, applies each event when it arrives:

| Type | Struct | Handler | Effect on the mirror |
|---|---|---|---|
| 15 | `SOpponentBuiltATower` (type u64; four u32 fields incl. position; upgrade list ≤ 200; flags) | @0x10021c3dc | tower placed immediately, upgrades applied (`CTowerManager::UpgradeTower`) |
| 16 / 17 | sold / upgraded | @0x10021c7e4 / @0x10021c83c | remove / `UpgradeTower` |
| 23 / 65 | target mode / switch hand | @0x10021d0b8 / @0x10021d10c | `SetTargetMode` / `SwitchHand` |
| 24, 26, 27, 28 | flight path, target position, movement position, patrol | @0x10021d16c… | aircraft and manual targets |
| 29 / 30 | ability used / overclock | @0x10021d55e / @0x10021d9fa | `CWeapon::EnterCooldown` plus the effect |
| 31 | collected collectables (ids) | @0x10021dad2 | `CCollectableTask::Collect` |
| 32 / 33 / 49 | Tower Boost / Bloon Boost / Mega Boost activated | @0x10021ea44 / @0x10021eab2 / @0x10021eb1e | `PowerUseTracker::Use` on the mirror's tracker |
| 51 | `SOpponentPlayedAPower` | @0x10021dd18 | `CPowerFactory::FirePowerTasks` + `PowerUseTracker::Use` |
| 9 | lives | @0x10021d242 | sets the opponent's lives |
| 13 / 14 | `SHostStartingARound` / `SOpponentRoundComplete` | `CGameScreen::HandleHostStartingARound` @0x1004dbd36 / `HandleRoundComplete` @0x1004dbe6e | round flow (§2.4) |
| 0x3a | `SOpponentDeclaredEmptyRegions` | `CGame::HandleDeclaredEmptyRegions` @0x100218e9e | desync repair (below) |
| 18 | `SOpponentSentBloonWave` (set id, wave id, …, camo, regen; `Deserialise` @0x10005ab02) | @0x10021dc1c → `CGameScreen::HandleSentBloonWave` @0x1004dcf4e | wave queued on the receiver (§8) |

So each client simulates both fields, but applies the opponent's commands one network latency late, at the next tick boundary. The two copies of a field are therefore not bit-identical. The game corrects them in three ways:
- **Cash and income.** The mirror's values are overwritten from the opponent's `CGameNetTickMessage` every 2.0 s:
  - sender: `CPlayerGameController::Process` @0x100223032 → `NetworkTick` @0x100223066;
  - receiver: `CGameScreen::HandleGameNetTick` → `SetMoney` / `SetIncome` @0x1004dc1d5;
  - the message also carries game time (double), ping, process multiplier and round;
  - between messages, the mirror runs its own income timer (`CNetworkGameController::FixedProcess` @0x10021c32a).
- **Lives** come only from event 9.
- **Empty-region sync.** It runs only once the player has at least `empty_region_sync_min_towers` towers (default 4, `CGame+0xeb4`). The thresholds are server JSON keys `empty_region_sync_enabled/interval/min_towers`, read in `CGame::CGame` @0x1002125c4–0x10021269b.
  - Sender, type-0 game: for each path, sends a 64-bit mask of which of 64 path segments hold non-MOAB bloons (`CGame::ProcessGame` @0x100214509–0x1002146f6, via `CBloonManager::GetBloonsBetweenDistancesSecondsAgo` @0x10010919e).
  - Receiver: every mirror bloon that sat in a segment declared empty, back-projected by `speed × message age`, is flagged removed (bloon `+0x2fc = +0x390 = 1`, 0x100218fd6–0x100218fe7).

**For the training simulator:** simulate your own field exactly. It is deterministic given your own inputs plus the opponent's sends, which arrive one network latency late. There is no shared lockstep state to reproduce.

### 1.4 Clock synchronisation (CONFIRMED)

Player branch of `CGameScreen::HandleGameNetTick` @0x1004dc122 (0x1004dc223–0x1004dc2b2):
- `ahead = myGameTime − (oppPing + myPing) − oppGameTime`, where game time is `CGameProfile+0x28` (double; `CGameProfile::Process` @0x10024aac5 adds dt once the match has started).
- If `ahead > 0.05`: `processMul = max(0.1, 1 − 0.25 × min(ahead, 2)²)`. Otherwise `processMul = 1`.
- The leading client slows down; the lagging client never speeds up. Only the number of ticks per real second changes, never dt, so simulation results do not depend on it.

### 1.5 World units and the 0.625 load-time distance scale (CONFIRMED, [merge])

**World units.** Positions live in one coordinate system: the logical 480×320 layout, a field side being 240×320.
- Path points: `CSparseGraphHelper::JSONToNode` @0x100234ce1 multiplies the `.path` points by `CGlobalVariables+0x2c`.
  The constructor (`CGlobalVariables::CGlobalVariables` @0x100821782) stores +0x24..+0x33 = {7, 0, **1.0**, 1.0}
  (from 0x100b40840) and no code writes +0x2c afterwards: every `CGlobalVariables::Instance()` use was checked, and the
  only stores into the object are the screen size +0/+4 (`OSXRenderLayer::BeginFrame` @0x100804990), +0x30, +0x44
  and +0x48 (`-[NSGLView reshape]` @0x1008b889a). So path points, the placement masks and the sim's map coordinates
  are file units ×1.
- Sprite quantities are logical units: High atlas px × 0.5 (`CTextureManager::GetSpriteScale` table @0x100b463c0;
  `CGlobalVariables::GetDefaultSpriteScale` @0x100821884 reads index +0x3c = 0 → 1.0). Projectile default radius
  (§5.3a), bloon scene bounds (child spacing §3.3, RayIntersect radius §5.6e) are therefore world units already.
- Hard-coded literals (child spacing cap 20, RayIntersect −20/−3, aircraft stand-off 40, patrol `d² < 400`, avoidance
  7000, Overclock tap 65, aircraft global range 1000, MoveToTouch screen centre) are world units.

**The 0.625 data scale.** `JSON_PropertyReader::ReadFromObject<double>` @0x10008b75c reads a number as
`primary × (double)scale_p` (reader +0x28) and `+= adjust × (double)scale_a` (reader +0x24); `Read<float>`
@0x1008066c4 rounds to float32. Both scales are 1.0 (`JSON_PropertyReader::JSON_PropertyReader` 0x1008060b8; each
scaled read is followed by a reset to the pair (1.0, 1.0) @0x100b0da40) except around these reads, where they are 0.625 (`movl $0x3f200000` or the pair
(0.625, 0.625) @0x100b10b10):

| Key | Reader | Address | Scaled |
|---|---|---|---|
| weapon `TargetRange` | `CWeaponFactory::Create` | 0x1000ad3a6 (primary only) | yes |
| WeaponUpgrade `TargetRange` (the `Adjust` delta) | `CWeaponFactory::ApplyUpgrade` | 0x1000bb692 (adjust only; a primary `TargetRange` in a WeaponUpgrade map would not be scaled; no 6.24 data has one) | yes |
| `Range` of DamageSpread / AreaOfEffect / RandomFire | `CWeaponFactory::ReadTask` | 0x1000b1660 / 0x1000b244a / 0x1000b26ed | yes |
| `RangeFromTower` (StatusEffect) | `ReadTask` | 0x1000b3125 | yes |
| `CutOffDistance` (ChainTasks) | `ReadTask` | 0x1000b48af | yes |
| TowerModifier `Range` | `CApplyTowerModifierTask::ReadJSON` | 0x1003984f1 | yes |
| Forward `Speed`, `CutOffDistance` | `CWeaponFactory::ReadMovement` | 0x1000b9eff | yes |
| MoveToTouch `Speed` | `ReadMovement` | 0x1000ba121 | yes |
| GoToTarget `Speed`, `NextTargetRange` | `ReadMovement` | 0x1000ba1b3 | yes |
| Target `Speed`, `CutOffDistance`, `TurnSpeed`, `TargetRange` | `ReadMovement` | 0x1000ba30b | yes (also the angular `TurnSpeed`) |
| MotionCurve `Speed` (not `Curves`) | `ReadMovement` | 0x1000ba6d4 | yes |
| ReturnToSender `Speed`, `ReturnSpeed` | `ReadMovement` | 0x1000ba8ad | yes |
| bloon `HitAddon` | `CBloonFactory::Create` | 0x100082dfd | yes |
| `Range` of ForceSellTower / CollectCollectables / TargetAllBloonsInRange | `ReadTask` | 0x1000b156b / 0x1000b2256 / 0x1000b4a0a (scales 1.0) | no |
| bloon `BaseSpeed`, `SpeedMultiplier`, `Radius` | `CBloonFactory::Create` | 0x100082bba–0x100082da3 | no |
| projectile `Radius`, RotateAroundTower `Offset`/`Speed`/`InitialAngle`, Forward `SpeedDecay`/`Direction`, MotionCurve `Curves`, MultiFire offsets, Collectable `CollectionRadius` | `ReadTask` / `ReadMovement` | (no scale store) | no |
| tower `PlacementRadius`/`PlacementW`/`PlacementH`, `AircraftSpeed`, `AircraftRadius`; modifier pairs (`ReadTowerModifier` @0x1000a064a) | `CTowerFactory` | (no scale store) | no |

C++ constructor defaults (keys absent) are never scaled. A TaskUpgrade `Adjust` or `Replace` op goes through `ReadTask`
again (`ReadTask(…, 4/8)`, §6.1), so its delta or replacement is scaled like the base value.

**Simulator.** The sim keeps world units and applies the same conversion once, at load
(`bloonsim/data/units.py`): `data.towers.load_weapon` scales every weapon file (`TargetRange`, each task's keys by its
`Type`, each movement's keys by its `Type`), `data.bloons` scales `HitAddon`, and `data.upgrades` scales WeaponUpgrade
`Adjust.TargetRange` and every TaskUpgrade op (by the selected task's type; a type-less Movement op by the task
movement's type). The value is `f32(0.625 × x)` with `x` the JSON double, exactly as the reader computes it. Every
scaled base value and delta in the 6.24 data is dyadic with `0.625·x` exact in float32 (`tests/units`), so scaling the
merged value equals the game's per-read scaling bit for bit. Engine code, AI and UI read world-unit values;
`data.upgrade_diff` converts back to file units for its file-level report.

Consequences (file → world): Dart range 100 → 62.5, dart speed 805 → 503.125, MOAB HitAddon 45 → 28.125, Tower Boost
range 100000 → 62500, Overclock modifier range 20 → 12.5, banana speed 250 → 156.25.

Values quoted elsewhere in this document are **file values** unless marked as world units.

---

## 2. Per-tick update order

### 2.1 Inside one `CGame::Process` (CONFIRMED)

`CGame::Process` @0x100213f60 → `CGame::ProcessGame` @0x10021414a → `CGameSystemPointers::Process` @0x1000c4718. The managers below are identified by `CGameSystemPointers` constructor argument order, and their `Process` vtable slot (+0x28) was checked for each:

1. **`CBloonManager::Process`** @0x10010b8d8:
   1. Spawn-modifier upkeep (Bloon Boost windows; §8.3).
   2. `EmptyTrash` (frees bloons deleted last tick).
   3. For each bloon **in vector order**:
      1. **leak check** (`IsAtPathEnd` @0x100173a86 → `CBloonEscapedEvent`, lives = file RBE). This comes before the popped check, so a bloon that reached the end and was popped in the same tick still leaks.
      2. `CBloon::Process(dt)`: statuses tick, speed is computed, the bloon **moves** (it moves even if it was marked popped last tick).
      3. If marked popped: `PopBloon` / `RecursivePop` creates the children.
      4. Else, if a regrow is due: `UpgradeBloon`.
   4. Children and regrown bloons are appended to the **end** of the vector.
   5. `RebuildGrid` @0x10010c1f0: rebuilds the 24×16 spatial grid used by targeting and collision.
2. **`CWeaponTaskManager::Process`** @0x100170f20: every live task (projectiles, AoEs, timers, tower modifiers) in insertion order. Tasks created during this pass are queued and appended **after** it, so they first run next tick.
3. **`CTowerManager::Process`** @0x10016de4c: towers in vector (placement) order. For each tower: recombine modifiers if dirty; for each weapon slot, run `FindTarget` (every tick), then the cooldown/fire state machine. `Fire` creates the tasks immediately; they first move next tick.
4. **`CRoundManager::Process`** @0x100155f04: `CRound::Process`, then natural waves (`+0x48` list), then sent waves (`+0x60` list), each through `CBloonWave::Process` @0x10034ab98. New bloons are pushed to the back of the bloon vector. They do not move, and cannot be targeted, until the next tick.
5. **`CAircraftManager`** (vtable slot = `CTowerManager::Process`): aircraft as towers, then `UpdateMotion`.
6. `CWeaponTaskManager::CleanTargets` @0x1001715da.
7. `CMap::Process` @0x100228250 (props only).
8. `CGameProfile::Process` @0x10024aa5e: `PowerUseTracker::Update(dt)` for every power, advance the match clock (`+0x28`), and decrement a profile float timer at `+0x240`/`+0x248` (UNKNOWN meaning).
9. Sparkle and particle upkeep (visual), the lose-lives grace timer (disabled: `LoseLivesGracePeriod` −1), empty-region sync (type 0 only).
10. **Round-end check** (0x1002147de–0x1002148c4), §2.4.

Then (`CGame::Process`, type 0 only): network flushes of collectables (0.2 s) and cash/income (0.5 s).

### 2.2 Ordering consequences (CONFIRMED by call order)

- Damage dealt in tick N (projectile or tower phase) becomes a pop at the start of tick N+1. The doomed bloon moves one more dt first, and can leak in N+1 if it reached the end.
- Children appear in tick N+1's bloon phase and do **not** move in that tick, because they are appended after the loop. `RebuildGrid` runs at the end of the bloon phase, so projectiles can hit them in tick N+1.
- A projectile fired in tick N first collides in tick N+1, at its spawn point (zero-length sweep), then moves.
- Towers target positions after the bloons have moved in the current tick, but before the round manager spawns new bloons.
- Events are dispatched synchronously (`CEventManager::SendEvent` @0x1007180b0 → `_SendEvent` at once), so leak, lives and round-end effects happen inside the raising call.

### 2.3 Income (CONFIRMED)

`CPlayerGameController::FixedProcess` @0x1002232f0 runs right after its own slot's `CGame::Process`, every tick from match start; it stops when the game is over (`+0xe15/+0xe16`):

```
timer(+0x10, float) += dt
if timer >= GiveCashTimer (6.0):
    timer -= 6.0                       # remainder carried over
    AddMoney(CalculateIncome(), source 4)
```

It also unlocks card-battle hand cards (irrelevant here). The first payout comes when the float sum of 0.016666668f reaches 6.0f, at about the same time round 1 starts (§2.4). The mirror uses a double timer (`CNetworkGameController+0x268`) and is resynced every 2 s.

**Mode multipliers on the economy** (CONFIRMED, [tv-bananza]; Battles TV trace `btdb_20261017_164552_swamp_Arena_m1`, ruleset Speed_Bananza, frame 1: cash 1300, income 500, income_mult 1.0):
- `CalculateIncome` @0x10024ed96 = income (double, profile+0x118) × float profile+0x138. profile+0x138 is 1.0f from the `CGameProfile` ctor (0x100247551) and is written only by `SetIncomeMultiplier` @0x10024eea2. It is **not** `GiveCashAmountModifier`.
- `GiveCashAmountModifier` (SGameRulesInfo+0x1a8, float) scales the starting income instead: the `CGameRules` ctor ends with `GiveCashAmount (CGameRules+0x110, double) *= (double)GiveCashAmountModifier` (0x10029cadc-0x10029cb0c), and `CGame::LoadGameProfile` calls `SetIncome(CGameRules+0x110)` (0x100215ede). So in Bananza income starts at 500 and every `UpdateIncome` delta (send eco, banks) adds to that 500 unscaled; the payout is income × 1.0.
- `Setup.MoneyModifier` scales the starting cash: `CGameProfile::StartGame` 0x10024e177-0x10024e183, `cash = (double)(float(Money) × float(MoneyModifier))` (1300 in Bananza).
- `BonusIncomeMul` (SGameRulesInfo+0x64, default 1.0 at 0x10008a25b, CGameRules+0xec; 2.0 in Bananza.mode) multiplies every `CIncomeChangeTask` delta (float32, `CIncomeChangeTask::FireAt` 0x10062e45e-0x10062e476). `BloonSpawnIncomeMul` (send eco, §8.1) and `CollectableIncomeMul` (pickups, §6.4) are the other two Bananza income keys.
- Sim: `RulesInfo.initial_cash` / `initial_income`, `PlayerState.income_multiplier` = 1.0, `RulesInfo.bonus_income_mul` in `engine.tasks.special.income_change`. With all four keys at 1.0 (every Assault ruleset) nothing changes.

- **Verified (A2, authoritative online client, session P 2026-10-21, `tests/trace_real/test_private_park_economy.py::test_income_payouts_every_360_frames_over_17_rounds`):** the local income timer wraps every 360 frames from 360 to 17640 (49 payouts over 17 rounds) with the carried remainder growing by the float32 drift, and the diff compares `income_timer`, cash and income exactly on every frame of the match (session P section below).
- **Verified (income ledger, Battles TV traces mine / park / swamp, 2026-10-19, `tests/trace_real/test_send_eco_ledger.py`):** for all six players the recorded income at the last frame equals the start income plus, in trace order through the sim's own code (`match.economy.update_income`, clamp included), the eco of every derived send, every Dual Eco Boost use (park: +15 / +27 for player 0 at rounds 5 / 9, +12 / +21 / +33 for player 1 at rounds 4 / 7 / 11 = 3 × the caster's round) and every bank IncomeChange at a round start (§6.4). Residual 0.000000, except mine player 1: +210 from three Salted Wounds uses (+10 per RBE the opponent leaks, cap +100 per use; steps at the copies 5545 / 10846 / 14689 + 14808), a power whose use a spectator's tracker never counts. The clamp at `MinGiveCashAmount` 0 holds: swamp player 0's income goes 727.6 → 0 at the first camo ZOMGGroup1 (-900, frame 31190) and stays 0. On a mirror the income is the owner's value copied every 2 s (`HandleGameNetTick`); mine players 0 / 1 and swamp player 0 match the ledger at every copy (one copy at most one send behind). A2 (the timer carry over 5+ rounds on an authoritative client) still needs P1 (`tests/trace_real/test_private_park_economy.py`).

### 2.4 Round transitions (CONFIRMED; corrects earlier research)

**Round 1.** `CGameScreen::StartGame` @0x1004cbe60 adds a round timer of `float(CGameRules+0x24)` seconds for round 1.
- `CGameRules+0x24` = `SGameRulesInfo+0x34` (copied in `CGameRules::CGameRules` @0x10029c42e), which is `InitialRoundDelay` (parsed into `+0x34` at `CGameRuleFactory::Create` 0x1000870f8). It is **6 s**.
- Both clients set this timer locally.

**Timers.** `CGameScreen::UpdateRoundStartTimer` @0x1004cc506 runs once per tick, before both games:
- Each timer `{threshold, elapsed, round}` gets `elapsed += dt`.
- When `elapsed ≥ threshold` and `round > currentRound`, it calls `CGameScreen::StartRound` @0x1004d2c58, which calls `CRoundManager::StartNextRound` on both players' round managers.
- Timers for rounds that have already started are discarded. When several timers target the same round, the earliest one wins (`AddTimer` @0x1004d2ade).
- **`AddTimer` drop (CONFIRMED, [a0]):** `AddTimer` @0x1004d2ade does not append a timer whose time left is larger than that of an existing timer for the same round: `f32(new.threshold − new.elapsed) > f32(old.threshold − old.elapsed)` (`ucomiss; ja` 0x1004d2b49–0x1004d2b4c, strict, so a tie is appended). Every add goes through it (StartGame's round 1, the fail-safe at 0x1004d2d3d, the scheduling timers, a guest's `SHostStartingARound`). Removal (`UpdateRoundStartTimer` 0x1004cc56e–0x1004cc64b): one pass, `elapsed += dt` on each timer; a due timer for a round above the current one is erased and marks the start; a timer for a round at or below the current one is erased after its increment; `StartRound` is a tail call after the loop. So in the round-start frame a non-due timer for that round is still listed (advanced), and it disappears in the next frame. Training trace `btdb_20261017_163257` (Practice): `(2, 2.0)` appended at 2070 beside the fail-safe `(2, 22.675)`, round 2 at 2191 with `(2, 22.675)` still listed beside the new `(3, 21.136, 0.0)`, gone at 2192 (`tests/trace_real/test_training_park_economy.py`). Sim: `match.rounds.add_timer` / `process_round_start_timers` with `UnknownsConfig.round_timer_list = "game"` (the default; what `trace.diff` runs), ported to the C++ engine (`cpp/full/fs_round.cpp` `add_timer` / `process_round_start_timers` / `start_round`, branch `sim-a0-cpp`, `tests/fast` digest-equal). `"legacy"` (selectable, Python-only) keeps the pre-A0 list (all timers appended, a round start drops all of its timers), with the same round-start ticks.
- **Verified (Training trace `btdb_20261017_163257`, 2026-10-20, `tests/trace_real/test_training_park_economy.py`):** the sim with `"game"` (now the default) matches the recorded `timer` records exactly over frames 552-2069 (`test_slot0_economy_and_timers_match_until_the_practice_timer`; the first divergence, the Practice-only `(2, 2.0)` at 2070, needs a Defense mode the sim does not model); the recorded frames show both rules: `(2, 2.0)` kept by `AddTimer` beside the fail-safe at 2070 (`test_recorded_round_timers_follow_es_2_4`), and the stale `(2, 22.675)` listed at 2191 beside the new `(3, ...)`, gone at 2192 (`test_round_start_frame_keeps_the_stale_timer_one_tick`). The C++ engine's list is digest-equal to Python's every tick on all zoos (`tests/fast`).

**When a round "completes" for one player** (`CGame::ProcessGame` 0x1002147de–0x1002148c4, raises `CRoundEndedEvent`). All of these must hold:
- the round index is ≥ 0;
- `CRoundManager::HasRoundFinishedSpawning()` is true (every natural wave has spawned all its bloons);
- the round is active (`CRoundManager+0x40`);
- the game is not over;
- the round has not already ended: `CGame+0xe17` is clear (0x100214828; set by `CGame::HandleEvent(CRoundEndedEvent)` 0x10021795b, cleared by `HandleEvent(CRoundStartedEvent)` 0x1002178af; sim `RoundSlot.completed_at is None`);
- `PauseBetweenRounds` (`CGameRules+1` = `SGameRulesInfo+1`, true in `Default.mode`) is set, **so the intrusive list of natural bloons at `CBloonManager+0x30a8` must also be empty**.

That list holds only bloons spawned through `CBloonManager::Add` with `sent = false`. Children and regrown replacements never join it, so the condition means: *every top-level natural bloon of the round has been popped at least once, or has leaked*. Sent bloons and children do not delay the round.

**The round-in-progress flag stays set between rounds (CONFIRMED, fix-farm).** `CRoundManager+0x40` (the trace's `round.active`) is set by `StartRound` and cleared at a round end **only when SandboxGame == 1** (`CGame::HandleEvent(CRoundEndedEvent)` 0x100217994–0x1002179a0 tests rules+0x3b8 == 1; `CRoundManager::EndRound` is called only by `CSandboxHud::ClearBloons`). Outside Sandbox it is 0 before round 1 and 1 from round 1 on, through every round end (all three Battles TV traces, `tests/verify/test_farm_upgrade_trace2.py`). Everything gated on it therefore sees "a round in progress" between rounds after round 1: the weapon gates (`CWeapon::Process` @0x10036cff3: ManuallyFired / StartsOnCooldown timers keep running; `BeginFiring` @0x10036d2c4: CanFireWithNoTargetsAndRoundInProgress), the farm reset of a tower placed between rounds (`HandleEvent(CTowerSpawnedEvent)` 0x10036cbf9, with the last round's duration), the upgrade re-spread (§6.4) and TowerLifetime (`CBaseTower::Process` 0x1002b26c7, which also runs whenever SandboxGame == 1). Sim: `match.rounds.complete_round` clears `active` only in Sandbox; the end is `RoundSlot.completed_at` (C++ `fs_round.cpp` likewise); `Observation.round_phase` is `BETWEEN` once the field's round completed.

**Scheduling.** The host is slot 0. The guest reports its own completion as event 14.

| Trigger | Timer for round r+1 | Code |
|---|---|---|
| Round r starts (host only) | fail-safe: `CRound::GetDuration()` (`CRoundManager+0x3c`, the spawn window) + 10 + r seconds | `StartRound` 0x1004d2cba–0x1004d2d3d |
| Host completes | +4.5 s (0x100b21230) | `HandleEvent(CRoundEndedEvent)` @0x1004d79b2 |
| Host completes, guest already complete | +2.0 s (0x100b0f114) | @0x1004d7adb |
| Guest's completion message arrives at the host | +4.0 s (0x100b14128) | `HandleRoundComplete` @0x1004dbed3 |
| Guest completes after the host, and `CGameRules+2` is set | +1.0 s | @0x1004dc012. `SGameRulesInfo+2` defaults to false (`SGameRulesInfo::SGameRulesInfo` @0x10008a1d6), and the rule factory never writes it, so this path is effectively dead (INFERRED) |

Each scheduled timer is also sent to the guest as `SHostStartingARound` (event 13). The message carries the start time in host game time (`now + delay`), the round number and the round seed. The guest converts it with `max(0.0001, hostTime − myGameTime)` (`HandleHostStartingARound` @0x1004dbe14).
- **Verified on the guest (session P 2026-10-21, `tests/trace_real/test_private_park_economy.py::test_guest_round_timers_are_the_host_messages`):** the guest's list holds its own `(1, 6.0)` from frame 1, nothing in the round-1 start frame, then only the converted messages: the fail-safe copy 1-15 frames after each start with its threshold short by that many dt (361: 22.658 = 11.675 + 10 + 1 − dt), the 4.0 s timer at 1258 (3.9667 = 4.0 − 2 dt), the +2.0 branch at 14217 (1.8667 = 2.0 − 8 dt); 8 of the 43 messages are dropped by `AddTimer` (a later start than the listed fail-safe) and show only as the tower reseed. Sim: `MatchConfig.local_slot` ≠ host → `HostRoundScheduled(round, threshold)` → `rounds.message_timer` (`tests/trace/test_client_mode.py`). The host-side view (local slot = host) is still unrecorded.

**Resulting rule:**

    start(r+1) = min( hostDone + 4.5, guestDone + 4.0, [hostDone + 2.0 if guestDone < hostDone], start(r) + window(r) + 10 + r )

This differs from `research/economy_and_rules.md` §6, which says the next round starts 4.5 s after spawning ends whether or not bloons are cleared.
- In the **Boosts Only** arena, `PauseBetweenRounds` comes from `Default.mode` (true). Neither `Modes/BoostsOnly.mode` nor `Modes/FreePowerups.mode` overrides it. CONFIRMED in the data.
- The explanation for the 2.0 s branch (both done, host last) is CONFIRMED.

---

## 3. Bloon movement

### 3.1 Speed and integration (CONFIRMED)

- Base speed: `CBloon::GetBloonSpeed` @0x1001729ea = `BaseSpeed × (SpeedMultiplier + CGameRules::GetBloonSpeedModifier(round))`.
  - `round` is `CRoundManager+0x28`.
  - In Assault this adds `max(1, 1 + (r − 31)·0.2) × SpeedModifier`. See `research/bloons.md` and `research/rounds.md`, which disagree on whether `SpeedModifier` is 0.05 (Medium.mode) or 0. That is a data question, not an engine one.
- Status chain in `CBloon::Process` @0x100173012:
  1. `s = GetBloonSpeed()`.
  2. For each status in **ascending bit order** (a `std::map` at `CBloon+0x318`): `status->Process(dt)`, then `s = status->CalculateBloonSpeed(s)`. The base implementation returns `s`; `CModifySpeedStatusEffect` returns `s × scale` (@0x1001e1c7c). So different slows multiply.
  3. Expired statuses are removed after contributing to this tick.
  4. No movement this tick if a "stop" status is present (Ice), Stun (0x40) is present, or `+0x2fa/+0x2fb` is set.
     [merge] Re-checked: steps 2–4 are interleaved inside the loop.
     - The Stun test is on the status **type**: `GetType() == 0x40` sets r14 at 0x1001730b3–0x1001730c0, before the
       expired flag `+0x58` is tested (0x1001730c4) and the entry erased.
     - The other stop is the status flag `+0x10` (r15). It is read only for statuses that did **not** expire
       (0x100173142).
     - So a Stun stops the bloon on its expiry tick as well (61 stopped ticks for Duration 1), while an expiring
       Ice/MoveToPath lets it move.
     - The `[CHECK]` change on main (46b8e47) that treated Stun like Ice is reverted.
  5. **ZOMG floor:** `s = max(s, 0.5 × base)` (0x1001731ad–0x1001731be).
- Integration: `CBloon::UpdateMotion(dt, s)` @0x1001731f0 does
  `distance(+0x340, float) += max(1, (round − 85)/115 × 6.6) × s × dt`
  (constants @0x100b14c7c, @0x100b0f12c, @0x100b14c80). This is explicit Euler with no sub-stepping. The extra factor is 1 up to round 102 and grows after that (≈2.0 at round 120). It is a hidden late-freeplay speed ramp.
- Units: map units per second, the same space as tower ranges and the `.path` waypoints.

### 3.2 Path following (CONFIRMED)

- `CPath::Setup` @0x100240d32 builds per-node cumulative-distance arrays. Links flagged 0x4 add zero length (teleports).
- `CPath::Move` @0x100240866 / @0x1002405fa places the bloon by **linear interpolation** between the two waypoints that bracket the distance (0x10024098a–0x100240a13).
- Path length = the last cumulative value (`GetPathLength` @0x1002404e2). A bloon leaks when `distance ≥ length`.
- **Lengths ([RE-BLOONS] CONFIRMED, all float32).**
  - Node points = `f32(json) · CGlobalVariables+0x2c` (`JSONToNode` @0x100234ce1; +0x2c is 1.0, never written, [merge] §1.5), plus the side offset (`CSparseGraphHelper::Load` @0x1002349b2; offset = map rect centre − mask size/2, `CMap::Load` @0x100227c58–0x100227c88, screen-layout dependent).
  - Per node: cumulative from 0, `+= sqrtf(dx² + dy²)` per segment (`CSparseGraph::AddNode` @0x1002335c3–0x10023360c).
  - Link length = distance from the from-node's last point to the to-node's first point (`AddLink` @0x100233755–0x1002337b1); stored link flags = file | 1.
  - `CPath::Setup`: each point's value is `f32(nodeCum + R)`; after node k, `R = f32(f32(R + nodeLast_k) + linkLen)`, adding 0 (@0x100b10aa0) for a flag-0x4 link. This is not a single sequential cumsum over the whole route (the sim now follows it: `engine.paths.RuntimeRoute.from_def`).
- **Spawning.** `CBloonManager::Add(b, sent, flag)` @0x100109612 uses the map's `BloonSendPath` for sends (`mgr+0x30e0`) and the natural path for natural bloons (`+0x30d8`). The bloon starts at distance 0, with no fractional-tick catch-up.
- **Multi-spawn maps.**
  - `CPatternedPathModifier::OnBloonSpawned` @0x100243f86 rotates the natural spawn node on every spawned bloon. `CPathManager::HandleEvent(CBloonSpawnedEvent)` @0x10024221e ignores the `sent` flag, so sends advance the rotation too.
  - At round end the node resets to `pattern[(round+1) % n][0]` (`OnRoundEnd` @0x100243ff6).
  - [ida] Hex-Rays reading (`tools/ida_run.py`, 2026-11-25). The counter is `CPatternedPathModifier+0x20` (position in the inner row); the node it selects is stored by `CPathManager::SetSpawnNode` @0x1002426e2 in `CPathManager+0x80` and the generated path in `CBloonManager+0x30d8`. `OnBloonSpawned(mgr, round)` @0x100243f86 takes the row `pattern[round % n]` with `round` = `CRoundManager+0x28` read at the event (`CPathManager::HandleEvent(CBloonSpawnedEvent)` @0x10024221e); only when that row has ≥ 2 entries it sets `+0x20 = (+0x20 + 1) % len` and `SetSpawnNode(row[+0x20])`. `CBloonSpawnedEvent` is built only in `CBloonManager::Add(CBloon*, bool, bool)` @0x100109612 (vtable data ref @0x10010a204), whose callers are `CBloonWave::SpawnBloon` @0x10034ae52 (natural and sent waves) and `CSandboxHud::SendBloons`; children of a pop do not go through `Add` and do not move the counter. `OnRoundEnd(mgr, round)` runs for `CRoundEndedEvent` (`HandleEvent` @0x1002422aa; the event's round is `CRoundManager+0x28`, `CGame::ProcessGame` @0x10021414a) **and for `CRoundSetEvent`** (`HandleEvent` @0x10024230a), which only `CRoundManager::SetCurrentRound` @0x100215f5c sends; its one caller is `CGame::ResetGame` @0x100214b8a (from `CGameScreen::Init`), with `max(profile start round − 1, 0)`. So at game start the node is `pattern[(round0 + 1) % n][0]`, and during round r (and after its end, until r + 1 starts) every spawn rotates within `pattern[r % n]`. `CPathManager::Load` @0x1002423cc subscribes to the three events and starts at spawn node 0. Every shipped pattern (battle_river, shapes, supermonkey, indoor_pools, both sides) has one row (`n = 1`), so the outer index is always 0. Sim: `engine.bloons.natural_spawn_node` / `_advance_pattern` / `reset_pattern_on_round_end` (C++ `fs_bloons.cpp` 424-442) keep `pattern_round` (0 at start, `(r+1) % n` at round end) and rotate within that row: equal to the binary for `n = 1`.
- **Tunnels.** `CBloon::IsUnderground` @0x100173460 is true for non-MOAB bloons on a link flagged underground. Underground bloons are skipped by collision and by targeting, except by weapons with `CanTargetUnderground`. `CanGoUnderground` defaults to true; MOAB-class set it false.
  - [RE-BLOONS] CONFIRMED: `IsUnderground` = type < 0x1000 and `(moveFlags & 2)` and not `(moveFlags & 0x200)`. `CPath::Move` / `LocatePositionOnPath` @0x10024040a give the flags of the link **entering** node k while `cum[last(k−1)] < d ≤ cum[last(k)]`, and add 0x200 when the two bracketing points are on different nodes (the link gap, including `d == cum[first(k)]`). So a bloon is underground on `(cum[first(k)], cum[last(k)]]` of every node entered through a flag-2 link (`underground_span = "node_only"`).
  - `CanTargetUnderground` false adds exclude term 0x40 (IsUnderground, `CBloonTargetingFilter::GetFlags` @0x1001607bc) to the weapon's filter (`CWeaponFactory::Create` @0x1000ae1d1–0x1000ae201). Collision (@0x10010c934), `TargetIsValid`, GoToTarget and RayIntersect skip underground bloons regardless.
- [RE-BLOONS] **No pattern modifier:** `CPathManager::Load` @0x100242551–0x100242569 calls `GeneratePath(0)` on the spawn-flag list (+0x68): the first spawn-flagged node.

### 3.3 Children on pop (CONFIRMED)

`CBloonManager::PopBloon` @0x10010b13c:

- **Spacing.** `s = min((spriteMaxX − spriteMinX)/2, 20)` of the parent's compound sprite. The constant 20.0 is @0x100b0dfcc.
  - [RE-BLOONS] CONFIRMED values (@0x10010b2a5–0x10010b310): `s = f32(f32(GetMaxX − GetMinX) · 0.5)` (0.5 @0x100b0daa8), replaced by 20 when `20 ≤ s`. `GetMinX = X + scaleX · bound` (`CCompoundSprite::GetMinXY` @0x1008e32dc / `GetMaxXY` @0x100173be4) on world coordinates.
  - The bounds are `CCompoundSprite::CalculateBounds(false)` @0x1008e1f48 of the prototype (every actor, shown or not; per-sprite extents from the untrimmed frame size, `CRenderableTextureObject::GetMinX/Y`), scaled by the .bloon `Scale` in `CBloonFactory::Create` @0x100082d9d; `Instantiate` @0x100083e02–0x100083e21 copies the prototype's world bounds into the instance and `SetScale` @0x100083ec4 scales again. Width = `Scale² · 30` for every small bloon scene, so: Red 9.6, Blue 10.8375, Green 12.15, Yellow 13.5375, Pink 15, Black/White 8.4375, Lead/Zebra 12.15, Rainbow/Ceramic 15; MOAB/BFB/ZOMG 20 (every damage scene is ≥ 40 wide). Table: `bloonsim/data/sprite_sizes.BLOON_SCENE_BOUNDS`.
- **Positions.** With `d` the parent's distance, child `i` (0-based, in `ChildBloons` file order) sits at `d − floor(n/2)·s + i·s` on the same path.
  - n = 2 → {d − s, d}
  - n = 4 → {d − 2s, d − s, d, d + s}
  - A child placed beyond the path end leaks on the next tick.
- **Construction.** Children are built by `CBloonFactory::ConstructChildren` @0x10008406a. They get the round MOAB-health scaling (`CBloonFactory::Instantiate` @0x100083d92), but they **never pass through `CBloonManager::Add`**:
  - no spawn modifiers (no Bloon Boost speed, no Beefy health);
  - no sent-MOAB ×0.5 health.

  This settles `research/bloons.md` open question 4: the BFB children of a sent ZOMG have full health.
- **Freeplay** (`Freeplay` status, non-MOAB parent): only **one** child (0x1000840d0).
- **Hit memory.** Children copy the parent's ring of projectile ids (20 entries) and its ring of MOAB-ancestor ids (16). If the parent is MOAB-class, its own id is added first. A pierce-once projectile can therefore never hit a descendant of a bloon it already hit.
- **Statuses on pop.** Every status loses one remaining layer (`ClearStatusEffects` @0x10017270c, using `NumPersists`; −1 = never expires this way). The survivors are copied to every child their filter accepts, and the child's immunities apply.
  - Only the first child inherits the parent's regrow timer; the other children start at 0.
  - [fix-popremove] CONFIRMED `CBloon::ClearStatusEffects(bool keep)` @0x10017270c: pass 1 walks the map in ascending type; an effect whose +0x68 is not −1 loses a layer (`dec +0x6c`), and is collected when that reaches 0 (with `keep = false`, every effect is collected). Pass 2 takes the collected types in ascending order, looks each up again (a `Remove` may have erased another), runs `Remove` (vtable +0x28, @0x1001728bc), destroys it and clears its bit from the mask +0x290.
  - [fix-popremove] CONFIRMED order for a popped bloon: `PopBloon` builds the children and sends `CBloonPoppedEvent` (0x10010b287). **With no children it returns there** (0x10010b297). Otherwise it calls `ClearStatusEffects(true)` (0x10010b2a5), so the effects at their last layer run `Remove` while still on the parent. Then, per child: placement, overkill damage (§3.4), and the copy of the parent's remaining effects (0x10010b714–0x10010b80c). The bloon is then deleted (`CBloonManager::DeleteBloon` @0x10010ae58, tail call `ClearStatusEffects(false)` @0x10010af68). So every effect still on it loses one more layer and runs `Remove`, after the copies. `RecursivePop` deletes each popped child right after its own `PopBloon` (@0x10010b05b). `CBloonManager::Process` deletes the top-level bloon after `PopBloon`, `RecursivePop` and the RemoveOnPop pass (@0x10010bc08). The same `DeleteBloon` follows `UpgradeBloon` (§3.5) and a leak (after `CBloonEscapedEvent`).
  - Which `Remove` bodies matter (vtable +0x28 of every status class): most are empty (DoT, ModifySpeed, MultiLayerDamage, RBEDamage, Foam, SignalFlare, CrippleMOAB, BloonChipperSuck, DamageMultiplier, DiminishingReturns, ParticleEffect, Visual) or only detach a sprite (Glue, Napalm, Stun, Daze, Effect, Ice) or change the bloon's own graphic or flags (Camo, Regen, Hold, MoveToPath/Tornado, Ice's Piercing bit and its ViralFrost expiry). Shred @0x1001be532, Vac @0x1001c5a90 and MoveOnCurve @0x100186562 do nothing on a popped bloon. Only `CWeaponStatusEffect::Remove` @0x1001f9108 (IceShards, ViralFrost) reaches past the bloon: FireOnPop (popped, not popped at Apply), FireOnLastPop (and +0x6c = 0) and FireOnRemove fire the cloned weapon. No 6.24 weapon uses these modes: IceShards is FireOnApply + RemoveOnLastApply (`IceTower.weapon`) and ViralFrost is FireNormal. So with the shipped data a pop's `Remove` calls change nothing outside the popped bloon.
  - Sim: `engine.status.on_pop` / `on_delete` / `_clear_status_effects`, and `engine.bloons._pop_recursive` defers the top-level delete. A leak's `DeleteBloon` is not modelled: a leaking bloon's statuses are dropped without `Remove`. That is exact with the shipped data, except a shredded bloon at the path end (impossible: it does not move). Sim order difference: the children's overkill damage runs before the CBloonPoppedEvent hooks (Vac release) and `ClearStatusEffects(true)`, not after them. This only matters for a `Remove` that fires a weapon.
  - Real trace (wattle_resorts Sandbox, slot 1): 25 IceShards carriers pop at 12544–12548, and the only shard bursts are the children's FireOnApply ones (`tests/verify/test_ice_trace2.py::test_shard_carriers_run_remove_on_pop`).

### 3.4 Overkill / multi-layer damage (CONFIRMED)

- **Default:** the children are created at full health. One hit removes at most one layer, whatever its damage.
- **MultiLayerDamage on the parent (status 0x1000):** each child takes `ApplyDamage(−parentHealth, lastDamageType)`, i.e. the full overflow to *every* child, subject to the child's own immunities. Children that die from it pop recursively in the same tick (`RecursivePop` @0x10010afcc).
  - If the effect's flag `+0x74` is set and the overflow is greater than the children's RBE, no children are created at all.
- **RBEDamage on the parent (status 1<<31):** the overflow is a pool spent across the children in order. If it is ≥ the children's RBE, no children are created.
- [RE-BLOONS] CONFIRMED details:
  - **Threshold** (@0x10010b178–0x10010b219): `X = f32(float(GetTrueRBE) − maxHealth(+0x304))` of the parent, with `GetTrueRBE` @0x1001729a0 = file RBE − trunc(file InitialHealth) + trunc(maxHealth) (unsigned). MultiLayer with +0x74: no children when `−health > X`; RBEDamage: no children when `−health ≥ X`. X ignores the Freeplay one-child truncation.
  - **RBEDamage pool** (@0x10010b69f–0x10010b6fe): every child is created; `pool = −parentHealth`; for each child in order while `pool > 0`: `ApplyDamage(child, pool, parent's last damage type)`; if the child popped, `pool = f32(pool − float(TrueRBE(child)))`, else `pool = 0`. This happens at child creation, before the statuses are copied.
  - **`RecursivePop`** is breadth-first: each level's popped bloons are popped in order (their children collected), deleted and removed from the list; then the collected children recurse, and the survivors of each level are appended after the previous level's. Vector order = level-1 survivors, level-2 survivors, … (ids ascending).
  - After the recursion, `CBloonManager::Process` @0x10010bb32 removes MultiLayer (0x1000) from the final children whose effect has `+0x75` (RemoveOnPop) set.

### 3.5 Regrow (CONFIRMED)

`CRegenStatusEffect` (0x1001ea8f8–0x1001eacc4):
- The interval is **3.0 s**, with the timer carried over.
- The timer advances at **half rate while glued** (Glue or StrongGlue).
- The timer is **paused** under Ice, ShredBloon, MoveOnCurve, VacStatus or Misdirection (mask 0x25800001).
- Each step goes up **one layer**, towards the type recorded when the status was first applied, which is the spawned type.
- `CBloonManager::UpgradeBloon` @0x10010bd22 replaces the bloon with a **full-health** bloon of the next type at the same distance, keeping its hit memory (camo stays). Its statuses are **copied, not moved** ([fix-regrow] CONFIRMED, see below).
- [RE-BLOONS] CONFIRMED details (@0x1001eaa5e..0x1001eac93):
  - The effect keeps a **deque of the bloon's type history**: `Apply` pushes the current type when it differs from the back; `GetCopy` copies it to the children (so a child's history is the parent's plus its own type).
  - `Process`: `timer += dt` (×0.5 when glued, mask 0x6000000002) unless paused (mask 0x25800001). At `timer ≥ 3.0` (+0xb0): `timer −= 3.0`, then `UpgradeBloon`: with ≥ 2 entries it pops the back and grows into the **new back** (+0x288), i.e. the type the bloon actually popped from (a Pink from a White under a spawned Zebra regrows into White, not Black); with one entry nothing happens. So the timer **runs at the spawned type too** (and while the bloon is marked popped, which is why the first child inherits a non-zero timer).
  - [ida] The interval +0xb0 is the constructor's literal: `CRegenStatusEffect::CRegenStatusEffect` @0x1001ea8f8 writes the qword at 0x100b10620 (`0.0f, 3.0f`) to +0xac/+0xb0 and 0x4000 to +0xa8 (@0x1001ea997–0x1001ea9a9). `GetCopy` @0x1001eab2c builds a new effect through that constructor and copies only +0x68, the history deque +0x78 and +0xa8, so +0xb0 is 3.0 on every regrow effect; no data file is read. `Process` @0x1001eaba2: unless `bloon+0x290 & 0x25800001`, `timer = f32(dt · k) + timer` with `k` = 0.5 when `bloon+0x290 & 0x6000000002` else 1.0 (table 0x100b16ed8); then, if `interval ≥ 0` and `timer ≥ interval`: `timer −= interval` and `UpgradeBloon`. Sim: `constants.REGROW_INTERVAL_S` 3.0, `REGROW_GLUED_RATE` 0.5.
  - `GetCopy` resets the timer (+0xac = 0, @0x1001eab70) and copies the history deque (+0x78) and the spawned type (+0xa8); `PopBloon` copies the timer to the first child only (@0x10010b7e8). `UpgradeBloon` runs `ClearStatusEffects(true)` and copies the statuses with `GetCopy`, so the regrown bloon's timer is **0** (no carried remainder).
  - [fix-regen] CONFIRMED **a regrow due on a popped bloon still shortens its history.** The history pop and the regrow are two steps in different places. `CRegenStatusEffect::Process` @0x1001eaba2 runs inside `CBloon::Process` (vtable +0x18, called by `CBloonManager::Process` @0x10010baaa). At `timer ≥ 3.0` it subtracts 3.0 and tail-calls `CRegenStatusEffect::UpgradeBloon` @0x1001eac20: with deque size ≥ 2 (@0x1001eac37) it does `pop_back` and writes the new back to the bloon's upgrade type +0x288 (@0x1001eac87). It never creates a bloon. After `CBloon::Process` returns, `CBloonManager::Process` checks the popped flag +0x2fc first (@0x10010baad → `PopBloon`). Only an unpopped bloon reaches the test `+0x288 != 0` (@0x10010bbc1 → `CBloonManager::UpgradeBloon`). So in a tick where the timer comes due and the bloon is marked popped, the pop wins, but `PopBloon`'s `GetCopy` (@0x10010b7ce; deque `operator=` @0x1001eab5e) gives the children the **shortened** history. Each child's `Apply` then pushes its own type (@0x1001eaa99–0x1001eaaed), and the first child gets the timer remainder (@0x10010b7e8). Sim: `engine.bloons._regen_pop_back` (`_resolve`), mirrored in `cpp/full/fs_bloons.cpp` `process_bloons`.
  - Real trace `battles_tv/btdb_20261017_163720_mine_Arena_m1` slot 0: the regrow Yellow 4713 pops into the Green 5183 at 10953. 5183 pops at 10969, the tick its inherited timer comes due, so the Blue 5213 carries (Yellow, Blue) and its Red 5215 (Yellow, Blue, Red). 5215 regrows into a Blue at 11149 and that Blue into a **Yellow** at 11330, skipping Green. The full history regrew Green there (`tests/verify/test_regrow_due_pop_trace2.py`).
- [fix-regrow] CONFIRMED status copy in `UpgradeBloon` (order: `Construct`, `CBloonUpgradedEvent` @0x10010be12, then):
  1. `ClearStatusEffects(true)` on the **old** bloon @0x10010be1f (body @0x10017270c): every effect whose layer count +0x68 is not −1 loses a layer (+0x6c); one reaching 0 runs `Remove` (vtable +0x28, @0x1001728bc) and is erased; the rest stay. The same rule as a pop (§3.3): a Slow with 3 layers arrives with 2, a 1-layer effect is gone.
  2. @0x10010c07e–0x10010c0e1: for every surviving effect, in ascending type, `GetCopy` (vtable +0x10) then `AddStatusEffect(copy, force = false, override = false)` @0x10010c0b4 on the new bloon: its StatusImmunity mask (+0x298) can refuse the copy, and an accepted copy runs `Apply` (vtable +0x20, @0x100172c04). **No TargetingFilter test** (unlike `PopBloon` @0x10010b7bb).
  2a. [fix-popremove] `CBloonManager::Process` then deletes the old bloon (0x10010bbdb → `DeleteBloon` @0x10010bc08): `ClearStatusEffects(false)` runs `Remove` on every survivor still on it, after the copies. The old bloon is not popped, so of the weapon modes only FireOnRemove fires (§3.3).
  3. So every per-type `GetCopy` rule of a pop applies: Glue/StrongGlue restart the DoT timer at 0 (`CGlueStatusEffect::GetCopy` @0x1001d894e); Slow/Permafrost/MOABSlow/Sabotage and BloonSpeedBoost get their full duration back (`CModifySpeedStatusEffect::GetCopy` @0x1001e1c90, unless +0x84); Napalm keeps remaining +0x18 and timer +0x22c (@0x1001e9f82); DamageOverTime keeps its timer +0x78 (@0x100090058); the Regen status as above.
  - Real trace `battles_tv/btdb_20261017_163720_mine_Arena_m1` slot 0: the glued (Corrosive, DoT 2.1 s) regrow Blue 3702 regrows into the Green 3858 at tick 10043 and loses its layer to the DoT at 10170 (127 ticks later); moving the status with its DoT timer popped it at 10069 (`tests/verify/test_regrow_status_copy.py`).

### 3.6 Camo, MOAB damage states, freeplay (CONFIRMED)

- **Camo** is a status (`CCamoStatusEffect`, 0x800) applied at spawn by `CBloonWave::SpawnBloon` @0x10034ac64.
  - It blocks targeting by towers without detection, and blocks collision and AoE unless the task `CanHitCamo`.
  - It is copied to children (layer count INFERRED −1, from the constructor `CCamoStatusEffect::CCamoStatusEffect` @0x1001d0bc8).
  - Decamo is `RemoveStatusEffect(0x800)`.
- **MOAB damage states are visual only.** `CBloon::GetSpriteFileForDamageAmount` @0x100172e0e picks the entry with the largest key ≤ trunc(health). The keys are rescaled together with health (`CBloonManager::Add` 0x100109e73–0x10010a0c9).
- **Freeplay** natural bloons (round > TargetRound) get `CFreeplayStatusEffect`. `CFreeplayStatusEffect::Apply` @0x1001c76a8 sets **Ceramic health and max health to 38**; other types are unchanged. They also spawn a single child (§3.3).
  - [RE-BLOONS] CONFIRMED: sent bloons get it too (`CBloonWave::SpawnBloon` @0x10034adeb–0x10034ae37 only tests round > rules+0x2c), and it is inherited by every child (constructor @0x1001c7603: layers −1, empty filter). Edge: a Freeplay Ceramic child that took RBE-pool damage gets HP 38 when the copied status is applied afterwards (not modelled: the sim creates it at 38 before the pool).
- Lives lost on a leak are always the file RBE (`CGame::HandleEvent(CBloonEscapedEvent)` @0x1002177d4).

---

## 4. Targeting

### 4.1 When (CONFIRMED)

`CBaseTower::ProcessWeapon` @0x1002b2d96 runs every tick, for every enabled weapon, in every state (cooldown included):
1. Build the filter: weapon `TargetingFilter`, plus camo exclusion.
2. `range = CModifierStack::CalculateTargetRange(TargetRange)`.
3. `FindTarget` @0x1002b338c, from the tower position; store the result in `weapon+0xc8`.
4. Run the weapon state machine (§6.1).

There is **no sticky target**. It is cleared at round start (`CWeapon::HandleEvent(CRoundStartedEvent)` 0x10036ca48) and when the bloon is flagged dead (0x10036d04e). There is no line of sight anywhere in the code.

### 4.2 Modes (CONFIRMED)

The mode is the weapon's `SelfTargetMode` if that key exists, else the tower's `TargetingMode` (`+0x244`).

| Mode | Function | Selection |
|---|---|---|
| First 0x1 | `CBloonManager::GetFirstBloon(pos, r)` @0x10010781c | minimum `distToEnd = pathLength − distance` (the bloon's own path, so it works across paths); tie → higher file RBE (`BloonCompare_DistanceThenStrength` @0x100109397) |
| Last 0x2 | `GetLastBloon` @0x100107be2 | the reverse of First |
| Close 0x4, AnyInRange 0x10 | `GetClosestBloon` @0x1001084bc | smallest squared centre distance; exact tie → the bloon scanned later wins (`<=`, 0x1001087cb) |
| Strong 0x8 | `GetStrongestBloon` @0x100107fbe | highest **file RBE of the type** (`CBloon::GetRBE` @0x100172990), ignoring current HP, camo, regrow and MOAB scaling; tie → smaller distToEnd (`BloonCompare_StrengthThenDistance` @0x100109525) |
| Any / ManualActive / ManualPassive | `GetFirstBloon()` @0x10010837a | global First, **no range check** |
| Arc 0x100 | inline 0x1002b3441 | in range, the smallest angular offset from the tower facing, within ½·TargetingArc |
| None 0x200, Submerged 0x400 | — | no target |

**The getters scan the grid with live values (CONFIRMED, fix-weapons2).** `CBloonManager::RebuildGrid` @0x10010c1f0 appends the bloons to their cells in vector order and then stable-sorts every cell list: the by-distance lists (+0x88, overflow +0x3088) with `BloonCompare_DistanceThenStrength`, the by-strength lists (+0x1888, overflow +0x3098) with `BloonCompare_StrengthThenDistance` (0x10010c513–0x10010c580). `BloonCompare_DistanceThenStrength(a, b)` = `distToEnd(a) == distToEnd(b) ? RBE(a) > RBE(b) : distToEnd(b) > distToEnd(a)` (NaN: false). The getters compare **live** values against that rebuild-time order:
- `GetFirstBloon(pos, r)`: cells x outer / y inner within `clamp(floorf((pos ∓ r) / cell) ∓ 1)` (float32 on the world position; −1.0 @0x100b0da80, +1.0 @0x100b0dfb0). In a cell list, a node that does not beat the best so far **ends the cell** (0x100107a45), and this test comes **before** the popped / locked / inactive flags, the range test and `CTargetingFilter::Filter` (camo, underground, filters); the first node passing them becomes the best and the scan moves to the next cell. Overflow list last: a non-beating node is skipped; the first passing node is returned at once (0x100107bca).
- `GetLastBloon(pos, r)`: the same window, each list walked **backwards**; a node that beats the best ends the cell (0x100107e17); overflow walked backwards, beating nodes skipped, the first passing node returned.
- `GetFirstBloon()` (Any / Manual*): every cell; a non-beating node is only **skipped** (0x1001083de); overflow as above.
- `GetStrongestBloon(pos, r)` @0x100107fbe: the by-strength overflow list first (first passing node = initial best), then the by-strength cells, a non-beating node skipped (0x1001082ab). The sim keeps the global maximum here (they differ only on exact RBE ties whose distance order changed since the rebuild).
- So a bloon whose distance changed after the rebuild (MoveToPath / Distraction, popped in the same tick: the popped flag is tested after the compare) hides the rest of its cell. Real trace (Battles TV park, slot 0, tick 22265): Green 15701, first of cell (8, 7) at the rebuild (250.72), is sent back to 185.61 and popped by the Ninja's Distraction; the Boomerang 1095 and the Ninja 1081 (First) keep the Blue 15700 (229.61, cell (8, 6)) and never reach the Yellow 15702 (231.04) behind the Green (the sim's global minimum picked the Yellow for 128 ticks). Sim: `engine.targeting.scan_distance_grid` (+ `ccore.cpp target_scan`, full engine `scan_distance_grid`); INFERRED: a row already removed (`alive` false) is not in the lists (boost auto-unlink). Tests: `tests/verify/test_first_target_grid_scan.py`.

**Aircraft weapons** [RE-AIR] have no aircraft-specific targeting: `CBaseTower::FindTarget` runs on the plane with its own mode (`+0x244`), own range and own position. `CAircraft::FindTargetFromParentMode` @0x10029de16 (parent's mode; First/Strong global, Last/Close within 1000 of the parent) only picks the **flight** target of carrier planes (§6.3a).

### 4.3 Range, camo, eligibility (CONFIRMED)

- **Range test** (identical in every getter, e.g. 0x100107a6e–0x100107ac4): `dx² + dy² ≤ (range + HitAddon)²`, from the bloon centre to the tower (or spotter).
  - HitAddon is MOAB 45, BFB/ZOMG 65, else 0 (`CBloon::GetHitAddon` @0x1001729d8).
  - The bloon `Radius` is **not** used. The test is inclusive.
- **Camo detection.** A weapon-level `CanSelfTargetCamo`, if present, overrides the tower's setting. Otherwise `ModifierStack.CalculateCanTargetCamo(tower.CanTargetCamo)` decides (ProcessWeapon 0x1002b2ec9–0x1002b2f22). Camo detection is copied onto the projectiles fired.
- **Skipped bloons:** flag `+0x2fc` set (popped/removed) or `+0x2f8` set (INFERRED: not targetable / underground); `+0x2f9` (active) must be set. [RE-BLOONS] CONFIRMED: `+0x2f8/+0x2f9` are the locked / active flags (WS4b), not underground; underground is the filter term 0x40, added only when the weapon lacks `CanTargetUnderground` (§3.2).
- **Spotting** (`CanSpotFromOtherTowers`, a Monkey Sub upgrade; 0x1002b2fce–0x1002b31cb): if the tower has no target, it tries other towers that have `CanSpotForTowers` (default true; false for Banana Farm), nearest first, using their position and range. The first hit wins.
- **Spatial grid.** Candidates are scanned through the 24×16 grid. Cell lists are sorted by the comparator at the rebuild, and MOAB-class bloons sit in an overflow list. Equal keys keep the bloon vector order ([fix-weapons2] CONFIRMED: stable boost list sort after appending in vector order, `RebuildGrid` 0x10010c36b–0x10010c580). The getters read the lists with live values (§4.2).

---

## 5. Projectiles, collision, damage, statuses

### 5.1 Per-projectile tick (CONFIRMED)

`CProjectile::Process` @0x10041a702:
1. Drop the target if it is popped.
2. **Collide first:** `CBloonManager::HandleCollision(this)` tests the *current* position and the segment back to the previous position (`+0x2cc`).
3. `prevPos = pos`.
4. The movement component moves the projectile.
5. Spin (cosmetic).
6. Lifetime: `elapsed += dt`; if `elapsed > CalculateProjectileLifetime(LimitedDuration)` → Terminate (strict `>`).

So the move made in the tick a projectile dies is never collision-tested. `FireAt` @0x10041a02e sets `prevPos` to the spawn point, so the first test (next tick) is a zero-length sweep at the spawn point.

### 5.1a Projectile round end (CONFIRMED, WS9)

- Both `CProjectile` constructors set `RemoveOnRoundEnd` (+0x299) to **false**; `ReadTask` reads it with
  `ReadIfExists<bool>` (@0x1000b6294), so the default is **false** (corrects the WS3 INFERRED "true").
- `FireAt` @0x10041a0bd subscribes to `CRoundEndedEvent` only when `RemoveOnRoundEnd` or `GrowsOnRoundEnd` is set.
- `CProjectile::HandleEvent(CRoundEndedEvent)` @0x100419f20:
  1. GrowsOnRoundEnd: `pierce += AmountToGrow`, then capped at `MaxGrowth` with an **unsigned** compare (a pierce
     of −1 becomes `MaxGrowth`).
  2. `pierce > 0` → Terminate if RemoveOnRoundEnd.
  3. `pierce ≤ 0` (including −1) → Terminate if TerminateOnZeroPersists or RemoveOnRoundEnd.
- `Terminate` @0x10041acea runs the terminate tasks (unless `OnlyFireTerminateTasksOnZeroPersists` and
  pierce ≠ 0), so the removal is not silent.
- Simulator: `projectiles.on_round_ended`, called from `tasks.on_round_end`.

### 5.2 Movement types (CONFIRMED unless noted)

| Type | Function | Per-tick behaviour |
|---|---|---|
| Forward | `CForwardMovement::Process` @0x1003f4f3e | `pos += dir · Speed' · dt`; `travelled += |Δ|`; at `travelled ≥ CutOffDistance'` → `OnCutOffEnd` (CollisionType None fires its payload here), and Terminate if TerminateOnCutOffEnd; then **`Speed *= SpeedDecay` once per tick**; `KeepOnScreen` reflects off the map rect |
| Target (homing) | `CTargetMovement::Process` @0x10041195c | keeps its target unless it popped or was already hit; else `FindTarget` within the seek range and `SeekAngle` (mode codes 1 = First, 2 = Last, 4 = Close, 8 = Strong; ties → the last qualifying bloon in list order); turns by at most `TurnSpeed·dt` degrees; cutoff as Forward; `TerminateOnNoTarget` |
| GoToTarget (ricochet) | `CGoToTargetMovement::Process` @0x1003f9b20, `OnCollision` @0x1003f98da | flies to a stored point; on each hit picks the **nearest** valid bloon within `NextTargetRange` (strict `<`, first wins ties; details in §5.6a) |
| MotionCurve (boomerang) | `CMotionCurveMovement::Process` @0x1003fcd82 | arc length along cubic Béziers += Speed·dt; each extra loop gives the projectile a **new id**, so it can hit the same bloons again. [VERIFY] Corrected in §5.10: the "length" is not the arc length, positions are the 300-sample cache, and curves never loop (loop count 1) |
| RotateAroundTower | `CRotateAroundTowerMovement::Process` @0x10040fdb0 | angle += Speed·dt around the tower at radius Offset |
| ReturnToSender | `CReturnToSenderMovement::Process` @0x100403a9a | see §5.8 (WS4b) |
| MoveToTouch | `CMoveToTouchMovement::Process` @0x1003fdb98 | [RE-AIR] only key `Speed` (ReadMovement 0x1000ba0ed). Target = screen centre at construction (@0x1003fd9c0), then the live touch (x clamped to 480). `dir = d/(|d| or 1)`, `pos += dt·Speed·dir`; snaps to the target when `dot(dir, target − pos) < 0`; never terminates. No 6.24 data uses it. INFERRED: the simulator keeps the screen centre (it has no touch) |

Spread: `angle += r·Spread/2³¹ − Spread/2`, with `r` from the **user tower's RNG** (§7).

### 5.3 Collision test (CONFIRMED)

- **Broad phase.** A 24×16 grid. Cell size = `(int)(screenW/24) × (int)(screenH/16)` (INFERRED 20×20 on a 480×320 logical field). Bloons with `Radius > cell` go to an overflow list checked last. [RE-BLOONS] CONFIRMED formula (`RebuildGrid` @0x10010c204–0x10010c247: `float(int(GV+0 / 24))`, `float(int(GV+4 / 16))`); overflow when `GetRadius() > min(cellW, cellH)` (@0x10010c358–0x10010c37f); cell = `clamp(floor(x/cellW), 0, 23)`, `clamp(floor(y/cellH), 0, 15)`. The screen size (Steam has widescreen layouts) is a run-time value: 20×20 stays PROVISIONAL. Cells are scanned x-major, each cell in distance-sorted order. The scan stops when the projectile is dead or has no pierce left.
- **Rejections** (`HandleCollision(CBloon*, CProjectile*, …)` @0x10010c8e4): CollisionType None; bloon popped, `+0x2f8` set or `+0x2f9` clear; underground; **camo without `CanHitCamo`**; `CollidesOnlyWithTarget` and the bloon is not the target; the projectile's ignore-status mask matches.
- **Test.** `CCollisionFunctions::CircleToCircle` @0x1006ea50e: `d² ≤ (rProj + rBloon)²`, inclusive (`rProj` default: §5.3a). If that fails, `CircleToLine` @0x1006ea544: the segment (prevPos → pos) against the bloon circle, using the **bloon radius only**. `rBloon` is the `.bloon` Radius; HitAddon is **not** used for projectiles.
- **Once (1)** (`CBloon::CheckHit` @0x1001739e2, `CProjectile::HaveHitBloonPreviously` @0x10041ab78):
  - non-MOAB bloons store the projectile id in a 20-entry ring (the oldest entry is overwritten);
  - MOAB-class bloons are recorded in the projectile's own hit list;
  - ancestors are checked too.
- **Continual (2):** no memory; an overlapping bloon is hit every tick, costing pierce each time (INFERRED from the missing check).
- Each clone gets a fresh id (`GenerateProjID` @0x1004190ca; `Clone` @0x100419b26 does not copy the hit list). Each MultiFire dart is therefore its own "once" identity.
- **Edge case (INFERRED from the code):** the sweep scans only the cells around the *current* position, so a very fast projectile can miss a bloon near the start of its segment. [VERIFY] The neighbourhood is CONFIRMED in §5.10 (and below).
- **WS9 details (CONFIRMED, `HandleCollision(CProjectile*)` @0x10010c594 and per bloon @0x10010c8e4):**
  - Cell range: `x0 = clamp(floor((x − r)/cw) − 1)`, `x1 = clamp(floor((x + r)/cw) + 1)`, and the same for y, where
    r is the projectile radius. Scan x outer, y inner, then the overflow list.
  - Underground bloons are **always** rejected. `CollidesOnlyWithTarget` applies only while the projectile has a
    target.
  - `CircleToLine` @0x1006ea544 takes `s = pos` and `d = prevPos − pos` (float32):
    - `f = s − c`, `a = d·d`, `b = 2(d·f)`, `c = f·f − r²`, `disc = b² − 4ac` (`< 0` → miss);
    - `t0, t1 = (−b ∓ √disc)/(2a)`;
    - hit iff `(t1 ≥ 0 or t0·t1 < 0) and t0 ≤ 1 and (t1 ≤ 1 or t0 ≥ 0)`.
    - A zero sweep gives NaN and never hits.
  - After `OnCollision` returns, a **Once** projectile's hit id (`CProjectile+0x208`: its own id, or the shared id
    of a `MarkIDForProjectiles` burst, §5.10) goes into a **non-MOAB** bloon's ring (0x10010ca69–0x10010caba),
    whatever OnCollision did. This includes an early return for pierce 0 or a projectile that has not landed.
  - Simulator: `projectiles._collide`, `projectiles.circle_to_line`, `targeting.collision_candidates`.

### 5.3a Projectile radius default (CONFIRMED, WS9)

`CWeaponFactory::ReadTask` @0x1000b0c72 parses `Projectile` (and `Harpoon` 0x10, `RBELimitedProjectile` 0x1f) tasks:
- The sprite comes first: `GraphicName` → `CTextureManager::GetSpriteInfoPtr("InGame", name)` @0x1000b0e2d (kept at
  `-0x98`); otherwise `SpriteFile` → `LoadCompound("Assets/JSON/WeaponSprites/", …)` and the sprite-info pointer is 0.
- `Radius` (0x1000b61d1) is read with `ReadIfExists<float>` into `+0x2ac`. When it is absent **and** the task is
  being created (the `bool` argument, `-0x2c`, is false; it is true when an existing task is patched), then
  (0x1000b621e–0x1000b6241): `Radius = spriteInfo ? spriteInfo+0x2c × 0.5 : 5.0` (0.5 @0x100b0daa8, 5.0 @0x100b0e490).
- `SSpriteInfo+0x2c` is set by `SpriteInformation::GetSpriteInfo` @0x1008e9f90: `|h × scale|` at 0x1008ea216, then
  replaced at 0x1008eae87 by `|ah × scale|` when the cell has `aw/ah` (the untrimmed frame size). `scale` =
  `CTextureManager::GetSpriteScale(eTextureSize)` @0x1009201a2, table @0x100b463c0 = {Low 1.0, High 0.5, 0.5, 0.25}
  (names from `CTexture::TextureSizeToString` @0x1009125c4). So `+0x2c` is the frame height in logical units.
- **[merge] Re-checked** (the VERIFY pass had stopped at the first store and used the trimmed `h`):
  - `CTextureManager::CreateSpriteInfoFromElement` @0x10091bdbc reads `x y w h` as floats, and
    `tw th flipx flipy rotate` and `ax ay aw ah` as ints. `aw/ah` default to `trunc(w)/trunc(h)`
    (0x10091c08b–0x10091c098).
  - It passes (x, y, w, h) as the 4 floats, (ax, ay) as xmm5 and (aw, ah) as xmm6 (0x10091c190–0x10091c1d8).
  - `GetSpriteInfo` keeps `(aw, ah)·scale` unless both are 0 (0x1008ea103–0x1008ea123). Its only exit path stores
    them at `+0x28/+0x2c` (0x1008eae72–0x1008eae87, single `ret` @0x1008eae9f).
- **Rule:** a projectile without `Radius` has radius = ½ × (untrimmed `InGame` frame height in logical units) =
  `ah_High / 4`; without a `GraphicName` frame, 5.0. Examples: `dart_monkey_dart` (ah 40) 10.0, `boomerang` 5.0,
  `glaive` 13.25, Buccaneer harpoon 3.75, Engineer nail 4.75, `bomb_tower_bomb_01` (ah 51, trimmed h 41) 12.75;
  Bomb Tower / Mortar scenes (`SpriteFile`) 5.0.
- A patch that only changes `GraphicName` keeps the radius: merge mode skips the default (`or r13b, [rbp−0x2c]`
  @0x1000b6200). The simulator takes the `GraphicName` from the weapon file that created the task
  (`projectiles._default_radius`, table `bloonsim/data/sprite_sizes.py`; `bloonsim/data/sprites.py` only forwards).

### 5.4 Pierce (CONFIRMED)

`CProjectile::OnCollision` @0x10041a932:
1. Return if pierce == 0, or if OnlyCollidePastCutOff and the projectile has not landed yet (spikes in flight).
2. Clone each collision sub-task and `FireAt(bloon)` **immediately**: damage applies now, the pop resolves next tick.
3. `pierce −= 1`, unless pierce is −1 (infinite). **This happens even when the hit did nothing** (Explosive on Black).
4. `TaskCanDamageBloon` @0x10041ab04: if the bloon is **Lead or frozen**, the damage type is not Juggernaut, and the bloon is immune to it → **pierce := 0** (the projectile bounces off). This ignores `CanPopAllBloons`.
5. pierce ≤ 0 → Terminate if TerminateOnZeroPersists (default true).

Pierce at fire time: `CModifierStack::CalculatePoppingPower` @0x1002b7870 applies `p = trunc(p·a + b)` for each modifier, then `max(p, 1)`.

[VERIFY] Correction to steps 3–4: the decrement and the bounce test sit inside `if (pierce > 0)`, so an **infinite-pierce (−1) projectile never bounces** off Lead/frozen bloons (Maelstrom blades). See §5.10.

**WS9 corrections (CONFIRMED, @0x10041a932, `TaskCanDamageBloon` @0x10041ab04, `FireAt` @0x10041a06c):**
- **Sub-task position.** Each collision sub-task is `FireAt(bloon, projectile GetXY, projectile direction)`, so an
  AoE is centred on the **projectile** (`aoe_center_on_hit = "projectile"`).
- **Bounce.** `TaskCanDamageBloon` runs for **every** collision sub-task. A Damage task (type 2) clears the flag when
  the bloon is Lead (type 0x100) or has the frozen bit (+0x290 & 1), the damage type is not Juggernaut (0x10), and
  `type & immunity != 0`.
- **Pierce.** `if pierce > 0: pierce −= 1; if bounced: pierce = 0`. A pierce of −1 skips both, so an infinite
  projectile never bounces off.
- **Then:**
  - pierce ≤ 0 → if TerminateOnZeroPersists, Terminate and return;
  - otherwise a Once projectile on a MOAB-class bloon gets `AddHit`;
  - then the movement's `OnCollision` runs: GoToTarget retargets (§5.6a). Target clears **its own** target
    (`CTargetMovement+0x48`, not the projectile's `+0x2e8`) and, with ActivateCutOffFromSpotter (`+0x76`), resets
    its distance travelled `+0x6c` to 0 (@0x100411776).
- **ForcePersists.** Skips `CalculatePoppingPower`, so pierce = NumPersists verbatim with no `max(p, 1)`
  (@0x10041a06c–0x10041a0b8: the clamp exists only inside `CalculatePoppingPower`).
- **[merge] Order of the FireAt RNG draws** (@0x10041a14e–0x10041a428): Spread first (+0x2b0, tower RNG +0x330),
  then the movement's `OnWeaponFired` (vtable +0x28 on +0x178; MotionCurve draws its delay here), then
  HasRandomOrientation (+0x2bd), a third draw.

### 5.5 AoE (CONFIRMED)

`CAreaOfEffectTask::FireAt` @0x10039bab0 → `CBloonManager::GetBloonsInRange` @0x100108af6:
- A bloon is included if `dist ≤ Range + HitAddon` (HitAddon, not Radius; inclusive) and it is not popped or inactive.
- Camo is excluded unless `CanHitCamo`. Lead is excluded only if `CanHitLead` is false (default true).
- Bloons are taken in grid order, optionally sorted (strength, then distance travelled; `std::sort`, not stable), up to `MaxTargets`.
- AoE ignores hit memory and consumes no pierce.
- An AoE with `Duration > 0` fires again **every tick**.

### 5.6 Damage (CONFIRMED)

- `CApplyDamageTask::FireAt` @0x100392d60: `dmg = CalculateDamage(Amount)` (`trunc(d·a + b)` for each modifier, integer), then `CBloon::ApplyDamage(dmg, type, canPopAll)`.
- `CBloon::ApplyDamage` @0x100173696:
  1. If immune (`type & immunity`) and not `canPopAll` → nothing.
  2. Apply the DamageMultiplier status, if any (`d·m + a`, float).
  3. `health −= d` (float).
  4. `health ≤ 0` → set the popped flag (`+0x2fc`).

### 5.6a GoToTarget movement (CONFIRMED, WS9)

- **Constructor** @0x1003f96dc: point = (0, 0). It also builds an empty `CBloonTargetingFilter`, which accepts every
  bloon (`CTargetingFilter::Filter` @0x1001609ae with no terms).
- **`OnWeaponFired`** @0x1003f9aca: given a bloon, point = that bloon's position, and `OnCollision` is armed (it
  stores the bloon manager). The target-point argument is ignored. With no bloon, the projectile flies to (0, 0) and
  never retargets.
- **`Process`** @0x1003f9b20:
  - `d = point − pos`. If `0.001 ≥ d·d`: `OnCutOffEnd` then `Terminate`, whatever `DestroyWhenNoTarget` says.
  - Otherwise `dir = d/|d|` and `new = pos + (Speed·dir)·dt`, using the raw movement Speed.
  - If `dir·(point − new) < 0` (overshoot), pos = point; otherwise pos = new.
  - Neither the heading nor the distance travelled changes.
- **`OnCollision`** @0x1003f98da:
  - Candidates: `GetBloonsInRange(pos, NextTargetRange)`. That call is inclusive, adds HitAddon, and skips popped,
    locked and inactive bloons. There is no camo test.
  - It skips underground bloons and `CheckHit` bloons, for any collision type.
  - The nearest bloon by d² wins: best starts at 1e37, the compare is strict `<`, and the first wins ties.
  - Found → point = that bloon's position. None → Terminate if DestroyWhenNoTarget, and the point is kept.
  - This runs **before** HandleCollision rings the bloon just hit. A bloon that was hit but not popped therefore
    retargets itself: the glaive flies to that point and terminates.
  - Ricochet chains continue only through bloons the hit **popped**: the popped flag is set at once, and the
    children spawn later.

### 5.6b DamageSpread / First Strike (CONFIRMED, WS9)

**`CDamageSpreadTask::FireAt`** @0x1006eb370:
- Candidates: `GetBloonsInRange(FireAt position, Range)`, filtered by the weapon's TargetingFilter, plus a camo term
  unless CanHitCamo.
- Sorted with `BloonCompare_StrengthThenDistance` (introsort, not stable).
- `MaxTargets` is read but never used.
- The pool is the raw unsigned `Amount`. No Damage modifier is applied.
- After `ApplyDamageWave`, the task terminates.

**`ApplyDamageWave`** @0x1006eb594 repeats passes over the list while the last pass did something and the pool
is not 0. Each pass handles every bloon in the list:
- **Live bloon** (not locked, active):
  - `d = min(health, pool)`;
  - `ApplyDamage(d, DamageType, canPopAll = false)`;
  - `pool = trunc(pool − d)`.
- **Popped bloon** (not Red, has children, not locked, active):
  - `d = min(first child InitialHealth × GetBloonInitialHealthModifier, pool)`;
  - `ApplyDamage(d)`;
  - add `CMultiLayerDamageEffect(Kill = true, RemoveOnPop = true, 0)`;
  - `pool = trunc(pool − d)`.

The list is fixed, so a bloon popped in pass 1 takes the popped branch in pass 2.

- **INFERRED:** the simulator uses `bloons.initial_health(child, round)` for the health modifier.

### 5.6c ChainTasks (CONFIRMED, WS9)

**`CChainWeaponTask::FireAt`** @0x1003a1632:
- chainId = `GenerateProjID`.
- No bloon → Terminate.
- linger = 0.65.
- Calls `Path(bloon, null, firePos)` NumPersists times.

**`Path`** @0x1003a124a:
1. If the bloon is not in the lit list:
   - every sub-task is cloned and given `FireAt(bloon, bloonPos)`;
   - a non-MOAB bloon gets chainId in its 20-entry ring;
   - the bloon is added to the lit list.
2. `jumps = parent ? parent.jumps : NumJumps`. If `jumps < 0`, return.
3. Push a node `{timer 0, jumps, bloonPos}` at the back of the list.
4. A root (no parent) also gets its own line, and `ProduceNoise(firePos, bloonPos)` runs.

**`Process`** @0x1003a17e0:
- **State 0.** Walk the nodes front to back, including nodes appended during the pass:
  - `timer = dt + timer`;
  - `timer > 0.05` → `Attack(node)`, then erase the node;
  - when the list is empty → state 1.
- **State 1.** `linger −= dt`; `0 ≥ linger` → Terminate.

**`Attack`** @0x1003a0dcc:
- No CWeapon → Terminate.
- Candidates: `GetBloonsInRange(node, CutOffDistance)`, with the weapon filter and the camo term.
  - [fix-chain] CONFIRMED (0x1003a0e0b-0x1003a0ef6): a local `CBloonTargetingFilter` is copy-constructed from the CWeapon's filter (CWeapon = task+0xd8; filter object = weapon+0x1a8, filter at +0x10; both STerm vectors copied at 0x1003a0e2e / 0x1003a0e61). `CWeaponTask::CanHitCamo` false adds exclude term {2, 0x800 Camo, 1} (@0x1003a0ebd). The filter is installed as `CBloonManager+0x48` around `GetBloonsInRange` @0x100108af6 and reset to the manager's own (+0x50) after.
  - The weapon filter is built by `CWeaponFactory::Create`: the weapon's TargetingFilter (`CreateFilterTerms` @0x1000ae1a1) plus exclude term 0x40 IsUnderground unless CanTargetUnderground (+0x199, @0x1000ae1d1-0x1000ae201), as for the weapon's own FindTarget (§4.3). So every Attack hop **skips underground bloons** unless the firing weapon has CanTargetUnderground. No ChainTasks weapon in the data sets CanTargetUnderground or a TargetingFilter (MonkeyApprentice/ChainLightning, MonkeyVillage/EnergyBeacon, TrackPower_LightningBolts, Power/ChainLightning2).
  - The first bloon (`FireAt`) is the parent's target: no range query and no filter in the chain task.
- The **last** candidate that is neither lit nor rung with chainId wins.
- `ProduceNoise(the line's last point, target)` runs.
- Then NumJumps times: `node.jumps −= 1; Path(target, node)`.
- Path fires before it checks `jumps < 0`, so a node with jumps 0 still strikes one more bloon.

**`ProduceNoise`** @0x1003a10a4: when `|end − start|² ≥ 200`, it takes two jittered mid points. Each takes 2 MINSTD
steps of the user tower's RNG (`% 12 − 6` each).

### 5.6d RandomFire (CONFIRMED, WS9)

**Fields** (`ReadTask` 0x1000b262d–0x1000b287e):

| Field | Offset | Default |
|---|---|---|
| OnlyTargetPathLocations | +0x1e0 | |
| OnlyTargetPlacementLocations | +0x1e1 | |
| UseRangeModifier | +0x1e2 | |
| FireFullRange | +0x1e3 | false |
| PlacementTowerType | +0x1e8 | |
| TargetIsWeaponTaskOrigin | +0x1f0 | |
| Range | +0x1f4 | 10 |
| MinimumRange | +0x1f8 | |
| WaitTimeRange | +0x1fc/+0x200 | |

**`FireAt`** @0x10041bfe8:
- One MINSTD step of the owning tower's RNG seeds the task's Lehmer-16807 state (0 → 1).
- `wait = lerp(WaitMin, WaitMax, u)`, with `u = f32(lehmer) × 4.656613e-10f`.
- FireFullRange is cleared when OnlyTargetPathLocations is set. This includes every Spike Factory weapon.
- `0 ≥ wait` → origin = the FireAt position, and `FireSubTasks` runs now.

**`Process`** @0x10041c562:
- While `wait > 0`: `wait −= dt`. When it reaches ≤ 0, origin = the **user tower's current position**.
- The next Process runs `FireSubTasks`, one tick later.

**`GenerateRandomPoint(maxR)`** @0x10041beca:
- `angle = lerp(0, 359, u)` degrees.
- `base = FireFullRange ? maxR : float(lehmer_next mod (int)maxR)`.
- `r = |base + MinimumRange|`.
- Returns `(cos a, sin a) · r`.

**`FireSubTasks`** @0x10041c10a:
- `maxR = (UseRangeModifier ? Mod.TargetRange(Range) : Range) − 15`.
- **Path-only:** up to 102 points with `FindNearestPath(origin + off, tolerance 15, skip underground)`.
  - Nearest point per path. A path wins when `tol > dist`, and tol then shrinks.
  - Found → off = path point − origin, and the tower's previous-target offset = off.
  - None found → if the previous offset's x ≠ −1, `off = previous + (rand()%10 − 5, rand()%10 − 5)`.
- **Placement-only:** up to 31 points with `CanPlaceTower(PlacementTowerType)`.
- Each sub-task gets `FireAt(bloon, origin + off, 0)` with TargetIsWeaponTaskOrigin, else
  `FireAt(bloon, origin, off)`. Then Terminate.

**INFERRED:**
- The previous-target offset starts unset, so the fallback keeps the last random point.
- Simulator routes in start-node order stand in for the path map order.

### 5.6e RayIntersect (CONFIRMED, WS9 + [RE-BLOONS])

- `R = Mod.TargetRange(weapon TargetRange)`.
- Candidates: `GetBloonsInRange(firePos, R)`, with no camo filter and underground skipped.
- The segment runs from `firePos` to `firePos + dir·R`.
- A bloon is hit when `t0·t1 < 0`, `t0 ∈ [0,1]`, or `t1 ∈ [0,1]`. Every bloon hit counts; there is no limit.
- The circle radius is the compound sprite's bounds height × scale, −20 for MOAB-class, else −3.
  - [RE-BLOONS] CONFIRMED (`FireAt` @0x10042e2fd–0x10042e3bb): `r = f32((GetMaxXY − GetMinXY).y + c)`, vtable +0x1a8 / +0x1a0 of the bloon (`CCompoundSprite::GetMaxXY` / `GetMinXY`), `c = −20` (@0x100b0e48c) when type ≥ 0x1000, else −3 (@0x100b0f0e8). `Intersects` @0x10042e65e squares r (quadratic with −4 @0x100b0f0ec). This is the **full** height, not a half.
  - Heights (same bounds machinery as §3.3, `Scale²` × scene height): small bloons `Scale² · 28.5 − 3` (Red 15.24, Black/White 13.03, Pink/Rainbow/Ceramic 25.5). MOAB-class follow the current damage scene (ApplyDamage swaps sprite and bounds, @0x1001737d2–0x100173863): MOAB 89 (undamaged) … 107.25; PROVISIONAL because actor `Flip` and animation timelines are not modelled.
  - Simulator: `engine.bloons.ray_radius`; `ray_intersect_model` None = this rule.

### 5.6f Target (homing) movement (CONFIRMED, WS9)

`CTargetMovement` fields: +0x48 target, +0x54 SeekAngle, +0x58 TurnSpeed, +0x5c Speed, +0x60 dir, +0x68 TargetMode
(ctor 1), +0x6c travelled (ctor 0), +0x70 CutOffDistance (ctor −1), +0x74 TerminateOnNoTarget, +0x75 SeekNewTarget,
+0x76 ActivateCutOffFromSpotter, +0x78 spotter position, +0x80 spotter range² (ctor @0x1004114d8).

- **OnWeaponFired** @0x1004117c2: dir = the fire direction, normalised. With ActivateCutOffFromSpotter and a spotter
  tower (tower+0x148, which `CBaseTower::ProcessWeapon` sets only when the target came from a spotter, 0x1002b329d,
  and clears after the weapon's Process, 0x1002b3280): travelled = −1, spotter position and
  `GetDrawTargetRange()²`. It subscribes to the popped / escaped / upgraded events. Target = the fired-at bloon
  unless SeekNewTarget or `|GetAngleBetweenVectors(dir, bloon − pos)| > SeekAngle`.
- **Events** (dispatched when they happen):
  - popped (@0x100411656): target = event+0x10, the first child or null. `PopBloon` sends it right after
    `ConstructChildren` (0x10010b287), before any child pops;
  - upgraded (@0x100411686): target = the new bloon;
  - escaped → `OnTargetLost` @0x100411792: target = null; travelled = 0 with ActivateCutOffFromSpotter; Terminate with
    TerminateOnNoTarget.
- **OnCollision** @0x100411776: target = null; travelled = 0 whenever ActivateCutOffFromSpotter is set.
- **Process** @0x10041195c:
  1. A stored target that is popped (+0x2fc) or `CheckHit` is cleared. Otherwise it is this tick's target.
  2. Else `FindTarget()` (§5.10). **Its result is used but not stored.** None: Terminate with TerminateOnNoTarget
     (no move), else fly straight.
  3. Turn (float32): `lim = DegToRad(TurnSpeed·dt)` (`(d·π)/180`, @0x1007db0ff); `want = atan2f(target − pos)`;
     `cur = atan2(dir)` (double → float) plus 2π if negative; `diff = WrapAngle(want − cur)` (loops at ±π,
     @0x100412320); `delta = lim < diff ? lim : max(−lim, diff)`; `dir = (cosf, sinf)(WrapAngle(cur + delta)) · |dir|`.
  4. `s = Mod.ProjectileSpeed(Speed)·dt`. travelled ≥ 0: `travelled += s`; else, with ActivateCutOffFromSpotter,
     travelled = 0 once `range² ≥ |spotter − pos|²` (position before the move).
  5. `pos += s·dir`; `SetDirection(dir)`.
  6. CutOffDistance > 0 and travelled ≥ it: OnCutOffEnd, then Terminate.
- `GetDrawTargetRange` @0x1002b373a: UseDefaultRangeCircle (tower+0x168) → `Mod.TargetRange(DefaultRangeSize)`;
  else the largest `Mod.TargetRange` over the enabled slots whose weapon is not ManuallyFired (+0xf7) and has
  ShowRange (+0x19a, default true).

Code: `engine/projectiles._move_target`, `homing_event`, `SideState.homing`; `engine/weapons.draw_target_range`.
Tests: `tests/ws9/test_ws9_homing.py`.

### 5.6g Bloon Trap: RBEProjectile and TrapBloon (CONFIRMED, WS9)

**RBEProjectile** (`CRBELimitedProjectile`, ReadTask type 0x1f 0x1000b5a07–0x1000b5d1f, ctor @0x10038d6be). On top of
the CProjectile keys: MaxRBE (uint, +0x318), MinRequiredPathTraversal (float, +0x338) and its own TargetingFilter
(+0x350). The captured RBE (+0x328) starts at 0. FireAt @0x10038de66 = `CProjectile::FireAt` plus a collectable UID.

**OnCollision** @0x10038deb2 replaces the base one (no pierce, no bounce test):
1. captured ≥ MaxRBE → Terminate.
2. `MinRequiredPathTraversal > f32(distance / path length)` → skip (an equal value passes).
3. Its own filter rejects → skip.
4. `rbe = (uint)trunc(f32(f32(TrueRBE + health) − maxHealth))`, with `GetTrueRBE` @0x1001729a0 = type RBE −
   trunc(type InitialHealth) + trunc(max health). `remaining = MaxRBE > captured ? MaxRBE − captured : 0`, taken
   before the add; `captured += rbe`, **no clamp**.
5. Every collision task is cloned and fired at the bloon from the projectile position. A Damage with
   InformDamageFromParentTask (+0x1e0, ReadTask 0x1000b3a6b) first gets `Amount = min(rbe, remaining)`.
6. captured ≥ MaxRBE → Terminate (0x10038e0cf). Otherwise a Once projectile records a MOAB-class bloon (+0x210), then
   the movement's OnCollision. The generic HandleCollision rejections and the non-MOAB ring write still apply.

**Terminate** @0x10038e23c replaces the base one: every on-terminate task is fired at the projectile, a Collectable
first getting MoneyRange = (captured, captured). So the trap pays `trunc(captured · CollectableIncomeMul)`, which can
exceed MaxRBE because the last bloon counts in full (the tower-RNG draws still happen, §6.4a).

**TrapBloon** (`CTrapBloonTask::FireAt` @0x10037e742; RemovesBloon +0x1d8, ReadTask 0x1000b2a0a, default false). With
a bloon, a user tower and RemovesBloon: `tower->IncPopCount(file RBE)` (@0x1002b1bc8, parent tower first), bloon
+0x2f8 = 1 (locked), +0x2fd = 0 (meaning open: knob `trap_bloon_flag_2fd`), `ApplyDamage(f32(RBE · 2000.0f)`
(@0x100b1d838), Plasma, ignore immunity), Terminate. The Bloon Trap applies MultiLayerDamage Kill first, so the bloon
pops without children.

Data (`BloonTrap.weapon`): MaxRBE 250, NumPersists −1, CollisionType Once, MOAB/BFB/ZOMG excluded; collision tasks
[MultiLayerDamage Kill, TrapBloon, 2 Effects]; terminate task a ClickOnly Collectable (Duration 15,
GivesCashWhenExpired, BonusMultiplierForManualCollection 0.1) whose subtask RestoreAmmo SlotIndex 3 refills the trap
weapon.

Code: `engine/projectiles._rbe_on_collision`, `terminate`; `engine/tasks/special.trap_bloon`; `tasks/core.damage`.
Tests: `tests/ws9/test_ws9_trap.py`.

### 5.7 Status effects (CONFIRMED)

- **One effect per type.** `CBloon::AddStatusEffect` @0x100172b26 handles a re-application of the same type as follows:
  - if `AllowTimeRemainingOverride` is set, the remaining time is reset to the new duration (this **can shorten** it);
  - otherwise the new effect is discarded.
  - Statuses never stack.
- **Application** (`CApplyStatusEffectTask::Apply` @0x100395b16):
  - Duration and SpeedScale pass through the modifier stack.
  - `force = (CanPopAllBloons && non-MOAB) || IgnoreImmunity`.
  - Diminishing returns: `duration × base^n`.
  - **`PercentageChance` is rolled only in the MoveToPath and TempestTornado branches** (tower RNG). No roll was found for any other status: UNKNOWN whether any other status honours it.
- **Freeze** (`CIceStatusEffect::Apply` @0x1001daffa): the bloon stops moving and **Piercing is ORed into its immunity mask** (restored on removal). Fire, Explosive, Plasma etc. still damage it, and sharp projectiles lose all pierce on it (§5.4).
- **Glue** (`CGlueStatusEffect::Process` @0x1001d8766), **DoT** (@0x1000900d6), **Napalm** (@0x1001ea00e):
  - 1 typeless damage per `DamageRate` period, at most one tick of damage per frame; the timer carries over.
  - On a copy (children of a pop, and a regrown bloon, §3.5): Glue's DoT timer restarts at 0 (`GetCopy` @0x1001d894e); DoT (@0x100090058) and Napalm (@0x1001e9f82) keep theirs.
  - DoT is removed beyond RangeFromTower.
  - Napalm's threshold is `rate − 0.0001`.
- **Stun:** the timer only; `CBloon::Process` stops the movement.
- **Removal** ([fix-popremove] CONFIRMED). `Remove` (vtable +0x28) runs in three cases:
  - expiry in `CBloon::Process`;
  - `RemoveStatusEffect(mask)` @0x100172cb4;
  - `ClearStatusEffects` @0x10017270c: on a pop and on a regrow `(true)` drops the last-layer effects; `DeleteBloon` `(false)` drops everything left, after a pop, a regrow or a leak (§3.3).

  The per-class bodies and which of them matter are listed in §3.3. **Weapon statuses** (`CWeaponStatusEffect`: IceShards slot 3, ViralFrost slot 4):
  - `Apply` @0x1001f8f70: skipped when expired or MaxReapplies is 0. It records "popped at Apply" (+0x94), then either spends ApplyDelay or fires on FireOnApply (when not popped, and spends a reapply). RemoveOnLastApply expires the effect at +0x6c = 1.
  - `Process` @0x1001f90c0: MaxReapplies 0 → expired; FireNormal fires every tick.
  - `Remove` @0x1001f9108: see §3.3.
- Slows multiply (§3.1). CrippleMOAB lasts ×0.35 on a ZOMG. StrongGlue on MOAB-class: duration ×0.5, speed scale ×1.33 or ×1.2.
- A 0-duration MultiLayerDamage status carries damage only if it is applied *after* the Damage task on that hit (INFERRED from `CMultiLayerDamageEffect::Apply` @0x1001e92aa and the removal order).

### 5.8 Bloonchipper: ReturnToSender, BloonStore, BloonChipperSuck, ShredBloon, MoveOnCurve (CONFIRMED, WS4b)

Static reading of the functions below (done by WS4b before the project stopped reading the binary; the values below are
the only source for `bloonsim/engine/status.py` §5.8 code). Status vtable: `+0x18` GetType, `+0x20` Apply, `+0x28`
Remove, `+0x30` Process, `+0x40` CalculateBloonSpeed. CProjectile vtable: `+0x1b0` Terminate, `+0x1b8` OnCutOffEnd,
`+0x1f8` OnCollision.

**Bloon engine flags.** `+0x2f8` "locked": `CBloon::Process` @0x100173012 returns at once (no status ticks, no regrow,
no move); targeting, `HandleCollision` and `GetBloonsInRange` (0x100108db1–0x100108dd2, which also tests `+0x2fc`
popped and requires `+0x2f9`) skip it. `+0x2f9` "active". `+0x2fa` (like `+0x2fb`) stops movement for the tick.
`CBloon::AddStatusEffect` @0x100172b26 calls Apply on insertion (an override only resets `+0x18 = new +0x14` and the
expired flag). `CBloon::Process` erases a status whose expired flag `+0x58` is set, after its speed contribution and
after calling its `Remove`; `std::map` iteration then continues with the next higher bit, so a status added by that
`Remove` with a higher bit is processed in the same tick. `RemoveStatusEffect(mask)` @0x100172cb4 calls `Remove` and
erases every matching status.

**ReturnToSender** (`CReturnToSenderMovement`, 0x1004034d4–0x100403da2; fields `+0x48` Speed, `+0x4c` ReturnSpeed,
`+0x50` direction, `+0x58` origin, `+0x60` returning, `+0x68` target, `+0x70` TargetShouldFaceWeapon (MOAB sprite
rotation only), `+0x72` StartOnTarget, `+0x74`/`+0x78` radii with flag `+0x71`):
- `OnWeaponFired` @0x100403814: origin = the projectile's spawn position; target bloon `+0x2f8 = 1` (locked). With
  StartOnTarget: the projectile is moved onto the bloon, `CProjectile::OnCollision(bloon)` runs its collision tasks at
  once, then `ReturnToOrigin` @0x10040398c: direction = normalize(origin − pos), returning = 1.
- `Process` @0x100403a9a: no target → Terminate. Not returning: direction = normalize(target − pos) every tick. Step =
  direction × (returning ? ReturnSpeed : Speed) × dt (float32); pos += step. Returning: `PullTarget` @0x100403c0a moves
  the bloon by the same step and puts it on the origin once `dot(origin − pos, step) <= 0`; `HasReachedOrigin`
  @0x100403c9e: `dot(origin − pos, direction) <= 0` (flag `+0x71`: distance² <= `+0x74`²) → (no StartOnTarget:
  OnCutOffEnd) Terminate. Out: `HasReachedTarget` @0x100403d22 (distance² <= `+0x78`² or dot <= 0) → ReturnToOrigin.
- Popped / escaped / upgraded target → `OnTargetLost` → Terminate. `CProjectile::Terminate` @0x10041acea fires the
  terminate tasks at the projectile's target bloon.

**BloonStore** (`CBloonStore`, a CWeapon; store vector `+0x1e0`, cap `+0x1f8` = BloonStoreCap):
- `CanFire` @0x100356196: false while any stored bloon is MOAB-class; else Σ(Ceramic 3, other 1) < cap.
- `Process` @0x100355d60: like `CWeapon::Process` (§6.1) except: the wind-up fires only when `timer >= FD'` **and**
  CanFire (otherwise it keeps waiting in wind-up); at that moment the current target is pushed into the store, then
  Fire + EnterCooldown. Idle begins firing only while CanFire.
- A bloon leaves the store on CBloonPoppedEvent, CBloonEscapedEvent or CBloonLeftStoreEvent (all occurrences).
- The default cap (no `BloonStoreCap` key) is the constructor's: not read (`UnknownsConfig.bloon_store_default_cap`).

**BloonChipperSuck** (0x100187dfc–0x100187f1f): type 0x8000000, empty Apply/Remove/Process (a marker; no duration).

**ShredBloon** (`CShredBloon(duration, rate, amount, multi)` @0x1001bdb58: `+0x14 = +0x18` duration, `+0x98 = +0x9c`
rate, `+0xa0` timer, `+0xa4` elapsed, `+0xa8` layers, `+0xac` amount, `+0xb0` multi, `+0xc0` accumulated distance):
- `Apply` @0x1001bdda8: RemoveStatusEffect(0xC000031: Ice, MoveToPath, TempestTornado, VacStatus, BloonChipperSuck);
  bloon `+0x2fa = 1`, `+0x2fb = 0`, `+0x2f8 = 0`, `+0x2f9 = MOAB-class`; with a user tower the bloon is put on the tower.
  If rate > remaining: 0 layers. Else Ceramic: layers = trunc(health), remaining = layers × rate, amount = 1; MOAB:
  rate = max(rate, 0.4), 2 layers, amount 100, remaining 2 × rate; BFB/ZOMG: rate = max(rate, 0.4), 6 layers, amount
  65, remaining 6 × rate (constant 6.0 @0x100b112d0); other types: 1 layer, remaining = rate.
- `Process` @0x1001be28a: remaining −= dt; elapsed += dt; remaining < 0 and 0 layers → expired. If rate >= 0, not
  expired and layers > 0: timer += dt; at timer >= rate − 0.0001: layers −= 1, timer −= rate, (multi and non-MOAB: add
  `CMultiLayerDamageEffect(false, 0, true)`), `ApplyDamage(amount, Plasma 0x8, canPopAll false)`; a popped MOAB-class
  bloon with a user tower sets layers = remaining = 0. Always: distance += GetBloonSpeedWithModifiers × dt.
- `GetCopy` @0x1001be206: new effect (duration, original rate, current amount, multi) keeping the remaining time; its
  Apply on the child then usually finds rate > remaining (≈ 0 at the pop) → 0 layers → it is spat out next Process.
- `Remove` @0x1001be532 (not for a popped bloon): CBloonLeftStoreEvent; `+0x18 = 1`, `+0x2fb = 0`, `+0x2f8 = 0`,
  `+0x2f9 = 1`; RemoveStatusEffect(BloonChipperSuck); AddStatusEffect(MoveOnCurve(0.8, MOAB-class ? 0.75 ×
  accumulated distance : 0)).
- Tower removed (`HandleEvent(CTowerRemovedEvent)` @0x1001be4e8): expired, layers 0, remaining 0.

**MoveOnCurve** (`CMoveOnCurveStatusEffect(duration 0.8, dist)`, 0x100185fb2–0x1001865ac; `+0xbc` elapsed, `+0xc0` dist):
- `Apply` @0x10018610a (only with a user tower): path distance += dist; end = path position there;
  RemoveStatusEffect(BloonChipperSuck); two tower-RNG MINSTD steps, u = state × 2⁻³¹: r1 = lerp(60, 100, u1),
  a = lerp(−40, 40, u2) (`MATHS::lerp(a, b, t) = a + (b − a)·t`); with the tower rotation `rot` (degrees, `+0xbc`;
  `CWeapon::RotateToFaceTarget` @0x10036cee6 sets it to atan2(dy, dx)·180/π + 90 toward the target): P0 = tower +
  30·(cos, sin)(rot + 180 − 90), P1 = tower + sqrt(r1² + 25)·(cos, sin)(rot + 180 − 90 + a), P2 = P3 = end; the bloon is
  placed at the curve point for elapsed/0.8; `+0x2fa = 1`.
- `Process` @0x100186500: remaining −= dt; elapsed += dt; remaining < 0 → expired; position = curve(elapsed / 0.8).
- `Remove` @0x100186562 (expired, not popped): RemoveStatusEffect(BloonChipperSuck), `+0x2fa = +0x2fb = 0`.
- `CCubicBezier` (@0x100705f46, @0x100706266, @0x1007061f0): B(t) = u³P0 + 3u²tP1 + 3ut²P2 + t³P3 (float32); a
  300-entry cache of B(i/300), i = 0..299; GetValue(t) returns entry trunc(299 · clamp(t, 0, 1)) (no interpolation).

**WS9 additions to §5.8 (CONFIRMED):**
- `BloonStoreCap` default **10**: the `CBloonStore` constructor sets +0x1f8 = 10 (@0x100355791); only
  `CWeaponFactory::ApplyUpgrade` (@0x1000bbc7f) reads the key; `CBloonStore::Clone` (@0x100356316) copies neither the
  cap nor the stored bloons.
- `CReturnToSenderMovement` constructor (@0x100403550): +0x74 = 1.0 (origin radius, only with flag +0x71, which is 0),
  **+0x78 = 10.0** (target-reached radius: `distance² <= 100` or the dot test).
- Projectiles default `RemoveOnRoundEnd` = false (both `CProjectile` constructors), so the grab survives round end.
- Tower rotation +0xbc is written only by `CWeapon::RotateToFaceTarget` @0x10036cee6 (direction to the live target in
  degrees + 90), called at BeginFiring and on every wind-up tick, from `CWeapon` and `CBloonStore`, while tower+0x261 is
  set (`CBloonStore::Process` @0x100355e1d writes `CanFire()` there every tick) and the mode is not ManualActive.
  INFERRED (not modelled): a weapon +0x12c test and a cooldown threshold (@0x100b10814) that also clear +0x261.
- A sold chipper: the shred keeps its tower pointer, which keeps the tower object alive (@0x1001f33dc; towers are
  freed when unreferenced, @0x10016d408). `CShredBloon::Remove` then adds the normal `MoveOnCurve` from the sold
  tower's last position and rotation, with two draws from its RNG.
- `CMultiLayerDamageEffect(bool kill, float duration, bool removeOnPop)` @0x1006eb8bc: +0x74 = kill, +0x18 = duration,
  +0x75 = removeOnPop, NumPersists 1000. The shred builds `(false, 0, true)`, so +0x74 is **false** for it. From a
  StatusEffect task the arguments are `Kill` (+0x21c) and `RemoveOnPop` (+0x2ab, default **true**)
  (@0x100396655). `CBloonManager::Process` @0x10010bb69 drops MultiLayerDamage from new children whose copy has +0x75.
  `Apply` @0x1001e92aa expires at once when health >= 0 and duration <= 0.

### 5.9 Path-motion and holding statuses, diminishing returns (CONFIRMED, WS9)

`CApplyStatusEffectTask` (parse 0x1000b2a75–0x1000b3125, ctor @0x1003957c4): `PercentageChance` +0x214 default **1.0**;
`Kill` +0x21c; `RemoveOnPop` +0x2ab default true; `DiminishingReturnsDur/Mult/Max` +0x29c/+0x2a0/+0x2a4 (defaults
0 / 1.0 / 0). `Apply(bloon)` @0x100395b16: TargetingFilter, then `dur = Mod.StatusDuration`, `scale =
Mod.StatusSpeedScale`, a switch on the type that builds the effect, the diminishing-returns block, `SetUserTower`,
`AddStatusEffect(effect, force, AllowTimeRemainingOverride)`. Types with no branch (Misdirection 0x20000000,
0x40000000, unknown names) create nothing and draw no RNG.

`CBloon::AddStatusEffect` @0x100172b26: immune and not forced → dropped. Type already present → with override (and not
immune-unforced) the existing effect gets `+0x18 = new+0x14` and `+0x58 = 0`; the new one is always deleted and
`Apply` does not run again. Otherwise insert, `Apply()`, OR the type into +0x290.

**PercentageChance** is read only in the MoveToPath (0x10) and TempestTornado (0x20) branches (0x100395dec,
0x10039650a): one MINSTD step on the user tower, `u = f32(state) * 4.656612873e-10f`, effect created iff
`chance >= u`. The step is taken on every hit (default chance 1.0), also when the effect is then dropped. Every other
status ignores the key (`percentage_chance_other_statuses = "ignore"` CONFIRMED).

**MoveToPath / TempestTornado** (`CMoveToPathStatusEffect` ctor @0x1001e25a8; Tornado is a subclass with the same
Apply/Process/Remove, vtable @0x100bf7938): built as `(mask 0x43, (0.6, 0.9), layer 2, speed 0)` @0x100396534 /
`(0x43, (0.4, 0.7), 2, 0)` @0x100395e16. The JSON `Duration` is not used. NumPersists −1 (never lost on pop). +0x10 = 1
("stop path movement").
- `Apply` @0x1001e26da, first time: pos = bloon position; `SelectTargetLocation` @0x1001e2754: one user-tower MINSTD
  step, `f = lerp(min, max, u)`, **bloon distance = f32(f × distance)** (written at once), target = path position at
  the new distance, `dir = normalize(target − pos)`. Then `RemoveStatusEffect(0x43)` (Ice, Glue, Stun) and SetXY(pos).
  So a successful application takes two tower-RNG steps.
- `Process` @0x1001e28fe: speed 0 → `CBloon::GetBloonSpeed()` (no statuses, no late ramp) is stored in +0xa4, **but
  this tick moves with the old 0**: xmm2 (+0xa4) is saved around the call (0x1001e2925 / 0x1001e292e) and the motion
  multiplies the restored value (0x1001e2946). So every speed-0 effect (Distraction, Tornado, each `GetCopy`) holds
  the bloon still on its first Process; [fix-place] real trace swamp m1 slot 1 ticks 10102-10105. Then
  `pos += (dir × speed) × dt`; arrival when `(target − pos)·dir <= 0`: SetXY(target), expired.
- `CBloon::Process`: a live effect with +0x10 suppresses `UpdateMotion`; in the arrival tick it is expired and erased, so
  the bloon moves from the reduced distance that tick. The bloon stays targetable and hittable while flying.
- `Remove` @0x1001e29ba: `+0x2fa = +0x2fb = 0` unconditionally. `GetCopy` @0x1001e285e: a new effect (range not
  copied, layer 2, speed 0), then copies +0x68, the status's **own** pos / target (+0x74..+0x83), dir (+0x84),
  initialised (+0x8c), mask (+0x98) and the user tower; the child's Apply skips the target selection (no RNG) and
  SetXY's the child to that pos. On a pop the parent's first Process (before PopBloon, §2.1) has not moved it, so the
  child appears exactly where the parent was distracted and holds one more tick (its own first Process).
  [fix-place] Swamp m1 tick 10101: Blue 3881 distracted and popped at (376.50, 173.56); Red 3886 there at 10102 and
  10103, 1.05 px on at 10104, arrived at 10105 (`tests/verify/test_move_to_path_pop_trace2.py`).

**VacStatus** (Bloonchipper SupaVac; `CVacStatusEffect` @0x1001c52ce, `(duration, persists)`, +0x10 = 1):
- `Apply` @0x1001c54f2: needs a user tower; pull vector `v = normalize(bloon − tower) × 2 × PlacementRadius` (+0x218;
  chipper 8 → 16); `RemoveStatusEffect(MoveOnCurve)`; `rem = max(0, duration − timer of the tower's last weapon
  slot)`; hold = rem (BFB `min(0.5·dur, rem)`, ZOMG `min(0.25·dur, rem)`); hold 0 → expired, `ReleaseBloon((1, 1))`;
  else remaining = rem + 1.0.
- `Process` @0x1001c57f0: return if expired; remaining −= dt, hold −= dt, expired at remaining < 0; released → +0x10 = 0;
  hold < 0 → `ReleaseBloon((0.95, 1.0))`; else target = tower + v: arrived → one tower-RNG step,
  `f = lerp(−1, 1, u) × 50 × dt`, SetXY(target + (f, f)); not arrived → `|d|² > 5` ? step 50·dt toward it : arrived.
- `ReleaseBloon(range)` @0x1001c56dc: add `MoveToPath(0x43, range, layer 4, speed 50)` (force, no override; its Apply
  draws one RNG step), detach, released = 1. Popped (event before ClearStatusEffects, so the MoveToPath is copied to
  the children) and tower-removed both release with (1, 1).

**HoldBloon** (only `TowerPower_Snipe`): `Apply` @0x1001249b6 `+0x2f9 = 0`, `+0x2fa = 1`; `Remove` @0x100124a40 restores
them; `Process` is empty (never expires by time).

**Misdirection** is a marker `CEffectStatusEffect(0x20000000, −1, −1)` added only by `CTransferGameTask`; it pauses regrow.

**Diminishing returns** (0x1003967b2–0x10039697e), only when `DiminishingReturnsDur > 0`:
`n = DR ? DR.count[type] : 0` (DR = the bloon's `CDiminishingReturnsStatusEffect`, type 0x40000000); `n >= Max` →
dropped; `remaining = remaining × powf(Mult, n)`; an existing effect of the type with `remaining >= ` that → the new
one is dropped (n unchanged); else `RemoveStatusEffect(type)`, create DR(Dur) if absent (NumPersists 1, force),
`AddType(type, Dur)` @0x1006780a8 (timer = max(timer, Dur), count += 1 (1 when new), DR remaining/duration raised to
Dur), then add normally. `Process` @0x100677fa2: each type timer −= dt, erased with its count when < 0; DR remaining −= dt,
expired at <= 0. Ice (1.43 s, Dur 1.5, Mult 0.5, Max 3): 1.43, 0.715, 0.3575, then refused while the window lasts.

**StrongGlue on MOAB-class** (MOAB, BFB, ZOMG): duration ×0.5; StrongGlueTop SpeedScale ×1.33 (0x10039672c,
@0x100b1e2a4), StrongGlueBottom ×1.2 (0x10039623f, @0x100b0dfc0).

---

### 5.10 Tower verification pass: projectile/MultiFire details (CONFIRMED, [VERIFY])

Found while checking each tower against the binary (the `tests/verify/` tests measure them).

**Default projectile radius.** `CWeaponFactory` ReadTask 0x1000b61d1–0x1000b6241: a Projectile without `Radius` gets `0.5 · GetSpriteInfo(GraphicName)+0x2c`. `+0x2c` is `|frame height · sprite scale|` (GetSpriteInfo 0x1008ea1f9–0x1008ea216; CreateSpriteInfoFromElement @0x10091c1d8). The scale is 0.5 for the InGame atlas (GetSpriteScale table @0x100b463c0). So radius = frame height px / 4. **[merge] Correction:** the height is the *untrimmed* `ah`, not the trimmed `h`: GetSpriteInfo overwrites `+0x2c` with `|ah · scale|` on its exit path @0x1008eae87 (§5.3a); only `bomb_tower_bomb_01` differs (12.75, not 10.25). With no graphic, the radius is 5.0 (@0x100b0e490). The GraphicName is the one in the task's *weapon file* (an upgrade that only changes other fields keeps it). Values come from `bloonsim/data/sprite_sizes.py`, for example: dart 10, tack 5.75 (Tack has `Radius 1`), boomerang 5, glaive 13.25, Maelstrom blade 9.

**Collision cell range.** `HandleCollision(CProjectile*)` 0x10010c5c9–0x10010c77e scans columns `floor((x−r)/cw)−1 … floor((x+r)/cw)+1` and rows likewise, clamped to 0..23 / 0..15, where r is the projectile radius.

**Order inside one hit** (`HandleCollision(CBloon*, CProjectile*)` @0x10010c8e4):
- `CollidesOnlyWithTarget` rejects only when the projectile has a target.
- Otherwise `OnCollision` runs first. Then, for CollisionType Once, a non-MOAB bloon's ring gets the id, **even when OnCollision did nothing**. For example, an `OnlyCollidePastCutOff` spike in flight still marks the bloons it passes, so after landing it does not hit them.
- MOAB-class bloons go into the projectile's own list inside OnCollision, after the pierce step.

**OnCollision** (@0x10041a932):
1. Return if pierce == 0, or if the projectile is in flight and has not landed.
2. Fire the sub-tasks.
3. Only if `pierce > 0`: decrement it, then run the Lead/frozen bounce test (→ 0), then at ≤ 0 Terminate if TerminateOnZeroPersists. Infinite pierce skips all of this.
4. Run the movement's OnCollision (GoToTarget retarget).

**MultiFire** (`CMultiFireTask::FireAt` @0x100417c10, `FireShots` @0x100417dc4):
- Base angle = the aim direction if AimAtTarget, else **0° (screen +x)**. Offsets `(x, y)` are always rotated by the base angle (their parse-time `atan2(y, x)` is added).
- Shot k of child i: angle = base + InitialOffset + (i·nChildren + k)·AngleIncrement.
- A FireCount modifier changing the count to m ≥ 2 respreads the increment: `inc · n0/(m−1)`.
- `MarkIDForProjectiles`: all shots of one volley share a fresh hit id, written into the target's ring (non-MOAB) or into the projectiles' MOAB lists. Bomb frags and Ice shards rely on this.
- `AcquireTarget` (Rocket Storm): each shot takes the closest bloon within weapon range of the spawn point that this volley has not picked yet; with no bloon left, the volley stops. `AimOffsetsAtTarget`/`AcquireTarget` re-aim each shot from its spawn point.
- ShotDelay ≥ 0: shot 0 now, the rest one at a time from a single carried timer (Process @0x10041826c).

**Spread** (FireAt 0x10041a1d0–0x10041a23e): `deg = f32(r / f32(2³¹/s)) + (−0.5·s)`, all in float32.

**ForcePersists** (FireAt 0x10041a06c): the PoppingPower modifier is skipped. Pierce = NumPersists.

**Forward** (`CForwardMovement::Process` @0x1003f4f3e, ctor 0x1003f4d6c):
- Defaults: CutOffDistance −1 (none), TerminateOnCutOffEnd true.
- Speed comes from `CalculateProjectileSpeed` (modifier slot +0x78) and the cut-off from `CalculateProjectileCutOff` (+0x48). These are the RangeBoost / Tower Blindness / Cripple power hooks.
- Each step: `f32(f32(spd·d)·dt)`, then KeepOnScreen, `travelled += |Δ|`, cut-off check (only when cut-off > 0), then `Speed *= SpeedDecay`.
- With TerminateOnCutOffEnd false, the projectile **keeps flying** after the cut-off until its lifetime ends. Dragon's Breath: speed 185, lifetime 0.4 s, so about 74 u instead of stopping at 25.

**OnCutOffEnd** (0x10041abde): CollisionType None fires **all** sub-tasks; TasksToProcessOnTerminate is not consulted. Not yet applied in the sim.

**GoToTarget** (`Process` @0x1003f9b20, `OnCollision` @0x1003f98da):
- Each tick: d = point − pos. If `|d|² ≤ 0.001` → OnCutOffEnd + Terminate. Otherwise step `speed·dt` along d/|d`, snapping onto the point if the step passes it.
- [merge] Correction: there is always a point. Without a fired-at bloon it is the constructor's (0, 0) (ctor @0x1003f970a, OnWeaponFired @0x1003f9adc), so the projectile flies to the screen origin (WS9, §5.6a). Process changes neither the heading nor the distance travelled.
- Retarget: `GetBloonsInRange(pos, NextTargetRange)`, skipping bloons CheckHit reports; the nearest wins. The bloon just hit is not in its ring yet, so a survivor can be picked again. None found → Terminate if DestroyWhenNoTarget, else keep the old point.

**CWeapon::Fire** @0x10036db8e: each root task gets `FireAt(launch pos, dir, target)`, where:
- dir = target − tower launch position;
- with no target, the stored last direction (+0xd0);
- if the weapon has a launch offset, the weapon launch position is used instead;
- flag +0xf4 means dir = the tower rotation angle (+0xbc) plus a constant.

**CircleToLine** (0x1006ea544): matches the sim.

**CProjectile::Terminate** (0x10041acea): fires only the explicit `TasksToProcessOnTerminate` list. If `OnlyFireTerminateTasksOnZeroPersists` (+0x2a2) is set, it fires them only when pierce == 0. Then it sets the dead flag (+0xf0). There is no "payload already fired" guard: a CollisionType None projectile with an explicit terminate list would fire both at OnCutOffEnd and at Terminate. The sim's single-payload model gives the same result for every file in the data (Cluster Bombs, Cleansing Foam: no lists; Bloonchipper: ReturnToSender, no cut-off).

**MotionCurve** (`CMotionCurveMovement::OnWeaponFired` @0x1003fcbdc, `Process` @0x1003fcd82; `CCubicBezier` UpdateCache @0x100705fae, GetPointAtValue @0x1007061f0, GetValue_internal @0x100706266, Rotate @0x100706382, Scale @0x100706634, ctor @0x100705f46):

At fire:
1. If the tower's hand flag (+0x33e, toggled by the upgrade screen's "switch hand" button, default 0) is set, run SwitchHand: mirror every curve (y → −y) and negate AngleOffset.
2. Origin = the spawn point.
3. Rotate every curve by `atan2(fire dir)` (+2π when negative) + AngleOffset, in radians, each point in polar form. Rotation is always on (+0x4d = 1, not read from the data).
4. Scale every curve by `|fire dir|` if ScaleCurvesByDirection (+0x4e, default true). The boomerang files set it false.
5. **One tower-RNG draw always** (@0x1003fcd15): `delay = r · 2⁻³¹ · RandomDelay`.

Bezier cache: points B(i/300) for i = 0..299 (t never reaches 1), each paired with a running sum of `| |B_i| − |B_(i−1)| |`, starting from |B_−1| = 0. `GetLength = sum[299] − sum[0]`: the change in **distance from the curve origin**, not the arc length. `GetValue(t)` returns the cached point at index `trunc(299·clamp(t))`.

Each tick:
1. If `delay > waited`: `waited += dt` and return.
2. `s += Speed·dt` (no modifier).
3. If past the last curve: `loops += 1`. If `loops < CalculateMotionCurveLoops(1)` (always 1, since no data modifier exists), loop with a new hit id. Otherwise OnCutOffEnd (landed; CollisionType None fires its payload), then Terminate if TerminateAtEndOfCurve. This branch repeats every tick for a surviving projectile.
4. Else `t = s/L`. If t < 1: `pos = origin + cache[trunc(299t)]`. If t ≥ 1: `s = 0`, move to the next curve, and **do not move this tick** (the remainder is dropped).

Consequences:
- A boomerang disappears at its last sample, about 18 u from the hand.
- Spike Factory spikes land on the tick after t reaches 1, at their last sample. The [0, .9, 1, 1] curve eases them out.
- MOAB-SHREDR spikes (no OnlyCollidePastCutOff, TerminateAtEndOfCurve false) stay where they land. The old sim looped them back to the tower.

**Collision sub-task position and the AoE centre** (`CProjectile::OnCollision` 0x10041a9a4–0x10041aa17, `CAreaOfEffectTask::FireAt` @0x10039bab0). Each collision sub-task is cloned and fired with `FireAt(projectile position, projectile direction, bloon)`, followed by `TaskCanDamageBloon` for that sub-task. An AreaOfEffect centres on the position it is given, so a Bomb explodes where the **bomb** is (up to r_proj + r_bloon from the bloon), not on the bloon. The knob `aoe_center_on_hit` is now CONFIRMED as "projectile".

AoE details:
- Camo bloons are excluded unless the AoE task's CanHitCamo is set; Lead is excluded unless +0x1f1 is set.
- The range is `Mod.TargetRange(Range)` when +0x1f0 is set, otherwise Range.
- With +0x1f2, the bloons are sorted by `BloonCompare_StrengthThenDistance`.
- Firing loops over **sub-tasks on the outside, bloons on the inside**: every bloon gets the first sub-task before any bloon gets the second. Each child gets `FireAt(centre, dir, bloon)`.
- At most MaxTargets bloons are hit (unsigned compare: −1 means all, 0 means none).

**RotateAroundTower** (Glaive Lord; `CRotateAroundTowerMovement::OnWeaponFired` @0x10040fd06, `Process` @0x10040fdb0). The fields are +0x14 angle, +0x18 Offset, +0x1c Speed, +0x20 InitialAngle and +0x24 TerminateOnCompletedRevolution. Angles use **game degrees: 0 = screen +x, clockwise**. The old sim used 0 = up, which put the glaives 90° out of phase.
- At fire: `angle = InitialAngle` (+360 for a left-handed tower); `pos = tower + Offset·GetVector2FromAngle(angle, 1)`.
- Each tick: `angle += Speed·dt·(+1 right hand / −1 left hand)`, then pos is recomputed from the tower's current position.
- TerminateOnCompletedRevolution terminates the projectile once `angle ≥ InitialAngle + 360` or `angle < InitialAngle`.
- With no tower, the projectile runs OnCutOffEnd and then terminates.

**Harpoon** (MOAB Takedown; `CHarpoon`: FireAt @0x1003c7ecc, OnCollision @0x1003c8056, OnCutOffEnd @0x1003c8200).
- FireAt stores the fired-at bloon as the harpoon target (+0x320). With no bloon, the harpoon terminates at once.
- **OnCollision fires no sub-tasks.** It only does the pierce decrement (no bounce test) and the MOAB hit list, then calls the movement's OnCollision.
- When the ReturnToSender movement reaches its origin, it calls OnCutOffEnd. **All** sub-tasks then fire on the target (Damage 20000 Plasma, then MultiLayerDamage Kill), followed by Terminate. If the target is gone, the harpoon just terminates.
- The old sim fired the sub-tasks on every bloon the harpoon touched, so 20000 damage reached bystanders, and it never damaged the dragged target.

**Tower hand** (`CBaseTower+0x33e`, default 0 = right, toggled by `CBaseTower::SwitchHand` @0x1002b452c from the upgrade screen's button and synced over the network by event 65). This is a player action that mirrors MotionCurve and RotateAroundTower projectiles. It is not modelled; it is an open action-space item.

**Homing movement** (`CTargetMovement`: OnWeaponFired @0x1004117c2, Process @0x10041195c, FindTarget @0x100411d0c, OnCollision @0x100411776, HandleEvent(BloonPopped) @0x100411656; `TargetIsValid` @0x100412387; `GetAngleBetweenVectors` @0x1008d720a). The movement has its **own** target at +0x48, separate from the projectile's target.

At fire:
- The direction is normalised.
- The fired-at bloon becomes the movement target only if SeekNewTarget is false and the bloon is within SeekAngle.
- With ActivateCutOffFromSpotter (Sub), travelled starts at −1 and only begins counting inside the spotter tower's range. This is not modelled.

Each tick:
1. Drop the target if it is popped or `CheckHit`.
2. If there is no target, FindTarget. Candidates are found with `GetBloonsInRange(pos, TargetRange)` (camo only with CanHitCamo), must not be popped, inactive, underground or CheckHit, and must satisfy `acos(dot)·180/π ≤ SeekAngle` (degrees; **a half-angle**, so the knob `seek_angle_is_full_cone` is now False). The mode (+0x68, jump table 0x100412300: 1 First, 2 Last, 4 Close, 8 Strong; any other value gives no target) picks the winner. On a tie (≥ / ≤), the later bloon in the list wins:
   - **First = max distance travelled** (bloon +0x340, read raw at 0x100411f2a; best starts at −1.0 @0x100b0da80, taken when `d ≥ best` at 0x100411f46).
   - Last = min +0x340 (best starts at 1e37 @0x100b12204, `d ≤ best` at 0x100412029).
   - Close = min d² (0x100412077, `≤` at 0x10041210d).
   - Strong = max `GetRBE` (0x10041215e, unsigned `≥`).

   This is **not** the tower rule. Tower First/Last/Strong (§4.2) compare `GetDistanceToPathEnd` @0x100173a62 (`BloonCompare_DistanceThenStrength` @0x100109397) and break ties on RBE; a homing projectile compares the distance travelled, with no route length and no RBE tie-break. The two agree only when the routes have the same length (Sandbox maps); on mine (routes 1581 / 1497 px) they pick different bloons (Battles TV mine trace, tick 3838, see "Verified against real trace").
3. If there is still no target: Terminate if TerminateOnNoTarget, otherwise fly straight.
4. Turn by at most `DegToRad(TurnSpeed·dt)`; the difference is wrapped to (−π, π].
5. `pos += dir·Mod.ProjectileSpeed(Speed)·dt`; `travelled += speed·dt`.
6. If CutOffDistance > 0 and travelled ≥ CutOffDistance: OnCutOffEnd + Terminate (always).

Events:
- Any collision clears the target.
- When the target pops into children, the pop event (PopBloon @0x10010b26f, event +0x10) retargets the movement to the **first child**. That child is then dropped by CheckHit if this projectile caused the pop, because the hit ring is inherited.

## 6. Towers

### 6.1 Weapon cooldown state machine (CONFIRMED)

The functions are `CWeapon::Process` @0x10036cfd8, `BeginFiring` @0x10036d284, `EnterCooldown` @0x10036cb88 and `BecomeIdle` @0x10036d1e4. Fields: state `+0x60` (0 wind-up, 1 cooldown, 2 idle; the constructor sets idle), timer `+0x68` (float).

```
state 0 (wind-up):  timer += dt; if timer >= FD' (Mod.FireDelay(FireDelayTime)): Fire(); state = 1; timer = 0
state 1 (cooldown): timer += dt; CD' = ManuallyFired ? Mod.AbilityCooldown(CooldownTime) : Mod.Cooldown(CooldownTime)
                    if CD' - timer <= 0:
                        ManuallyFired         -> state 2, timer 0 (waits for the player)
                        BeginFiring(target)   -> state 0, timer 0
                        else                  -> state 2, timer 0
state 2 (idle):     if !ManuallyFired and the slot is enabled and the mode is not disabled: BeginFiring(target)
```

- **Overshoot is discarded** (timer = 0 on every transition). The interval in ticks is `max(1, ⌈CD'/dt⌉) + max(1, ⌈FD'/dt⌉)`, evaluated with the float accumulator. So the attack interval is `CooldownTime + FireDelayTime` (confirming `research/README.md`), **rounded up to whole ticks for each phase separately**, with a minimum of 2 ticks per shot. At most one shot per weapon per tick.
- **No banked shot.** An idle weapon fires `⌈FD'/dt⌉` ticks after it acquires a target.
- **Wind-up commits.** The shot goes out at the target found in the firing tick, or along the last aim direction if there is none.
- `BeginFiring` needs: a live target, or `RequiresTargetToFire == false`, or (`CanFireWithNoTargetsAndRoundInProgress` and the round is active); and ammo left.
  [fix-manual] CONFIRMED @0x10036d284-0x10036d2de: target = weapon +0xc8 (non-null, +0x2fc clear); `RequiresTargetToFire` +0xf6; `CanFireWithNoTargetsAndRoundInProgress` +0x12d with "round active" = `CRoundManager+0x40` (weapon +0x40 → +0xf8 → +0x40) or SandboxGame (`CGameRules+0x3b8`) == 1. **No target-mode rule:** `CWeapon::Process` @0x10036cfd8 reads the tower mode (+0x244) only against `DisabledOnTargetModes` (+0x1a0), `CBaseTower::ProcessWeapon` @0x1002b2d96 has no manual branch, and `CBaseTower::FindTarget` @0x1002b338c gives ManualActive / ManualPassive (0x40 / 0x80) the global `GetFirstBloon()` @0x10010837a (null on an empty field). The Dartling Gun (`DartlingGun`, `BloonAreaDenialSystem`, `HydraRocketPods`, `RayOfDoom`) and Mortar (`MortarTower`) weapons fire on an empty field because their files set `CanFireWithNoTargetsAndRoundInProgress`; outside Sandbox `CRoundManager+0x40` stays 1 from round 1 on (Battles TV notes below), so they never go idle there. Park trace: Dartling 717 keeps its 13-tick cycle on the empty field of ticks 5298-5548 (`tests/verify/test_dartling_park_empty_field.py`); wattle_resorts Sandbox trace: Mortar 636 cycles between rounds with no bloon.
- **While `CRoundManager+0x40` is clear**, weapons that are `ManuallyFired` (abilities) or `StartsOnCooldown` (Sub main weapon, Engineer turret spawn) do **not** advance their timers (0x10036cfe8–0x10036d02f). Every other weapon keeps cycling. [fix-farm] Outside Sandbox the flag is clear only before round 1 (it is never cleared at a round end, §2.4), so this freeze covers the pre-game only; in Sandbox the gate always passes.
- `StartsOnCooldown`: `CWeapon::Clone` @0x10036e8a2 puts the weapon in cooldown at creation.
- **Ability cooldowns** use only the `AbilityCooldown` modifier (0x10036d154–0x10036d162), so Tower Boost does not speed abilities up.
- A stunned or disabled tower (`CalculateIsEnabled` false) does not process at all, so its timers freeze (`CBaseTower::Process` @0x1002b2658).
- **FiresWeaponsInSequence:** only the current slot of each sequence group runs, and only ManuallyFired slots outside the sequence run. Other non-sequenced slots **never fire**. This corrects `research/towers/_schema_group_a.md`.
- **Upgrades** apply incrementally at purchase (`CTowerFactory::ApplyUpgrade` @0x1000a270a), not by rebuilding the tower. **[RE-UPG] CONFIRMED in full (static), `upgrade_swap_replay = "binary"`:**
  - `CTowerManager::UpgradeTower` @0x10016e70e calls `ApplyUpgrade` (@0x10016e7ae) **before** `IncrementUpgradeLevel` (@0x10016e7c4), so every TowerUpgrade/WeaponUpgrade `RequiresMinUpgradeCounters` sees the tiers **before** the purchase. Total spent (+0x1b4) += `CalculateUpgradePrice`.
  - Order: TowerUpgrade, TowerUpgrades, WeaponUpgrade, WeaponUpgrades; with `IsAircraftUpgrade` all go to every aircraft, not the tower.
  - `ApplyTowerUpgrade` @0x1000a2f08: RMUC fail skips it. `Weapons` slots 0..34 ascending: a file → `AddWeapon` @0x10009fd0e (a new `CWeapon`, idle; slot active reset to ActiveWeaponSlots), then **replay** of every owned upgrade's WeaponUpgrade(s) restricted to that slot, path 0 tiers then path 1 (0x1000a32cc–0x1000a364d); `""` → `RemoveWeapon`. Then EnableSlot, `TargetingMode` (mode ∈ First/Last/Close/Strong → push those four; Submerged → the four + Submerged; else the mode; `AddAvailableTargetMode` @0x1000a54b8 is a plain push_back), `AvailableTargetModes` (appended), and a fixed list of .tower fields. Tower-level `TargetRange` is **not read** (Monkey Town/MIB Adjust has no effect).
  - `CWeaponFactory::ApplyUpgrade` @0x1000bb2bc: a `TaskUpgrade` increments the weapon's counter (+0xe0 path 0, +0xe4 path 1) and is recorded before the RMUC check; RMUC (from Replace, else the WU map) gates all fields. Only TargetRange, CooldownTime, CooldownTimeMultiplier, FireDelayTime, FireDelayTimeMultiplier, ManuallyFired, TotalAmmo, MaxMoney, MaxShots, InterestMultiplier, CanSpotFromOtherTowers, DefaultSprite, BloonStoreCap are read. The multipliers are multiplied into the stat at once (`CWeaponFactory::Create` never reads them).
  - Reader semantics (`JSON_PropertyReader`): primary sets, adjust adds (numbers, double then float), ORs (bools, @0x100081cdc), appends (strings @0x100085588, arrays `Adjust<vector>` @0x100806844); maps merge (`Adjust<map>` @0x1008068b6 inserts missing keys).
  - Task trees (`ConstructSubTasks` @0x1000afd52, cached per (e0, e4)): the file tree + the weapon file's TaskUpgrade lists path 0 [0, e0) then path 1 [0, e4) — **file order whatever the purchase order** (lists filled first-writer-wins at load by `BuildUpgradedTowers` @0x1000a246e). `ApplyTaskUpgrades` @0x1000b04b0: op RMUC against (e0, e4) (@0x1000b067a); `SelectByType` = `GetFirstChildByTaskType` @0x1000c17b0, first match in depth-first pre-order; Adjust = `ReadTask(...,4)` with the op as adjust map, Replace = `ReadTask(...,8)` with the op as primary map; Movement merges per key (a different Type builds a fresh movement, `ReadMovement` @0x1000b9d86); `TasksToProcessOnCollision` Adjust appends (@0x1000b67e3); TowerModifier Replace resets `Modifier` (@0x100398911), Adjust sets each listed pair.
  - In-place edits keep the weapon's timer; a swapped-in weapon is new (idle = ready; `Clone` handles StartsOnCooldown).
  - Cross-cutting: the binary scales many distances by 0.625 at load (weapon TargetRange in `CWeaponFactory::Create` @0x1000ad3a6, WeaponUpgrade TargetRange adjust @0x1000bb692; task Range/CutOffDistance and Movement Speed/TargetRange via the (0.625, 0.625) literal @0x100b10b10; `CApplyTowerModifierTask::ReadJSON` Range; bloon HitAddon). Path points use `CGlobalVariables+0x2c` = 1.0. [merge] Audited and modelled in §1.5 (the sim scales the same keys at load).
  - Target modes offered (`ChangeTargetMode` @0x1006cc2b2): tower +0x248 (upgrade-added) if non-empty, else STowerInfo +0x1b0 = the four modes when the base TargetingMode is one of them, else [TargetingMode] (`CTowerFactory::Create` 0x10009cfaf).
  - Sell price (`CGameRules::CalculateTowerSellPrice` @0x10029d020): `trunc(f32(+0x1b4) × f32 SellPriceModifier)` (+ the round term), +0x1b4 = charged buy price + charged upgrade prices.
- `CWeapon+0x194` is CooldownTime and `+0x190` is FireDelayTime (`CWeaponFactory::Create` 0x1000ad408 /
  0x1000ad447; CONFIRMED, WS9 and RE-UPG; `docs/simulator/upgrade_diff_report.md` now uses these labels).

### 6.1a Weapon-control tasks (CONFIRMED, WS9)

- **EnableWeaponSlot** (`CEnableWeaponSlotTask::FireAt` @0x1003c71da; ReadTask 0x1000b4789: SlotIndex +0x1dc
  required, Enable +0x1d8 with ctor default **true** @0x1003c7100). With a weapon whose user tower exists and
  `SlotIndex < slot count`: `slots[SlotIndex]+0x10 = Enable`, then Terminate. The slot flag is what
  `CModifierStack::CalculateWeaponSlotEnabled` turns into the weapon's per-tick enabled flag (+0x48,
  `CBaseTower::Process` 0x1002b27bf–0x1002b27c7).
- **RestoreAmmo** (`CRestoreAmmoTask::FireAt` @0x100483ac4, `RestockWeapons` @0x100483b5c; keys Proxied +0x1d8,
  Amount +0x1dc, RoundRobin +0x1e0, SlotIndex +0x1e4 with has-SlotIndex +0x1e1, ReadTask 0x1000b28eb–0x1000b29d6).
  No user tower or Amount 0: nothing. Proxied with an aircraft user tower: restock its parent (+0x428). Ammo is
  +0x10c, max is TotalAmmo +0xfc (−1 = unlimited).
  - SlotIndex: if `SlotIndex < slots` and `ammo < max`: `ammo += Amount`, **uncapped** (0x100483b7c–0x100483bd5).
  - Else start = the first slot whose weapon is enabled this tick, 0 if none (0x100483bda–0x100483c33).
    RoundRobin: while Amount > 0 and not every slot is full: `ammo < max` → +1 and Amount −1, else mark the slot
    full; next slot mod n (0x100483c65–0x100483d45). Without RoundRobin: `slots[start].ammo += Amount`, uncapped.
- **ChangeSubtaskEnabled** (`CChangeSubtaskEnabledTask::FireAt` @0x1003b1440): for each ToEnable (+0x1d8) index
  `CWeapon::EnableTaskAtIndex` @0x10036da0e, then each ToDisable (+0x1f0) `DisableTaskAtIndex` @0x10036da4a, on the
  firing weapon (+0xd8). They remove / add the term `1 << i` of the weapon's `CEnabledSubtaskFilter` (+0x90), i.e.
  which root tasks fire; the weapon's own `DisabledTasks` seeds it. Reached from Collectable children (§6.4a).
  `CModifierStack::CalculateSubtaskEnabled` @0x1002b7ffe also exists (modifiers can gate subtasks); no data uses it.

Code: `engine/tasks/special.py`, `engine/weapons.disabled_root_tasks`. Tests: `tests/ws9/test_ws9_weapon_control.py`.

### 6.1c Overclock and the TowerModifier task defaults (CONFIRMED, WS9)

- **COverclockTowerTask** (ReadTask 0x1000b12c1, no keys). FireAt @0x10038caf4 only opens the TowerTargetScreen.
  - While the screen is open the cooldown is refunded (weapon+0x68 = Mod.AbilityCooldown(CD), 0x1004a1e5e).
  - A tap picks the nearest own non-aircraft tower within 65 px of the tap (`GetValidTowers` @0x1004a193c,
    d² < 4225), at any distance from the Engineer, **the Engineer included**. A pick stores that tower's position
    (+0x1dc) and calls EnterCooldown; a miss cancels without cooldown.
  - Process @0x10038cc7a sends SOpponentOverclock (0x1e), fires the children at the stored point and terminates.
  - The children are TowerModifiers (Range 20, level 3, ReplacesPriorityLevel, 60 s; Cooldown/FireDelay ×0.5; for
    Villages TargetRange ×1.25). They skip their user tower (0x10039a218) and CanApplyToUserTower is never read, so
    overclocking the Engineer itself spends the cooldown for nothing.
  - Sim: `UseAbility.target_tower_id`; an invalid or missing target is rejected (no fire, no cooldown). The game
    applies the modifiers in the task's next Process (knob `overclock_apply_tick`, lldb ticks at 0x1004a1d83 and
    0x10038cd06).
- **CApplyTowerModifierTask** (ReadJSON @0x1003984c2, ctor @0x100397ec6):
  - ModifyNewlySpawnedTowers (+0x249) and ModifyMovingTowers (+0x24a) **default true** (0x100397f9f, 0x100397fa8);
    the sim had ModifyNewlySpawnedTowers false.
  - FireAt always scales Range by the task's own Mod.TargetRange (0x10039a1a8–0x10039a1c3); only an Area rect
    (+0x258) bypasses it. UseRangeModifier is not one of its keys.
  - The fire-time query is strict (d² < r²); the newly-spawned re-test `IsInRange` (0x1003994d0) is inclusive.

Tests: `tests/ws9/test_ws9_overclock.py`.

### 6.1d Cobra tasks: BloonAdjustment, BoostReducer, PlayerDamage (CONFIRMED, WS9)

- **CApplyBloonAdjustmentTask** (no keys). FireAt @0x100145c96 does `opponent CBloonManager+0x314c += 1`;
  Terminate @0x100145d5a (on CTowerRemovedEvent) undoes it.
  - `CBloonWave::SpawnBloon` 0x10034acbb–0x10034acce counts natural spawns only: the counter is +0x3148.
  - Each spawn calls `ApplyBloonAdjustments` @0x10010d2ea on a copy of the wave info. With `m = counter % 5`,
    every `k < count` where `m == ((5 − k) mod 2³²) % 5` seeds a MINSTD with `(counter + CBloonManager+0x3150)`
    (0 becomes 1) and makes `k // 5 + 1` draws.
  - Each draw picks by `state % 3`:
    - 0: camo;
    - 1: regen, except on a Red (flag 0x2, 0x10010d3cc), where it is a rank-up instead;
    - 2: rank-up, using the table @0x100b12210 (Red→Blue→Green→Yellow→Pink→Black→Zebra, White→Zebra,
      Lead→Rainbow, Zebra→Rainbow, Rainbow→Ceramic).
  - **Correction to §7.1:** +0x3150 is not a generator. It is the round seed (the current round's seed, knob
    `bloon_adjustment_seed`).
  - The victim's counter follows its mirror of the Cobra, so the effect starts one latency later. The sim applies
    it at once.
- **CBoostReducerTask** (ReadTask 0x1000b1c71: Boost +0x1e8, default Tower, categories @0x1000bef0f; Amount
  +0x1ec, float, default 0). FireAt @0x1003481e8 handles each Boost category:
  - Tower or Bloon: `AddCooldownReducer(tower, Amount)` @0x100246de0 on the owner's PowerUseTracker for that
    category. There is one entry per tower, and a refire replaces it.
  - BloonRound: `AddBloonRoundReducer(tower)` @0x10024f244. Each listed tower is unique and makes sends unlock one
    round earlier.
  - Both entries go away with the tower (Terminate @0x10034829c).
- **CApplyPlayerDamageTask** (ReadTask 0x1000b4914: Amount +0x1d8 and MinHealth +0x1e8, both u32). FireAt
  @0x1006978f0:
  - Without CanSendBloons (rules+3), it runs sub-task 0.
  - Otherwise it takes the opponent's lives as this client knows them (network event 9) and computes `a`
    (0x1006979a2–0x1006979e6, unsigned compares):
    - 0 if `lives ≤ MinHealth`;
    - else Amount, clamped to `lives − MinHealth` when `lives − Amount < MinHealth`.
  - If `a > 0`, it runs sub-task 0 (the Collectable) with LivesRange (a, a). Otherwise it runs sub-task 1.
  - The victim's own game applies `CGame::ApplyPlayerDamage` @0x100216e76 when its mirror fires. It recomputes `a`
    from its real lives, and any lives total ≤ 0 is set to 0 (0x100216f87–0x100216fd3); this also applies to
    leaks (`economy.lose_lives`).
  - Sim: net message `player_damage` (knob `player_damage_victim_timing`).

Code: `engine/tasks/special.py`, `engine/spawning.apply_bloon_adjustments`. Tests: `tests/ws9/test_ws9_cobra.py`.

### 6.1e Temple of the Monkey God: CSacrificeTask (CONFIRMED, WS9)

The Temple upgrade fills slots 7–34: 7 Temple, 8 EvilTemple, 9 TempleSacrifice, and five bonus weapons per
category from slot 10 on. `PlacementFiringSequence [9]` fires the sacrifice once, when the upgrade is bought.

- **FireAt @0x100484556:**
  - It disables every slot of the tower (slot+0x10 = 0).
  - It takes `CTowerManager::GetTowersInRange(point, Mod.TargetRange)` @0x10016e580 (strict `d² < r²`, manager
    order, empty filter). It skips the Temple itself and towers whose sell flag +0x145 is clear.
  - For each remaining tower it adds the tower's total spent (+0x1b4, u32) to a counter chosen by the tower-type
    flag (+0x118):
    - +0x1e0: Bomb or Mortar;
    - +0x1e4: Ice;
    - +0x1e8: Glue;
    - +0x1f0: Apprentice;
    - +0x1ec: everything else.
  - It clears the tower's +0x145. **[fix-place] It sets +0x184 only on the local player's field**: the store is
    guarded by `task game+0x1d0 → +0x9c` (the field's player) `== CGameScreen+0x308` (the local slot, copied to
    +0x1070; −1 for a spectator) at 0x1004847b9–0x1004847cb. With the flag, `CTowerManager::Process` removes the
    victim like a sold tower, after its own Process (0x10016dede), without a refund; its +0x185 is the constructor's 1
    (`CBaseTower::CBaseTower` 0x1002b1188), so the owner's `CGame::HandleEvent(CTowerRemovedEvent)` @0x1002188a0
    sends SOpponentSoldATower (event 16). A mirror (the opponent's field, both fields of a spectator) keeps the victim
    until event 16 arrives (`CNetworkGameController::HandleEvent<16>` @0x10021c7e4: death sparkles, +0x184 = 1) and
    drops it after its next Process. Real trace swamp m1 (spectating), slot 1: Temple 924 bought at tick 12249, victim
    926 still listed at 12249, gone at 12250. The two Effect sub-tasks are cosmetic.
  - Last, it calls StartAnimation, which runs `PlayTill(length − 0.005)` on the spawn sprite.
- **Process @0x100484bca:** advances the sprite (`CAnimationSystem::Process` state 4: `time += dt`, ending at
  `time ≥ till`). When the animation ends it calls EnableWeapons and terminates. The sim uses 1.5 s, the StageLength
  of SuperMonkeyTempleSpawn.json (knob `sacrifice_enable_delay`).
- **EnableWeapons @0x10048499c:**
  - For each category c it takes the highest k with `counter > [0, 1500, 4000, 10000, 30000][k]` (table
    @0x100b21390, unsigned). It enables slot `10 + 5c + k` (only that one) and adds `k + 1` to the bonus.
  - It enables slot 7, and enables slot 18 if slot 19 is enabled.
  - Slot 7's weapon gets a per-fire modifier: `AddFireCountModifier(1, …)` stores the pair `(1.0, bonus)` at
    +0x80/+0x84, which is the Damage pair (`CalculateDamage` @0x1002b6a28).
  - `CWeapon::Fire` adds each per-fire modifier at level 0 when `shots % key == 0` (0x10036dcad). With key 1 that is
    every shot, so Temple damage is 4 + bonus.
  - Slot 8 is enabled only if the task's fire-time stack enables it (`CalculateWeaponSlotEnabled`). No arena data
    sets a slot override.
  - Every slot from 9 on that is still disabled loses its weapon (`CWeaponSlot::RemoveWeapon`). Slots 0–8 keep
    theirs, disabled.
- Sim:
  - Candidate kinds are set by the knob `sacrifice_candidate_kinds`. A victim gets `flags["unsellable"]` (+0x145 = 0;
    FireAt skips such towers). On an authoritative field (every normal match) it also gets `flags["sold"]` (+0x184:
    `process_towers` removes it after its Process) and TOWER_SOLD with value 0 and `sacrificed`; with
    `MatchConfig.spectator` (both fields mirrors) nothing else happens until the trace's `SellTower` input (event 16).
    That `SellTower` of an unsellable victim pays nothing (`match.match._do_sell`, C++ `do_sell`: TOWER_SOLD value 0,
    `sacrificed`; 2026-11-12). Before, a mirror credited the victims' sell values: pro replay DUEKVMD p1, Temple #45
    (SuperMonkey 4/2) with six victims (three 4/2 farms, Farmer, Apprentice 0/4, Super Monkey 0/4): the sim's cash
    sat +92,180 above the record in that sample interval (+92,960 at the second Temple, #60), +4,500 / −1,800 after.
  - Tower Boost's Mega pass (`UpgradeTowersFromBoostActivation` @0x1004cfea0, temple flag set): the selected temple
    candidates are unsellable for the pass (0x1004cff95, restored at 0x1004d0181), and a victim still in the list is
    upgraded later in the pass (no +0x184 test).
  - Emptied slots are kept in `tower.flags["removed_slots"]` and stay empty after later upgrades (INFERRED: an
    in-place Adjust has no weapon to edit).

Code: `engine/tasks/special.py` (`sacrifice`, `sacrifice_enable_weapons`), `engine/weapons.with_fire_modifiers`.
Tests: `tests/ws9/test_ws9_sacrifice.py`, `tests/verify/test_temple_sacrifice_mirror_trace2.py`.

### 6.1f Cobra Misdirection: CTransferGameTask (CONFIRMED static; implemented: ida/misdirection.md)

Both engines implement it (`engine/tasks/special.py transfer_game`, `fs_tasks.cpp do_transfer_game`); the field
edges are the own CMap rect's x0 / x1 (screen 256 for both fields), see `ida/misdirection.md`.

- **Key.** CooldownTimes is a map (+0x1d8) from bloon type flag to float.
- **FireAt @0x100615e38**, with the AoE's single Strong target bloon (+0x1f0; no bloon means Process terminates):
  1. Sends an event (vtable 0x100c3dbf8).
  2. Finds the other game: GameScreen+0x1050 + 8·(local index == 0). Its natural path start becomes both the
     flight target (+0x200) and the arrival point (+0x208).
  3. Clamps the target's x to a screen object (+0x1e0): to at most +0x68 for local index 1, or at least +0x6c for
     local index 0.
  4. `RemoveStatusEffect(~0xc00)` strips every status except Regen and Camo, then adds the Misdirection marker
     (0x20000000, an Effect status with duration −1).
  5. Sets **the weapon's CooldownTime (+0x194)** to `CooldownTimes[bloon type]`, which stays until the next fire.
  6. Sets the bloon's word at +0x2f9 to 0x100 (held).
- **Process @0x10061611a.** Each tick the bloon moves `f32(dt·315)` toward its current target.
  - Before the transfer: once x passes the edge (`x ≤ +0x68` for index 1, `x ≥ +0x6c` for index 0), it calls
    `TransferGame()`.
  - After the transfer: it moves toward the arrival point. Once the remaining vector's dot product with the
    direction is < 0, it snaps to that point, sets +0x2f9 to 1 (released), strips statuses again and terminates.
- **TransferGame() @0x1006164f4:**
  - Removes the bloon from its own CBloonManager (vtable+0x18) and unlinks it from three lists (+0x1a8, +0x1b8,
    +0x1c8).
  - Adds it to the opponent's manager through vtable+0x10. This is `Add(CBloon*)` → `Add(b, false, false)`
    @0x100109612, i.e. a natural (not sent) bloon, so natural spawn modifiers apply. The rank increase is skipped
    while the 0x20000000 marker is present (0x1001096d7).
  - Resets the path distance (+0x340 = 0) and sets the arrival point to the start of its path (+0x338).
- **Open knobs** for an implementation: the field edges (+0x68/+0x6c of GameScreen+0x1e0, in shared screen
  coordinates where the sim stores each field locally), and what happens if the Cobra is removed mid-flight. The
  Cobra's mirror on the victim's client runs the same task, so who performs the transfer in a networked match also
  needs checking.

### 6.2 Buffs / modifier stack (CONFIRMED)

- **Pairs.** Each `[a, b]` pair means `x → x·a + b`. PoppingPower, Damage, FireCount and CollectableMoney are truncated to int after each step.
- **Stack.** `CModifierStack` is a vector of priority levels, each holding a map keyed by a global insertion id. Evaluation order is ascending priority level, then insertion order (`CalculateCooldown` @0x1002b726c). Several modifiers therefore **multiply**.
- **Village auras** (PriorityLevel 0, `CTowerManager::RecombineTowerModifiers` @0x10016da5e):
  - In range: centre distance² ≤ (Mod.TargetRange(Range))², or the Area box.
  - `CombineModifiers` @0x10016d59c takes, **per stat, the first aura that changes it**. **Village buffs of the same stat do not stack.** [RE-UPG] CONFIRMED "changes": `|f(100) − 100| > 0.01` with the modifier's own calc (PoppingPower as int); A is tested before B, else the default. Flags: the first modifier with the flag set. `ApplyToUserTower` defaults to false (ctor @0x100397ec6, `movw $0x100` @0x100397f9f).
  - Only these stats carry over: Cost, TargetRange, FireDelay, Cooldown, AbilityCooldown, CashPerPop, PoppingPower, and the CanTargetCamo/CanPopAllBloons flags.
  - Aura order follows task order (INFERRED: creation order).
- **Timed modifiers** (`CApplyTowerModifierTask::AddModifier` @0x100398be8): if `ReplacesPriorityLevel` is set or `Stackable` is false, the level is cleared first; otherwise the modifier is added. `Stackable` defaults to **true**.
- **Duration** counts real time (`+0x22c += dt` in `Process` @0x10039a3c4) and ends at `elapsed ≥ Duration`. It is not paused between rounds (INFERRED from the missing check).
- **Snapshot.** `CWeapon::Fire` copies the tower's whole modifier stack into each task it creates (0x10036dbe7–0x10036de2c). A buff that starts or ends while a projectile is in flight does not affect that projectile.

### 6.2a Purchase prices (CONFIRMED, merge)

**Buy price.** `CGameRules::CalculateTowerBuyPrice(tower, base, round)` @0x10029cf38, called from
`tower_placement::buy_tower` @0x10053da78 and `can_place` @0x10053bc71. All arithmetic is float32:
1. `p = base · PriceModifier` (rules +0x48).
2. The RoundPriceModifier term (rules +0x68). With `n = max(round, 1) − 1`:
   - compound flag (+0x88) set: `p += p·RPM`, n times;
   - otherwise: `p += n·(RPM·p)`.
   This is 0 in Assault. [WS9] The round argument (profile+0x148) is the `CRoundManager+0x28` round copied at each
   round start (§6.4a); the sim implements the term with `SideState.round.round`.
3. `p = tower+0x1c8 → CalculateCost(p)`. This is vtable +0x20, i.e. `CModifierStack::CalculateCost` @0x1002b70b0:
   for every modifier whose Cost flag (+0x30) is set, levels in order, `p = p·a + b`.
4. Return `(int)(roundf(p/5)·5)` (5.0 @0x100b0e490, `MATHS::roundf` @0x1007daf3a: halves away from zero).

**Upgrade price.** `CGameRules::CalculateUpgradePrice` @0x10029ce36 is the same, except that step 1 is
`roundf(base · PriceModifier)`. It is called from `CTowerManager::UpgradeTower` @0x10016e82e, which adds the price to
the total spent (+0x1b4), and from both upgrade-button `CalculateUpgradeCost` functions (@0x1002e7bca, @0x10066b884).

**Whose stack.** The stack is the buying tower's own:
- **Placement.** The tower being placed sits in `CTowerManager`'s placing list (+0x8). `Process` recombines it when
  dirty (+0x210, @0x10016decb), so its stack holds the auras that reach its position and **pass their tower
  TargetingFilter**.
- [ida] **Local placement completes in one call.** `tower_placement::buy_and_complete_placement` @0x10053b254 calls `buy_tower` and then `complete_placement` @0x10053daf3, which adds the tower to the tower manager at once (vtable +0x10 of `CTowerManager`), then `ClearTowersBeingPlaced`, `PlacedTower`, `DrawSortTowers`, `CModifierStack::SubscribeToEvents` and `SetupAircraft`; no timer or deferred step sits between the placement and the tower's entry in the vector. The weapon state at creation is §6.1 (IDLE, or COOLDOWN with `StartsOnCooldown`). Not traced here: where the input handler runs relative to `CGame::Process` inside one frame.
- **Upgrade.** The tower's current stack: the auras of other sources (its own only with ApplyToUserTower), plus its
  timed and non-aura Cost modifiers.
- **Previous model.** The sim used a position-only multiplier with no type filter. It let a village discount its own
  upgrades and had no rounding: `match.tower_price` now follows the binary.

**Consequence.** Every price is a multiple of 5:
- 215 next to a 0.9 village costs 195 (193.5 → roundf(38.7) = 39);
- a 10 stays 10;
- RoadSpikes (BaseCost 1) costs 0. Whether its base is replaced first by `CTowerPlacementScreen::CalculateTowerBaseCost`
  @0x10053a000 (rules +0x2d0 when a STowerInfo flag is set) is not traced.

Tests: `tests/ws9/test_ws9_prices.py`.

### 6.2b Placement overlap (CONFIRMED, [fix-place])

`tower_placement::can_place` @0x10053bc10 → `CMap::CanPlaceTower` @0x1002273ce (mask, `research/maps/placement.md` §3) →
`!CTowerManager::DoesTowerOverlap(new)` @0x10016cfa6 over the placing player's towers, skipping the new tower itself and
any tower with CanBeOverlapped (+0x215). Per pair, float32 on world positions (`GetXY` vtable +0x108, `GetX` +0x110,
`GetY` +0x118):
- both UseRadiusPlacement (+0x217): `CircleToCircleHitTest` @0x100852f43, overlap iff `r_new + r_old > sqrtf(d²)` (touching allowed);
- both rect: `AABoundingBox2D::Collision` @0x1008bf3bc on the two placement boxes, strict on both axes (touching allowed).
  The box is `GetPlacementRect` @0x1002b3f3c: SRect `{pos + (W, H)·(−0.5), W, H}` (W/H through
  `CModifierStack::CalculatePlacementWidth`, no tower modifies them), then `AABoundingBox2D(SRect)` @0x1008bef78:
  right = left + W, bottom = top + H;
- mixed: the rect tower's box against `BoundingCircle2D(GetX, GetY, PlacementRadius +0x218)` of the radius tower,
  `Collide(AABoundingBox2D const*, BoundingCircle2D const*)` @0x100852933. **Not the nearest-point test**:
  `d = |c − box centre|` (centre = left + w·0.5 with w = right − left); `d > max(w, h)·0.5 + r` → no overlap;
  `min(w, h)·0.5 + r > d` → overlap; otherwise overlap iff one of the edges (TL-TR, TL-BL, TR-BR, BL-BR) crosses
  the circle: `LineCircleIntersection(p0, p1, segment = true, c, r)` @0x100852bab solves `a t² + b t + c0 = 0`
  (a = |p1 − p0|², b = 2 (p0 − c)·(p1 − p0), c0 = |p0 − c|² − r², disc = b² + (−4a)·c0), disc < 0 → none, the root
  `(√disc − b)/2a` is always tried and `(−b − √disc)/2a` only when disc > 0; a root in [0, 1] counts (so a tangent edge
  overlaps). For a square box (Banana Farm 39.9², Heli 38²) the test is just `d < W/2 + r`: a circle off a corner
  may reach into the box.

Real trace swamp m1 (Speed Bananza): BananaFarm next to a MonkeyFarmer at ticks 1892 and 2826 (d 33.02 / 32.56 >
29.95), HeliPilot next to a farmer at 4171 (29.55 > 29) and SuperMonkey next to a farm at 27423 (31.951 > 31.950) are
all placed; the nearest-point test rejected them (box distances 7.05 .. 10.46 < r). Code: `data.mask.footprints_overlap`
/ `overlap_grid` (`engine.placement.can_place` passes the field origin), reference `tools/decode_mask.overlaps`.
Tests: `tests/verify/test_placement_overlap_trace2.py`.

### 6.3 Sub-towers and aircraft (partial)

- **Lifetimes.** A tower's real-time `Duration` lifetime runs always. A round-time `TowerLifetime` (sentries; `+0x32c`) counts down only while a round is active (`CBaseTower::Process` 0x1002b26be–0x1002b2707): `CRoundManager+0x40` set (outside Sandbox: from round 1 on, §2.4) or SandboxGame == 1 (0x1002b26d4–0x1002b26e8).
- **Aircraft**: see §6.3a.
- **A sentry outlives its Engineer by one Process ([s-sentry], CONFIRMED, session S 2026-10-21).** `CBaseTower::SetParentTower` @0x1002b2070 subscribes the sentry to `CTowerRemovedEvent`; `HandleEvent(CTowerRemovedEvent)` @0x1002b2098 only nulls +0x320 and sets the remove flag +0x184, which `CTowerManager::Process` @0x10016de4c tests after each tower's own Process (0x10016dede). So the sentry runs once more, weapons included, and leaves after: in the Engineer's removal tick when it precedes the Engineer in the vector, else in the next. Sandbox park trace `validation/btdb_20261021_120854_park_Sandbox_m1` (S): Engineer 628 sold in tick 12486, its sentry 10630 listed in that frame with the flag set and gone in 12487; S2 (`..._135056_...`): three sentries flagged at the sale 4176, gone 4177 (all guns IDLE, so no last shot was observed; the "weapons included" part is the binary's). Sim: `engine.towers.remove_tower` flags sub-tower children (`flags["sold"]`, parent nulled) instead of removing them, `process_towers` removes them after their Process; C++ `fs_aircraft.cpp::air_remove_children` the same. `tests/ws4/test_ws4_abilities_subtowers.py::test_sentry_outlives_its_engineer_by_one_process`, `tests/trace_real/test_sandbox_audit_session.py::test_r3_sentry_on_engineer_sale`. Goldens unchanged; `semantics-v1` must move for this change.

### 6.3a Aircraft flight (CONFIRMED unless noted) [RE-AIR]

Code: `bloonsim/engine/aircraft.py`. Tests: `tests/re_air/`.

- **Tick.** `CTowerManager::Process` @0x10016de4c over the aircraft, in insertion order. Per plane: `CBaseTower::Process` (weapons; while enabled `elapsed += dt`, `elapsed ≥ Duration` sets remove `+0x184`), then `CAircraft::Process` @0x10029e278 → `UpdateMotion` @0x10029e2dc (always). A flagged plane is removed the same tick.
- **Modes** (`+0x340`, bit flags from `CTowerFactory::CTowerFactory` 0x100036b94): FollowPath 1, Patrol 2, FollowPlayer 4, LockInPlace 8, RedeployTower 0x10, Pursuit 0x20. `InitialFlightMode` defaults to FollowPath (0x10009ab8c). Ace, carrier planes, Phoenix and Supply Drop: FollowPath. Heli: FollowPlayer.
- **FollowPath, unit paths** (`CAircraftManager::GeneratePathPoints` @0x1001015b4; 201 points per loop, angle step 1.8f°, `rad = f32(f32(a/180)·π_f)`):
  - path 0 = vertical figure-8, upper loop first;
  - path 1 = horizontal figure-8;
  - path 2 = circle of radius 0.75.
  - The unit path is scaled by `AircraftRadius` around the centre `+0x374`.
- **On the path** (`UpdateMotionOnPath` @0x10029f142):
  - `dist = f32(f32(f32(speed/radius)·dt) + dist)`.
  - Past the end: wrap once, or remove if `TerminateAtEndOfPath`.
  - `pos = centre + R·CPath::Move(dist)` (@0x1002405fa: hi = first cum ≥ d, lo = last cum < d).
  - Rotation = the raw segment direction angle, wrapped to (−π, π], in degrees, + 90.
- **Off the path** (`UpdateMotionOffPath` @0x10029f35c): steers to the nearest path point within 45° of the heading (`CPath::GetNearestPointOnPath` @0x1002400ae). Turns at most 0.0533 rad per tick, blend 75 / 0.6. Joins at `d² < 1.5` and `|Δangle| < 0.05`, at the nearest distance along the path (@0x10023fd7c).
- **Monkey Ace** (`AddAircraft` @0x1000a00ac, `SetupAircraft` @0x1002b415e): starts on the runway, centre = runway, path `DefaultFlightPath`, dist 0.
  - Changing the path (`ChangeFlightMode` @0x10066b396): `idx = (idx + delta) mod 3`, `SwitchToPath(idx, false)` (off-path join).
  - Bigger Jets sets speed `+0x434` = 120 (0x1000a41ac).
- **Generic move** (Patrol, FollowPlayer, LockInPlace, Pursuit; 0x10029eb12):
  - `s = min(|v|², speed)`, `pos += s·(dt·v/|v|)`, then `CMap::ClampPointToBounds` (clampf).
  - With `RotatesToTarget`, `UpdateRotationToTarget` @0x10029fa6a turns at most 4.25 rad/s, and not at all when the goal `d² < 7000`.
  - [fix-air] **Facing** (`+0xbc`, degrees, 0 = facing up, clockwise = the sprite rotation; set through `SetAngle`, vfunc `+0xc8`): a placed tower's aircraft start at **90** (`tower_placement::make_tower` 0x100539fcb → `CBaseTower::SetAircraftAngle(90.0f @0x100b0f0cc)` @0x1002b21e2, every `+0x128` aircraft; the remote placement does the same, `CNetworkGameController::HandleEvent<15>` 0x10021c57f). The angle then changes only by `UpdateRotationToTarget` (every mode but FollowPath, after the move), `RotateToFaceTarget` (weapons, below) and the FollowPath / curve flight (every tick). Launched aircraft start at the `CBaseTower` 0. Real trace btdb_20261017_213437: 90.0 from placement (frame 462) until the first turn at 695 (−4.05845° per tick), exact at tol 0 through the whole trace.
  - [fix-air] **Mode changes** (UI): `CTowerUpgradeScreen_Tablet::ChangeFlightMode(delta)` @0x1006cc6a4 (Steam; `_Phone` @0x10066b396 is the same) takes the next entry of AvailableFlightModes `+0x460` (from the last index holding the current mode), for LockInPlace / Patrol opens the `AircraftPathScreen`, then sets the patrol points to the position and idx 0 and calls `SetFlightMode(mode, true)`; the movement target is kept. In LockInPlace the path screen's mouse release (`Input` @0x1004ada4e → `UpdatePoint(GetPosition(0, 3), true)` @0x1004ad7b6, state 2) calls `SetMovementTarget(point)` and closes the screen; in Patrol (state 0 → 1) the second release sets `SetFlightMode(2)`, both points and idx 0. All of it runs before the tick's motion (trace: patrol points at the LockInPlace switch = the position at the end of the previous frame; the lock point's frame already flies toward it). The simulator takes these as `TowerCommand` `flight_mode` / `move_target` / `patrol` (`engine.aircraft.command`); traces derive them from the recorded flight state (`trace.inputs._AircraftCommands`).
  - FollowPlayer / LockInPlace: `v` = movement target `+0x380` − pos, then `AvoidOtherAircraft` @0x10029f8f8. That function looks at other aircraft with `d² < 7000`, takes `w = (d/|d|)·100/|d|`, averages, and moves `avg·35·dt`.
  - The heli's initial target is pos + (0, −15) (@0x100b10800). The game sets the target from the cursor each frame in FollowPlayer (`CAircraftManager::Input` @0x100101ebc; not while the cursor is out of the map bounds); the simulator uses `SetCursor` (FollowPlayer) and `TowerCommand move_target` (LockInPlace).
  - Patrol: flies between two points and switches when `d² < 400`. The points are set by `CAircraftPathScreen::UpdatePoint` @0x1004ad7b6. On a mode change the patrol points become the current position.
  - Pursuit: `v = bloon − pos + (m, m)`, with `m = f32(1/clamp((double)(40 − |v|), 0.1f, 0.5))·4.8f`. With no target it takes the global `GetStrongestBloon()` @0x100109400 and does not move that tick (`v = 0`; the rotation still turns toward the new target). Filter: not underground; camo only if the plane has camo detection. `CAircraft::Process` drops a target whose popped flag `+0x2fc` is set before `UpdateMotion` (so the re-pick is in the same tick). **A popped target is not passed to its first child** although `SPursuitInfo::HandleEvent(CBloonPoppedEvent)` @0x1002b07a4 would do so: the flagged target is gone before the event is handled, and every observed pop case is a step-0 re-pick (audit item 1: 59 of 59 changes in trace btdb_20261017_213437, 70 of 70 in session S, 237 of 239 in session P). **A pursued bloon that regrows is followed** ([p-pursuit], session P 2026-10-21, R8): `CBloonManager::UpgradeBloon` sends `CBloonUpgradedEvent` with the new bloon and `SPursuitInfo::HandleEvent(CBloonUpgradedEvent)` @0x1002b07d4 moves the target to it (the old bloon is deleted, never flagged popped, so `Process` has not dropped it); the Heli flies toward the regrown bloon's position in that same tick. P field 1, frame 16809: Yellow 4359 → Pink 4429, step (0.1136, −1.9968) = the Pursuit step toward 4429; 17039: Red 4476 → Blue 4479, step (1.5871, 1.2170). Sim: `engine.aircraft.on_bloon_upgraded` from `bloons._regrow` (C++ `air_on_bloon_upgraded` from `do_regrow`); `tests/verify/test_heli_pursuit_regrow.py`, `tests/trace_real/test_private_park_powers.py`. An escaped target is dropped (`SPursuitInfo`).
  - [fix-air] **`GetStrongestBloon()`** @0x100109400 walks the grid's *strength* hooks (each cell list and the overflow list stable-sorted at the rebuild by `BloonCompare_StrengthThenDistance` @0x100109525: higher RBE, ties → smaller distToEnd) but ranks with `BloonCompare_DistanceThenStrength` @0x100109397 (smaller live distToEnd, ties → higher RBE): the overflow list's first eligible node is the starting best; then every cell (x outer 24, y inner 16): in strength order, a node that does not beat the best is skipped, the first that beats it and is eligible (`+0x2fc` / `+0x2f8` / `+0x2f9`, the filter) becomes the best and the scan moves to the next cell. So within a cell the strongest bloon ahead of the best wins, not the furthest one (`targeting.scan_strength_grid`). Real trace btdb_20261017_213437 tick 3771: the Pink 123 (228.41) over the Yellow 141 (230.51) of its cell; 3772: the White 102 (204.34) over the Pink 144 (204.38) and Red 145 (209.66). The same getter serves `FindTargetFromParentMode` for parent mode Strong; First there is `GetFirstBloon()` @0x10010837a (`scan_distance_grid`, every cell).
  - The Pursuit upgrade adds modes 4/8/0x20/2 and does not switch mode (0x1000a4219).
- **Weapons.** Aircraft target like towers (§4.2).
  - `ForwardFiring` (weapon `+0xf4`, `CWeapon::Fire` 0x10036de4e) fires along `DegToRad(rot − 90)`.
  - `RotateToFaceTarget` @0x10036cee6 rotates the plane only with `RotatesToTarget` and mode ≠ ManualActive.
  - Ace darts (MultiFire, not AimAtTarget) do not turn with the plane.
- **LaunchAircraft** (`CLaunchAircraftTask::FireAt` @0x1003e49d8, `InitialiseAircraft` @0x1003e4b90):
  - Keys: `Aircraft`, `PathIndex` 0, `MaxAircraft` −1 (counts every `+0x128` aircraft), `UseTargetPath`, `PathOrigin` (lerp of the map rect), `Path`.
  - [ida] Hex-Rays of `FireAt` @0x1003e49d8: a plane is built when `MaxAircraft` (+0x224) is −1 or greater than the user tower's `+0x128` vector size; with the +0x1f8 flag the position is two `MATHS::lerp` of the map rect by +0x1f0/+0x1f4; the plane's +0x260 is set when the user tower's `CModifierStack::CalculateCanTargetCamo` is true; then `InitialiseAircraft`, `FireSubTasks`, and `BecomeIdle` of the weapon when +0x201 is set.
  - The plane inherits camo detection. One MINSTD step on the user tower is copied to the plane (+1 if 0).
  - `Path` (Supply Drop) makes two user-RNG draws per entry.
  - `UseTargetPath` (carrier planes): target from `FindTargetFromParentMode`, then `GenerateCurveToTarget` @0x10029df00:
    - C1 = (L, L+(200,−50), (T.x+200, T.y), T);
    - C2 = (T, (T.x−200, T.y), (L.x−200, L.y), L).
    - Each tick `dist += speed·dt`; `pos = cache[trunc(299·dist/len)]`.
    - Bézier length = the summed change of |P| from the logical origin (`CCubicBezier::UpdateCache` @0x100705fae).
    - After the last curve the plane takes a new target, or is removed.
  - Otherwise: path `PathIndex` around the task position.
- INFERRED (`UnknownsConfig.aircraft_launch_position`): a launched plane's position before its first `UpdateMotion` (the constructor's (0,0) world point) and the side-frame logical origin. A dynamic read settles both.
- Not modelled: RedeployTower (Chinook), the misdirected-bloon pursuit drop.

### 6.4 Banana Farm (CONFIRMED unless noted)

- **Shot timing.** The farm weapon has `AllowFiringOnlyOnRoundStart`, MaxShots 2 and CooldownTime 1.0. `SpreadCooldownOverRound` is absent, so it takes its default, **true**.
  - At round start (`CWeapon::HandleEvent(CRoundStartedEvent)` @0x10036c9b4) the weapon resets its shot count and sets `CooldownTime = CRound::GetDuration() / MaxShots`, then enters cooldown. The two bunches fire at about **window/2 and window** after round start, plus wind-up ticks.
  - A farm placed during a round does the same, starting from the placement time.
  - [fix-farm] Outside Sandbox "a round is active" (`CRoundManager+0x40`) holds from round 1 on, also between rounds (§2.4): a farm placed after round 1, between rounds, takes the reset above with the last round's duration. The next item applies only before round 1 (and in Sandbox outside a started round).
  - **A farm placed *between* rounds fires its 2 bunches at once, 1 s apart (CONFIRMED, RE-ECO).** The constructor leaves the weapon IDLE (@0x10036c5c6); `HandleEvent(CTowerSpawnedEvent)` @0x10036cbd4 resets the weapon only while a round is active (0x10036cbf9); `Process` @0x10036cfd8 freezes only ManuallyFired weapons; `Fire` @0x10036db8e stops at MaxShots (0x10036dbbc). So the farm fires on its normal CooldownTime 1.0 (61 float32 ticks + 1 wind-up = 62 ticks apart) until MaxShots, then waits for the next round start. Real trace (Battles TV swamp, field 0, farm 799 placed at tick 134 of round 0): WINDUP at 134, shots at 135, 197, a refused Fire at 259 (shots stay 2), 1/0 bought between rounds, third shot at 321.
  - **An upgrade during a round re-spreads the weapon at once (CONFIRMED, fix-farm).** `CTowerManager::UpgradeTower` sends `CTowerUpgradedEvent` after ApplyUpgrade and IncrementUpgradeLevel, before FirePlacementSequence (0x10016e870–0x10016e8bb). Only `AllowFiringOnlyOnRoundStart` (+0xf9) weapons subscribe to it (`CWeapon::SetUserTower` 0x10036ce26–0x10036ce52), swapped-in weapons included. `CWeapon::HandleEvent(CTowerUpgradedEvent)` @0x10036ccb4, for the upgraded tower's weapons:
    - while the round is active (round manager +0x40): `shots(+0x140) = cvttss2si(roundf(f32(f32(shots) / f32(−TotalAmmo(+0xfc))) × f32(MaxShots(+0x130))))` (`MATHS::roundf` @0x1007daf3a rounds half up), and with SpreadCooldownOverRound (+0xfa) `CooldownTime(+0x194) = round duration (rm+0x3c) / MaxShots` (0x10036ccf2–0x10036cd87). Phase and timer are kept, so a running cooldown ends as soon as it reaches the new, shorter CooldownTime;
    - always, with +0xfa: TotalAmmo (+0xfc) and +0x104 = −MaxShots (0x10036cd8f–0x10036cdd2). The round-start (0x10036caf1–0x10036cb22) and mid-round spawn (0x10036cc24–0x10036cc55) resets write the same, so −TotalAmmo is the MaxShots of the weapon's last reset or upgrade (ctor −1 @0x10036c67e for a weapon swapped in by this upgrade; the file TotalAmmo for a non-spread weapon such as Wired Funds).
    - Sim: `engine.weapons.on_tower_upgraded` (called from `engine.towers.apply_upgrade`). Real trace (Battles TV swamp): farm 811, placed mid-round 1 at tick 745 (cooldown 5.7207/2), bought 1/0 and 2/0 before its first shot and fired at tick 794–795 = 0.8167 s = 5.7207/7 after placement; farm 762 (field 1, round 2, 1/0 with 3 of 3 shots) bought 2/0 at tick 2142: shots 3 → 7 and its cooldown ended in the same tick. Mine trace, farm 935: 0/0 → 1/0 in round 4 with 2 of 2 shots (tick 4792: shots 3, timer 0.85 carried on, cooldown 17.8746/3); 1/0 → 2/0 in round 6 with 3 of 3 shots (tick 6934: shots 7, cooldown 12.13/7 = 1.7329 already passed, so WINDUP in the upgrade tick, a refused Fire at 6935, then a 105-tick cycle). That is an in-place edit (More Bananas / Banana Plantation are WeaponUpgrade Adjusts of MaxShots; only Monkey Bank 0/3 swaps a weapon), not a new weapon. Park trace: farm 712 (round 1, 1 of 2 shots) bought 1/0 at tick 1463: shots roundf(1.5) = 2, WINDUP at once (5.08 s > 11.675/3), third shot at 1464; farm 1079 (round 2, 0 shots) fires at timer 3.05 = 9.136/3 (tick 1902). Tests: `tests/verify/test_farm_upgrade_trace2.py`.
- **Bank (CONFIRMED, RE-ECO).** All bank and IncomeChange effects happen at **round start**, not round end. `CWeapon::HandleEvent(CRoundEndedEvent)` @0x10036cbc8 is an empty function.
  - `HandleEvent(CRoundStartedEvent)` @0x10036c9b4, per weapon, in this order:
    1. Interest: `balance = cvttss2si(f32(balance) × f32(InterestMultiplier))`, so the result is **truncated** (0x10036c9c6–0x10036c9f1). It is then capped at MaxMoney with an unsigned compare (0x10036ca23).
    2. `FiresOnRoundEnd` weapons fire here (0x10036ca53–0x10036caa3), honouring `NumberOfRoundsBetweenShots` (+0x164, counter +0x168). Only an enabled IDLE weapon counts the round; BeginFiring(null), then Fire and **`EnterCooldown`** (0x10036ca9e: phase 1, timer 0). [fix-weapons2] `CWeapon::Process` then counts the cooldown (CooldownTime, `MonkeyBankIncome` 1.0 s) like any weapon; at its end it runs BeginFiring but goes IDLE anyway because +0x160 is set (0x10036d1d7, `BecomeIdle` @0x10036d1e4), and IDLE never begins firing such a weapon (0x10036d0ab). So a weapon still cooling down at the next round start would not fire. Real trace (Battles TV park, slot 1): bank 731 (0/3) weapon slot 2 is COOLDOWN, timer 1/60, in the round-start frame 12501 and IDLE again at 12561 without a second shot (the sim had kept it IDLE). Sim: `engine.weapons._fire_on_round_start` / `_process_weapon`; tests `tests/verify/test_bank_income_round_start_trace.py`.
    3. The farm reset described above.
  - Deposits: `AddFunds` @0x10036e1d8 caps at MaxMoney. `GivePlayerBankedMoney` @0x10036e23c pays the balance.
  - **A bank's sale pays its balance (MEASURED from pro replays, 2026-11-12; the binary path not traced).** Selling a farm that holds a bank credits the sell value (§5 of `research/economy_and_rules.md`, `trunc(0.8 × total spent)`) **plus the bank's current balance**. Evidence (`tools/probe_cycle.py` on the pro replay records, spectator replay with SetCash at every GT sample): in the isolated bank sales (no other cash event of the seller in the sample interval) the simulated cash right after the sale sat below the recorded cash by exactly the simulated balance: DUDLYPA p0 2/4 bank, balance 1,164, drift −1,164; DUEMLLS p0 1/3, 2,176 / −2,176; DUEKVDD p1 1/3, 2,531 / −2,531; DUEKGRH p1 1/3, 225 / −225; DUDLYPA p0 2/4 at the cap, 20,000 / −20,030 (−30 from another cash event). With the rule all five drift 0 (−30). Nothing in the binary notes says how the balance is rounded or whether a pending interest step is paid: the sim credits the stored balance as is (an integer: deposits and the truncated interest are whole dollars), through the bank's cash source (as `WithdrawBank`), after the sell value, and zeroes the balance. Sim: `match.match._do_sell` / C++ `fs_actions.cpp do_sell` (event `tower_sold` carries `value` = the sell value and `bank` = the balance paid, `bank` only on a tower with a bank state); `engine.towers.sale_proceeds` is what the bot and the economy code read a sale's cash from. More isolated cases at the same date: DUEKMRR p1 2/4, 16,863 and DUSCEPR p1 1/4, 7,902 drift 0 with the rule. A Temple sacrifice of a bank (§6.1e, value 0) pays no balance: unobserved. **Replay caveat:** a spectator record carries no `WithdrawBank` of the owner (10 lines of `real_matches/matches.jsonl` have any; none of the 60 banks sold in the 52 cycle records has one), so a replayed bank keeps every deposit up to MaxMoney while the owner withdrew; with the rule a replayed bank sale now over-credits by what the owner had withdrawn (sim above the record by up to the balance), where before it under-credited by the real remaining balance.
  - IncomeChange: `CIncomeChangeTask::FireAt` @0x10062e31e → `CGameProfile::UpdateIncome` @0x10024edd0 **adds** the delta, so changes are cumulative. The delta is multiplied by BonusIncomeMul (`CGameRules+0xec`; sim `RulesInfo.bonus_income_mul`, 2.0 in Bananza, §2.3).
  - **Verified (bank IncomeChange, Battles TV park and swamp, 2026-10-19, `tests/trace_real/test_send_eco_ledger.py`):** every bank adds its IncomeChange at every round start, cumulatively: park player 0 +30 at round 13 (0/3) then +80 per round start (0/4), player 1 +840 over the match; swamp player 1 (Bananza) +160 per 0/4 bank per round start (80 × BonusIncomeMul 2), 25440 in all; the ledger with these balances exactly (§2.3). **A spectator fires the banks itself**: in each of the 42 round-start frames with a bank (park 18, swamp 24) the mirror's income jumps by exactly the sim's bank sum over the towers it shows in that frame; the owner's next net tick then overwrites it with the owner's value, which differs when the owner changed a bank before its own (later) round start: swamp player 1 round 12 (0/3 bought at 9894, 0/4 shown at 9899: mirror +860, owner +960, correction +100 at 9938), rounds 13 / 20 (+160) and 25 (a sell shown 24 frames after the mirror's start: −160 at 23150); park's +80 / −80 / +80 blips are the same lump followed by a stale net tick. The test reads the owner's set 30 frames after the mirror's round start (fitted on swamp to [24, 34)). Bank **money** is verified on the local Sandbox field (session S, 2026-10-21, `test_sandbox_farm_table.py`): the recorded v5 `balance` of the 0/3 bank matches the sim every tick through rounds 1, 2 and 4 (deposits 694 / 763 / 780 per round including the truncated 10 % interest at each round start), the one click (frame 6328) paid the full balance 2162 (the withdrawal is derived from the balance dropping to 0, `inputs` [s-bank]) and both sales match; the diff is clean to tick 7000 (`test_s1_sandbox_diff_clean_through_the_farm_window`). **Verified on an authoritative online client (session P 2026-10-21, `test_private_park_economy.py::test_bank_balance_deposits_interest_and_cap`):** the 1/3 bank's balance (+15 per banana, truncated interest 75 → 82 and 817 → 898 at the round starts) matches every frame with cash compared, and the **MaxMoney cap 5000** is confirmed: the round-16 interest takes 4605 to 5000 (not 5065) and every later deposit is refused (5000 held for 1174 frames). The bank was never clicked in P, so the withdrawal on a non-Sandbox client is still unobserved.
- **A12 farm table (Sandbox session S, step 1; measured 2026-10-21).** Cash per round of a 2/0 farm and a 0/3 bank with one withdrawal, measured by `tests/trace_real/test_sandbox_farm_table.py`, which writes the table between the markers below (rounds 1, 2 and 4: round 3 was skipped by the HUD round picker and both farms were sold in round 4; more rounds would only repeat the 7 × 60 bananas and the compounding interest). Sandbox sends carry no eco (`CSandboxHud::SendBloons`), so the eco side of farm-vs-eco is the send table of §8.1 (verified by the ledger above): a 2/0 farm yields 420 per round (7 bananas × 60) against an eco of 250 start + the §8.1 `IncomeChange` of every send, which is the `meta.json` arithmetic.
<!-- A12 farm table: begin (written by tests/trace_real/test_sandbox_farm_table.py) -->
| Round | Farm 2/0 collections (pickups) | Farm cash | Bank deposits + interest | Bank withdrawal | Income payouts |
|---|---|---|---|---|---|
| 1 | 6 | 360 | 694 | - | 1680 |
| 2 | 7 | 420 | 763 | - | 1550 |
| 4 | 5 | 300 | 780 | 2162 (frame 6328) | 1020 |

(Measured from trace `btdb_20261021_120854_park_Sandbox_m1.btrace` by `tests/trace_real/test_sandbox_farm_table.py`: rounds 1, 2 and 4 are the rounds the 2/0 farm stood through (round 3 was skipped by the HUD round picker, both farms were sold in round 4); a round's farm cash is what the user's hover collected of that round's 7 bananas at 60 each; the bank's row is its deposits plus the 10 % interest at the round start; the one withdrawal paid the full balance.)
<!-- A12 farm table: end -->
- **Each shot:**
  - `RandomFire` (range 120, a random 0–2 s delay) spawns a `Collectable`.
  - Value: `lerp(MoneyRange…, u)` × CGameRules+0xdc (INFERRED `CollectableIncomeMul`), truncated (`CCollectableTask::FireAt` @0x1003b6218). `u` comes from the **tower RNG**.
  - Collection (`Collect` @0x1003b6650) pays `trunc(Mod.CollectableMoney(value) × MoneyMultiplier)`.
- **Expiry.** The collectable expires after 15 s of real time and is lost unless `GivesCashWhenExpired` is set (default false).
- **Manual collection:** a touch within CollectionRadius 50 of the collectable's current position. The collectable moves Forward at 250 u/s with SpeedDecay 0.95 per tick and KeepOnScreen.
- **Spawn motion (CONFIRMED, RE-ECO).** `CCollectableTask::FireAt` calls the movement at 0x1003b655a–0x1003b656c. `CForwardMovement::OnWeaponFired` @0x1003f4e76 places the collectable at the **fire position** (the farm, not the RandomFire target) and normalises the fire direction (origin → target point). It then decelerates towards the target. A zero direction does not move.
- **KeepOnScreen (CONFIRMED structure, values OPEN).** `CForwardMovement::Process` @0x1003f4f3e **clamps** the position to the bound and negates that velocity component; it does not mirror. The bounds come from the map-area rect `CMap+0x68/+0x70` (`CMap::Load` @0x100227955), with the inner x edge moved by ±10 (@0x100b16c90) and the y top by +30 (@0x100b0f0f0). The rect values need a dynamic read.
- Collections are sent to the opponent in batches every 0.2 s (§1.3).

### 6.4a CCollectableTask in full (CONFIRMED, WS9)

**Keys** (`CWeaponFactory::ReadTask` 0x1000b6c80–0x1000b70e1) and ctor defaults (@0x1003b576c):

| Key | Offset | Default |
|---|---|---|
| MoneyRange | +0x1f8 | (0, 0) |
| MoneyRangeIncreasePerRound | +0x210 | (0, 0) |
| LivesRange | +0x248 | (0, 0) |
| MoneyMultiplier | +0x228 | 1.0 |
| LivesMultiplier | +0x260 | 1.0 |
| Duration | +0x264 | **−1 (never expires)** |
| CollectionRadius | +0x26c | **0** |
| Bank / LimitHealth / AutoCollect | +0x270 / +0x271 / +0x272 | false |
| GivesCashWhenExpired | +0x275 | false |
| BonusMultiplierForManualCollection | +0x278 | 0 |
| LoopAnimation / ClickOnly | +0x27c / +0x27d | false |

Runtime: +0x268 elapsed, +0x273 movement on (1), +0x274 not-yet-collected (1), +0x280 UID.

**FireAt** @0x1003b6218:
1. `lo/hi = MoneyRange + round · MoneyRangeIncreasePerRound` (float32). `round` is profile+0x148, which
   `CGame::HandleEvent(CRoundStartedEvent)` @0x1002178db copies from `CRoundManager+0x28` at each round start
   (`CGameProfile::StartGame` 0x10024e1b5 seeds it from the setup). This also identifies the round argument of §6.2a.
2. **Two tower-RNG draws, always** (0x1003b6328, 0x1003b63fd). `u = cvtsi2ss(state) · 4.656612873077393e-10f`
   (same scaling in `CIncomeChangeTask::FireAt` 0x10062e3a3; knob `tower_rng_unit` settled to "x_over_2_31").
   - money (+0x1e8) = `trunc(lerp(lo, hi, u1) · CGameRules+0xdc)`;
   - lives (+0x238) = `trunc(lerp(LivesRange, u2))`.
3. Bank: `CWeapon::AddFunds(Mod.CollectableMoney(money))` then Terminate. **No MoneyMultiplier.** `AddFunds`
   @0x10036e1d8 caps the balance at MaxMoney (knob `bank_deposits_capped` settled).
4. The movement's OnWeaponFired gets the FireAt position and direction.
5. AutoCollect (+0x272): `Collect()` at once (0x1003b65d6–0x1003b6605). Without it, `RemovePendingCollectable(uid)`
   only collects a copy that the network already reported as collected.

**Process** @0x1003b67f8: only when Duration > 0, `elapsed += dt`; at `elapsed ≥ Duration` it calls `Collect()` if
GivesCashWhenExpired (and not yet collected), otherwise Terminate, **without moving that tick**. Otherwise the
movement runs. Knob `collectable_expiry_compare` settled to ">=".

**Collect** @0x1003b6650:
1. Clear +0x274.
2. If BonusMultiplierForManualCollection > 0 and **not** `Duration < elapsed`: `MoneyMultiplier += bonus`. A
   collectable with Duration −1 never gets the bonus; one collected on its expiry tick gets it only when
   `elapsed == Duration` exactly.
3. If `Mod.CollectableMoney(money) != 0`: money event `trunc(float(Mod(money)) · MoneyMultiplier)` (`GetMoney`
   @0x1003b6952). `CModifierStack::CalculateCollectableMoney` @0x1002b821e truncates after every `x·a + b`.
4. If lives != 0: `CGiveLivesEvent(limit = LimitHealth, n = trunc(LivesMultiplier · lives · profile+0xcc))`.
   profile+0xcc ("GP_HG") is 1.0, set to 0 by `UseSingleLife` (rules+0x3b4, `CGame::LoadGameProfile` 0x100215f0c)
   and by `CGame::DisableHealthGain` from `ProcessSuddenDeath` (not modelled; CONFORMANCE G7).
5. `CreateSubTasks` @0x1003b6a08: every child (`ConstructSubTasks(this, v, nullptr)`, no subtask filter), fired with
   `FireAt(nullptr, position, direction)` in order. TextEffects only get their text. This is how Heli Vital Supplies
   alternates its money and lives drops (ChangeSubtaskEnabled children).
6. Terminate.

**Lives** (`CGame::HandleEvent(CGiveLivesEvent*)` @0x100217dd0): ignored once the game is over (+0xe16) and on the
mirror (+0xe10). With the limit flag and `lives + n > HealthLimit` (unsigned; rules+0x130 "GR_HLim" = `HealthLimit`,
default 150 from `SGameRulesInfo` 0x10008a412) it sets `n = HealthLimit − lives`, which **lowers** lives that are
already above the limit. `CGameProfile::AddHealth` @0x100247fa4 turns `n ≥ 1001` into −2 (anti-cheat), then
network event 9 sends the new total.

Code: `engine/collectables.py`, `match/economy.give_lives`. Tests: `tests/ws9/test_ws9_collectables.py`.

### 6.4b Monkey Farmer: CCollectCollectableTask from a weapon (CONFIRMED unless noted)

**Data.** `TowerDefinitions/MonkeyFarmer.tower`: BaseCost 1, PlacementRadius 10 (land only), no upgrades
(`CanUpgradeInMenu` false), `CanBePlacedMultipleTimes` false, slot 0 active. `MonkeyFarmer.weapon`: TargetRange 160
(× 0.625 = 100, the trace's weapon range), CooldownTime 0, FireDelay 0, `RequiresTargetToFire` false, one task
`CollectCollectables` {Range 100, Speed 300, CollectionDelay 0.5, AnimateOnCollection}. RoboFarmer is the same with
Range 100000, Speed 900.

**Lobby and price.**
- `LobbyRules.ShouldAllowMonkeyFarmer` (Default.mode true, CardBattle.mode false) lets a player bring farmers; the
  farmer is not a loadout slot (sim: `RulesInfo.should_allow_monkey_farmer`, `match.farmer_refusal`).
- **Free:** `tower_placement::buy_tower` @0x10053d749 calls `CGameProfile::TryUseInventoryTower` (0x10053d7c8);
  a lobby-declared farmer is in the game profile's inventory, so it succeeds and returns before `RemoveMoney`.
- INFERRED: the player's loadout must hold a BananaFarm (Description "You must have a Banana Farm to use him";
  `AbilityIcons.json` lists the farmers under BananaFarm).
- **No count limit** despite `CanBePlacedMultipleTimes` false: the Battles TV trace has three farmers on field 0
  (ticks 393, 499, 604) and two on field 1 (250, 1138). The lobby-declared count (`SOpponentDeclaredMonkeyFarmers`)
  is not modelled.

**Task** (`CWeaponFactory::ReadTask` 0x1000b2241–0x1000b2386, all keys read raw, no 0.625 scale): `Range` → +0x1ec,
`Speed` → +0x1e8, `CollectionDelay` → +0x20c (optional), `AnimateOnCollection` → +0x208 (visual). The ctor
(@0x1003b7742) zeroes +0x1d8..+0x214, so +0x214 ("cursor task", set only by `CGameHudScreen::CollectableInput`) is 0.
- `FireAt` @0x1003b7936 (+0x214 clear): the point +0x1e0 = `CWeapon::GetUserTower()->GetPosition()` (the farmer,
  not the launch point); the task moves there; `FindTarget` @0x1003b7a0c runs
  `FindTasksInRange(collectables, position, Mod.TargetRange(Range))` (the task's modifier stack +0x180) and takes
  the first pickup in task order that is alive (+0xf0 clear), uncollected (+0x274) and not ClickOnly (+0x27d; only
  cursor tasks accept those). Claimed: the pickup's +0x274 is cleared and the task lives. None: Terminate at once.
- `Process` @0x1003b7afa: target gone or dead → Terminate; `elapsed += dt`; once `elapsed ≥ CollectionDelay` the
  pickup's own movement stops (+0x273 = 0) and `MoveTarget` @0x1003b7bbe pulls it toward +0x1e0 at `Speed`
  (+0x1e8, raw); arrival (`|e|² ≤ 4` or passed) snaps it there and `Collect` @0x1003b7cfe pays it
  (`CCollectableTask::Collect`) and terminates. Same code as the cursor pull (§6.4, `engine/collectables.py`).
- **Verified (Battles TV trace `btdb_20261017_164552_swamp_Arena_m1`, field 1):** the farmer placed at tick 250
  fires every 2 ticks from 251 (CooldownTime 0 through the weapon state machine); a pull that claims a pickup is
  listed alive, the others are listed once, already dead. Claims at frames 251 and 259, collections at 296 and 294,
  the next claim at 337: the sim matches all of them tick for tick.

Code: `engine/collectables.fire_collect_collectables` (registered as task `CollectCollectables` in
`engine/tasks/special.py`), `match/match.py` `farmer_refusal` / `_do_place`, `trace/inputs.py` `LOBBY_TOWERS`.
Tests: `tests/verify/test_monkey_farmer.py`.

---

## 7. RNG

### 7.1 Generators (CONFIRMED)

| Generator | Formula | State | Consumers |
|---|---|---|---|
| Tower RNG (MINSTD) | `x = x·48271 mod (2³¹−1)` (imul 0xbc8f) | `CBaseTower+0x330`; copied to sub-objects in the tower's `+0x128` list | projectile spread and random sprite rotation (`CProjectile::FireAt` @0x10041a1ec / @0x10041a3f8; the cosmetic draw advances the RNG too), `PercentageChance` (`CApplyStatusEffectTask::Apply` @0x100395da7, @0x1003964c5), banana value (`CCollectableTask::FireAt` @0x1003b6304), `CMoneyChangeTask` @0x10059754f, `CIncomeChangeTask` @0x10062e376, `CLaunchAircraftTask` @0x1003e4c2f / @0x1003e5130, `CMotionCurveMovement::OnWeaponFired` @0x1003fcd15, `CChainWeaponTask::ProduceNoise` @0x1003a115a (lightning visuals, still advance it), `CMoveToPathStatusEffect`, `CVacStatusEffect`, `CMoveOnCurveStatusEffect`, `CScreenWipeTask` (`random_shuffle<…, TowerRNG&>` @0x10060c842), power towers (`CPowerFactory::CreatePowerTowerInstance` @0x10012b4b3, `FirePowerTasks` @0x10012b7ad), `CGameScreen::UpgradeTowersFromBoostActivation` @0x1004d0127 |
| Lehmer (minstd_rand0) | `x = x·16807 mod (2³¹−1)` (imul 0x41a7) | `CRandomFireTask+0x210`, seeded from the tower RNG in `CRandomFireTask::FireAt` @0x10041c001 | random target points: `GenerateRandomPoint` @0x10041beca draws an angle and a radius as `x·4.656613e-10`; also `ReSeedTowers` |
| Round RNG (MINSTD) | as above | `CRoundFactory+0xa4`; `CRoundFactory::Seed` @0x1000945c8 maps the seed into [1, 2³¹−2] | freeplay generation (`GenerateBloonType` @0x10009310e, `GetBloonCount` @0x10009324f) |
| Local MINSTD in `ApplyBloonAdjustments` | MINSTD | seeded per spawn with counter + `CBloonManager+0x3150` (the round seed, not a generator; corrected WS9) | Cobra BloonAdjustment @0x10010d3dd (picks 1 of 3), ES §6.1d |
| libc `rand()` (stub @0x1009bc12e) | libc | global | gameplay only in `CRandomFireTask::FireSubTasks` @0x10041c3aa (±5 jitter when no path point is found within 100 tries); otherwise visual (particles, pops, SFX) |
| `clock()` (stub @0x1009bbc66) | — | — | seeds a new tower: `CGame::HandleEvent(CTowerSpawnedEvent)` 0x1002184b9–0x1002184e6 sets `tower+0x330 = clock() mod (2³¹−1)`, with 0 → 1. CPU time since process start, so **not reproducible** (sim: `new_tower_seed = "stream"`) |

libc `rand()` is seeded by `srand(time(NULL))` in `CApp::PreRenderInit` (0x1007487a1) and `LoadContent` (0x10001d3c7). It is **not reproducible** either (sim: `libc_rand_source = "stream"`). CONFIRMED, RE-ECO.

### 7.2 Seeding and sharing (CONFIRMED unless noted)

- **Round seed.** Every `SHostStartingARound` carries a seed (field `+0x1c`, from the host's `CRoundFactory+0xa8`). Both clients seed **both** players' round factories with it (`StartRound` @0x1004d2d92, `HandleEvent(CRoundEndedEvent)` @0x1004d7a33, `HandleHostStartingARound` @0x1004dbdbb / @0x1004dbdd2). Freeplay rounds are therefore identical for both players and on both machines.
  - [RE-BLOONS] CONFIRMED: the global `CRoundFactory` (created in `CBloonsTD5Game::LoadContent` @0x10001d84c) stores `clock()` in `+0xa8` in its constructor (@0x10009345c–0x100093461) and nothing writes it again, so the seed is the **same value for every round** of the app session, and every round start / end resets the factory RNG (`+0xa4`, `Seed` @0x1000945c8) to it. The value (CPU time at load) is not reproducible: the sim draws it once per match (`round_seed_source = "constant"`). It also goes to both bloon managers' `+0x3150`. OPEN detail: on the host, `StartRound` @0x1004d2d8b reseeds only the opponent slot's factory; `HandleHostStartingARound` reseeds both only for rounds ≤ 1 (@0x1004dbd9b).
- **Tower reseed at every round start.** `CGameScreen::ReSeedTowers(unsigned)` @0x1004d2998 is called by the host in `StartRound` (@0x1004d2e09) and by the guest in `HandleHostStartingARound` (@0x1004dbe0f).
  - Its **seed argument is ignored**: `esi` is clobbered before use.
  - It walks slot 0's tower list, then slot 1's, in container order. Starting from `x = 1`, it steps `x = lehmer16807(x)` (values < 2 become 1), writes `x` to `tower+0x330`, then takes one more step for each entry in the tower's `+0x128` list. The sequence runs continuously across towers and across both players.
  - **Simulator rule:** after each round start, a tower's RNG state is a pure function of its index in the global tower order (slot 0's towers first, then slot 1's). A tower placed mid-round draws from a `clock()` seed until the next round start, so its random spread and chance rolls are not reproducible in that round.
  - Which slot (0 = host) the bot occupies decides whether the opponent's towers come before or after its own. INFERRED: slot 0 is the host.
- **Upgrade.** Buying an upgrade advances that tower's RNG by one MINSTD step and copies the state to its sub-objects (`CGame::HandleEvent(CTowerUpgradedEvent)` @0x100218938–0x10021898b; type-0 games only).
  - **On a mirror** (type 1: the opponent's field, or both fields of a spectator) the step is skipped (@0x100218911) and the tower takes the owner's new state from `SOpponentUpgradedATower` (event 17, +0x14, sent @0x1002189d4; applied by `CNetworkGameController::HandleEvent<17>` 0x10021ce6c–0x10021ced9: mod 2³¹−1 with 0 → 1, copied to the +0x128 list). The owner's and mirror's RNGs are not guaranteed equal, so the upgrade can jump the mirror's RNG by any number of steps (mine trace tick 4288: 25). Sim: `UpgradeTower.rng_state` under `MatchConfig.spectator` (`engine.towers.apply_upgrade(mirror=True)`); a non-spectator match still models the opponent's field as authoritative.
- **Sharing.** The two players do not share a run-time stream; each tower draws from its own state.

---

## 8. Sends

### 8.1 Sender side (CONFIRMED)

`CBloonSpawningScreen::SendBloons` @0x1004b4bcc:
1. Refuse the send if the target's queue is full. `CRoundManager::IsBloonSendQueueFull` @0x100157302 checks size(`rm+0x48`) ≥ `CGameRules+0x3a4`, which is 5, on the sender's **mirror** of the target field (see "Mirror rule" below).
2. Require cash ≥ cost.
3. `RemoveMoney(cost)` and `UpdateIncome` on the **sender's** profile, applied at once.
4. `CRoundManager::SendBloonWave(waveId, set, camo, regen, sendNet = 1, toSelf = 0)` @0x1001567ae on the **mirror** of the opponent's game.
   - It builds an `SWaveInfo`: type, camo, regen, Quantity (+8), Interval (+0xc), duration = Quantity × Interval (+0x10), `sent = 1` (+0x14).
   - **No `BloonSpawnTimeMul`/`BloonSpawnGapMul` is applied to sends.** Confirmed dynamically under `Modes/Speed.mode` (BloonSpawnTimeMul 0.4666662, BloonSpawnGapMul 0.7): the Battles TV trace `btdb_20261017_164552_swamp_Arena_m1` records a sent RedGroup1 (8 Reds, Interval 0.1) with `interval` 0.1 and `duration` 0.8 and a timer stepping by exactly dt from −0.1 (frames 38-42). Speed mode has no sent-wave spawn-time multiplier; the multipliers only scale natural rounds (`CRoundFactory::Create`, research/rounds.md §2).
   - For every active spawn modifier with the "player sent" flag (4), it copies (IntervalMult, RemainingTime, id) into the wave's modifier list.
   - It pushes the wave to the back of `rm+0x48` and sends network event 18.
5. `BloonSpawnSendToSelf` (`CGameRules+0xab`) is false, so nothing is sent to one's own field.

[RE-BLOONS] CONFIRMED arithmetic and checks:
- **Price** (`CalculateSetCost` @0x1004b43b0, float32): `m = 1.0` × each spawn-modifier cost mult (none in Boosts Only); only for type ≤ 0xfff: `m = f32(m · CamoCostMod)` (rules+0x34c) if camo, then `m = f32(m · RegenCostMod)` (rules+0x35c) if regen; `cost = f32(m · Cost)`. The check is `cash ≥ cost` (@0x1004b4c25) and the charge `RemoveMoney(double(cost))` (@0x1004b4c9b). Camo/regen toggles are global, so a MOAB-class send simply ignores them: **[fix-sends] CONFIRMED** the send is accepted at the base price (type check @0x1004b4543), the wave keeps the flags (`SendBloonWave` stores them in SWaveInfo +4/+5), and `CBloonWave::SpawnBloon` adds Camo/Regen (@0x10034adb7 / @0x10034ade6) only for `AddStatusEffect` to refuse them by the MOAB-class StatusImmunity (Camo, Regen; mask test @0x100172b53). Swamp trace 31189–32826: 17 ZOMGGroup1 sends with camo and regen were accepted; the queued waves show camo=1 regen=1 and the ZOMGs carry neither status (frame 31349). The sim accepts them (`match.sends.quote`, `fs_match.cpp do_send`); the observation menu lists no camo/regrow price for MOAB-class sends (they change nothing).
- **Income change** (`CalculateIncomeChange` @0x1004b4056): `mul = rules+0xac` (float32). With a Monkey Town (`GetNumberOfUpgradedTowers(0x2000 = MonkeyVillage, (3, 0))` @0x10016eb5a: path 0 tier ≥ 3): `f32((1 ± MTIM) · base · mul)` in double, MTIM = double rules+0x160, sign test on `base ≥ 0`; else `f32(mul · base)`; then × the spawn-modifier income mults.
- **Unlock round** (`SBloonSetInfo::CalculateUnlockRound` @0x1000c1cec): `v = max(file + offset (rules+0x30c), 0)` (signed), `r = trunc(f32(float(v) · mult (rules+0x31c))) − reducers`, clamped at 0. Camo / regen toggles use the raw `CamoUnlockRound` (+0x32c) / `RegenUnlockRound` (+0x33c) with no offset (InitLayout @0x100674ec2 / 0x10067519a; `UpdateAvailability` @0x1004b33e6: `round ≥ value`).
- **Verified (send eco, Battles TV traces mine / park / swamp, 2026-10-19, `tests/trace_real/test_send_eco_ledger.py`):** the income change of every derived send (`match.sends.quote().income_change`) sums, with the Dual Eco Boost and bank terms, to the recorded income of all six players (§2.3): 635 sends, 27 distinct (set, camo, regrow), 11 of them regrow and 3 camo + regrow (LeadGroup1 12, RainbowGroup1 6, ZOMGGroup1 −900 on swamp, where `BloonSpawnIncomeMul` 2 doubles every send's eco: RedGroup1 +2, ZOMGGroup1 −450 × 2). Camo and regrow leave the eco unchanged; a camo + regrow MOAB-class send keeps its plain eco. The **cost** per send cannot be checked on a mirror (cash is `SetCash`-synced): P1 (`tests/trace_real/test_private_park_economy.py::test_p1_cash_per_send`).
- **Verified bounds (unlock round, 2026-10-19, `tests/trace_real/test_unlock_round_bounds.py`):** regrow was bought in round 8 on mine (player 1's YellowGroup1 regrow, frame 9726; Arena Default: RegenUnlockRound 8, offset 2), camo in round 14 on swamp (player 0's LeadGroup1 camo + regrow, frame 11684). Both are allowed by the sim's raw modifier rounds (12 / 8); the mine purchase also rules out `camo_regrow_unlock_offset_applies = True` (regrow would unlock at 10). Only a purchase in the unlock round itself proves the value: P1 (`test_p1_camo_and_regrow_bought_in_their_unlock_round`).
- **Queue check:** `SendBloons` @0x1004b4c06 calls `IsBloonSendQueueFull` on the CGame it was given (screen+0x2e8, the local mirror of the opponent's field; `rdx+0xe0 → +0xf8` = its CRoundManager, @0x1004b4bf8).
- **[fix-sends] Mirror rule (CONFIRMED, `UnknownsConfig.sender_queue_check = "mirror"`).** The mirror's queue gets every send at its purchase (`SendBloonWave(sendNet = 1)` @0x1004b4da2) and runs the same head-only queue, so it is the receiver's queue one latency ahead. The receiver never tests the size (§8.2). The only other caller of `IsBloonSendQueueFull` is `battle_cards::can_use_bloon_card` @0x10012ef63. In the sim's lockstep the mirror is the receiver's queue as it will be when the purchase arrives: every queued and in-flight wave of this sender whose last spawn comes on or after the arrival tick (`match.sends.queued_against`, `fs_round.cpp queued_against`; each wave's ticks by the exact `CBloonWave::Process` recurrence). With `network_latency_s` 0 (arrival next tick) that is the queue plus the sends in flight, minus the head when its last bloon spawns in this tick. Evidence (Battles TV trace `btdb_20261017_164552_swamp`): tick 1457, a BlueGroup1 to field 1 was accepted while field 1 held 5 waves (head with 1 bloon left), and field 0 holds 6 waves in frame 3659 (its head spawns its last Green in the next tick). A spectator (`MatchConfig.spectator`) never runs the check: it only receives event 18.

### 8.2 Receiver side (CONFIRMED; handler mapping INFERRED)

`CNetworkGameController::HandleEvent(18)` @0x10021dc1c forwards to `CGameScreen::HandleSentBloonWave` @0x1004dcf4e. That calls `SendBloonWave(…, sendNet = 0)` (@0x1004dd1b3) on the receiver's **own, authoritative** game and charges nobody. **Neither tests the queue size** ([fix-sends] CONFIRMED: `SendBloonWave` @0x1001567ae builds the wave at once), so a queue can hold more than 5 waves when the sender's mirror ran ahead (§8.1). Order within a tick: the message is handled between frames, before `CRoundManager::Process` (G4, §8.3), so an arrival into a full queue whose head spawns its last bloon in that tick is appended (6 waves) and the head then leaves in the same tick's Process. Mine trace (`btdb_20261017_163720`, field 0, frames 13723–13725): 5 waves, the Rainbow head with 1 bloon left; frame 13725 holds the 4 Black waves plus the new regrow BlackGroup1 at −Interval (the old receiver cap dropped it). Test: `tests/verify/test_sends_trace2.py`.

The send therefore enters the receiver's queue **one network latency after it was bought**, at the next tick boundary. The sender's mirror holds the same wave from the moment of purchase. INFERRED: the mapping from vtable slot to function is based on the signature, and this is the only consumer of `SOpponentSentBloonWave`.

### 8.3 Queue processing and spawn timing (CONFIRMED)

**Queue.** `CRoundManager::Process` @0x100155f04:
- Natural waves of the current round all run in parallel (`CRound::Process`).
- The sent queue `rm+0x48` processes **only its head**. When the head has spawned everything, it is deleted, and the next wave becomes head and starts ticking on the **next** tick.
- So the queue is a strict FIFO, one send at a time, and a send waits for the previous one to finish spawning.
- **Arrival in an empty queue (G4, CLOSED 2026-10-17, ROADMAP A4): the head ticks in its arrival tick.** In the Battles TV trace `btdb_20261017_164552_swamp_Arena_m1` (both fields mirrors) every send that arrives in an empty queue is first seen with `timer = −Interval + dt` (frame 38 and frame 1239 on field 1: −0.0833333 for Interval 0.1; the frame before shows no wave), while sends arriving behind a head are first seen at −Interval. So the message is applied before that tick's `CRoundManager::Process` and the new head is processed in the same tick. The sim does the same: phase NETWORK enqueues the wave before ROUND_SPAWNING, which ticks it at once (`engine/spawning.py`, `cpp/full/fs_round.cpp`; the old one-tick wait `head_starts_next_tick` is deleted). The first bloon of a RedGroup1 then comes 12 ticks after the arrival tick (13 timer increments, the arrival tick's included). `SEND_STARTED.starts_tick` is the arrival tick for such a wave and the tick after the previous head's last spawn for a promoted one. **Caveat:** observed on mirrors (spectating); the private-match trace (A5) should confirm the same order on an authoritative receiver.

**Timing within a wave.**
- `CBloonWave::CBloonWave` @0x10034aaae sets `interval = duration / count`, which equals `Interval`, and `timer = −Interval`. **The timer is the raw `−Interval`, not `−interval`** ([p-wave], session P 2026-10-21): the two differ by one float32 ulp where `f32(f32(Quantity × Interval) / Quantity)` rounds, which in this data is only YellowGroup1 (5 × 0.06 → interval 0.059999995). P frame 14507, slot 0: the local YellowGroup1 on the opponent mirror's queue records `interval` 0.059999994933605194 and `timer` −0.05999999865889549 = −f32(0.06). No spawn tick changes (checked for every send); the carried remainder moves by the ulp. Sim: `spawning.sent_wave_runtime` / C++ `fs_round.cpp` start at `f32(−Interval)`, and the decision-side recurrences (`observation.sent_start` / `_head_ticks`, C++ `fs_obs.cpp`, `sendinfer.spawn_offsets`, `analysis.sends.wave_ticks`, `rushes.first_spawn_ticks`) start there too; `tests/verify/test_sent_wave_start_timer.py`.
- `CBloonWave::Process` @0x10034ab98, each tick:
  1. `timer += dt`;
  2. `mult = Π IntervalMult` of the wave's modifiers; a modifier whose remaining time is below 0 is dropped, otherwise its remaining time is reduced by dt;
  3. if `timer ≥ interval × mult`: spawn **one** bloon and `timer −= interval × mult` (the remainder is carried).
- Result: bloon k (1-based) spawns about **(k+1) × Interval** after the wave becomes head. The first comes at 2 × Interval and the last at (Q+1) × Interval, each rounded up to the next tick, with at most one bloon per tick.

**`CBloonWave::SpawnBloon`** @0x10034ac64:
1. Decrement the count.
2. Build the bloon, then add the Camo and Regen statuses if flagged.
3. Add `CFreeplayStatusEffect` when round > `CGameRules+0x2c`.
4. Call `CBloonManager::Add(b, sent = true)`, which:
   - applies the spawn modifiers (Bloon Boost, §9.2);
   - halves the health of sent MOAB-class bloons while round < `CGameRules+0x3c` (DifficultyMOABFullStrengthRound 30);
   - places the bloon at the start of the map's send path.

**Verified (sent MOAB-class health, 2026-10-19, `tests/trace_real/test_sent_moab_health.py`):** first-frame `max_health` against `engine.bloons.initial_health`. Sandbox trace `btdb_20261017_001524_p99111_m1` (round 0): MOAB 100 (frame 465), BFB 350 (499), ZOMG 2000 (513), children MOAB 200 (2938), BFB 700 (4744). Battles TV mine: sent MOABs at round 18 on both fields, 100 (20301, 20422); park: round 19, 100 (21491). Swamp: from round 30 on a send is at full health times the ramp `1 + (round − 31) × 0.4`: ZOMG 5600 / 7200 / 8800 at rounds 32 / 33 / 34 (31201, 31432, 33501), children BFB 1260 / MOAB 360 at round 33 and BFB 1540 / MOAB 440 at round 34. Every MOAB-class bloon of the four traces (19 + 2 + 1 + 499) has the sim's sent or unsent value for its round. A sent MOAB on an authoritative receiver (P1, round 18) is still to come.

Sent bloons are never in the natural-bloon list, so they never hold a round open (§2.4).

## 9. Powers in Boosts Only

### 9.1 Loading, trackers, cooldown, initial charge (CONFIRMED)

**Ruleset.**
- `RuleSets/FreePowerups_BoostsOnly.ruleset` lists the rules `["FreePowerups", "BoostsOnly"]`, layered on `Default.mode`.
- `BoostsOnly.mode` sets `PowerGlobalCooldown 0`, `MaximumPowers 3` and `ForcedPowers [TowerPower_Boost, BloonPower_Boost, TrackPower_RedHotSpikes]`. `ForcedPowers` is parsed in `CLobbyRuleFactory::Create` @0x1001e4cee.
- `FreePowerups.mode` sets `PowerEnergyCost 0`.

**Trackers.** `CGameProfile::StartGame` @0x10024e100 builds one `PowerUseTracker` per power (0x10024e4c3–0x10024e556) with:
- CDMin = `MinCooldown`, CDMax = `MaxCooldown`, max uses = `Count`;
- **initial elapsed = `MaxCooldown × 0.5`** when `HasInitialCooldown` (SPowerInfo+0x17c, default true) is set, else `MaxCooldown`.

**Tracker methods.**
- `GetCooldownDuration` @0x100246b8c = `max(CDMax − Σ reducer towers, CDMin)`. Boosts Only has no reducer towers, so it is **30 s** for both boosts.
- `Update(dt)` @0x100246a4a: `if elapsed < duration: elapsed += dt`.
- `IsReady` @0x100246a9e: `elapsed ≥ duration`.
- `Use(true)` @0x100246988: `uses += 1; elapsed = 0`.

**Initial charge.** Tower Boost and Bloon Boost start at 15/30 and become usable **15 s after game start**. Red Hot Spikes (MaxCooldown 0) is ready at once.
- `CGameProfile::Process` updates the trackers every tick from game start, including the `InitialRoundDelay` (`CGame::ProcessGame` is not gated on rounds).
- So the first boost is available about 9 s into round 1.
- **Exact tick (CONFIRMED arithmetic, RE-ECO): 901 updates, not 900.** `Update` @0x100246a4a adds float32 dt (addss at 0x100246ae6) while `elapsed < duration` (jae at 0x100246a7b), and `IsReady` uses `≥` (setae at 0x100246ac5). 15.0f plus 900 additions of 0.016666668f is 29.99977, so the 901st update reaches 30. `CGameProfile::Process` @0x10024aa5e calls `Update` at 0x10024aa8e from `CGame::ProcessGame` (0x100214194), after systems and map.
- **Sandbox trackers (observed, session S 2026-10-21, NOT modelled):** on a Sandbox field the first frame's trackers hold `elapsed` = `MaxCooldown` (no half charge: Lightning Bolts 4, Juggerlanche 8, Glue Storm 20, Spike Storm / Shield 30; the MaxCooldown-0 powers stay at 0) and `uses` is never counted (nine activations in S, every tracker at 0); a use still resets `elapsed`. The Sandbox diff ignores the trackers (`SANDBOX_IGNORE`), so the sim keeps the match rules; `trace.inputs` reads a Sandbox use from the power tower's tasks ([s-powers]) rather than from `uses`.
- **A local Track power's tasks are created after the tick's phases ([s-late], session S 2026-10-21):** Lightning Bolts used in frame 8690 ticks its `CFireOverTimeTask` first in 8691 (bolts at 8690, 8721, 8751, ...: the 0.5 s timer is reached 31 frames after the use, not 30) and Juggerlanche's first juggernaut leaves one frame after its use (9838 → 9839, 10324 → 10325), exactly as a mirror's network-event power (§9.4 "late"). `trace.inputs.LATE_POWER_CATEGORIES` applies to every field (`tests/trace/test_spectator_inputs.py::test_track_power_uses_are_late_on_a_mirror`); the match layer's `late` timed actions already ran after `_full_tick`.
- **Verified (real trace, 2026-10-19, ROADMAP A6, gap G2 closed):** Battles TV trace `btdb_20261017_163720_mine_Arena_m1`, slot 0. Tower Boost and Bloon Boost `elapsed` = 29.96644 (frame 898), 29.98310 (899), 29.99977 (900), 30.01644 (901), then frozen at 30.01644 (no update once `elapsed ≥ duration`). Frame t holds exactly 15 + t float32 dt, so the first update is in frame 1 (the trace's frame numbering, in which round 1 starts at frame 360) and the tracker is first ready in frame 901. The sim's trackers hold the same float32 values in the same frames under the diff's offset 1. A use comes before the tick's update: the Tower Boost use in frame 10817 shows `elapsed` = dt in its own frame. So the earliest accepted use is sim tick index 901 (frame 902). Tests: `tests/trace_real/test_boost_ready_tick_mine.py`, `test_engine_powers::test_boost_first_ready_game_confirmed`. Seen on a spectator mirror (a network event). **Local press verified (session P 2026-10-21, ClassicRules, `test_private_park_powers.py::test_track_power_press_sets_the_global_lock_in_the_use_frame`):** the Monkey Glue use at 9298 shows `uses` 1 and `elapsed` 0 on the tracker and `global_cd` = 4.0 − dt in the use frame itself (the press and the global lock come before the tick's decrement; the lock then counts down by dt per frame), and its tasks run from the next frame ([s-late]); Improved Bloon Boost at 17461 the same.

**`PowerCooldownMultiplier` is dead config.** It is stored at `CGameRules+0x2e0` (`GR_PCMult`, `CGameRules::CGameRules` @0x10029c8e9–0x10029c932), but an exhaustive scan of every `0x2e0(` displacement on a `CGameRules` base found no reader. The real cooldown is the raw `MaxCooldown`, **30 s**. This answers the open question in `research/README.md`.

**Global cooldown and energy.** On use, `CPowerButton::UsePower` @0x10046594a:
1. calls `SpendEnergy` (cost 0 here);
2. fires `CPowerPlayedEvent`;
3. calls `tracker.Use(true)`;
4. sets `profile+0x240/+0x248 = PowerGlobalCooldown` (`CGameRules+0x2f0`), which is **0** in Boosts Only.

`CPowerButton::ButtonPressed` @0x100464f90 refuses use while `profile+0x240 > 0`. INFERRED: it also refuses while the tracker is not ready or uses ≥ Count. **Count = 3** for each of the three powers.

**Dispatch.** `CPowerButton::FirePower` @0x100465736:

| Category | Local call | Network event |
|---|---|---|
| 3 (Tower) | `CGameScreen::ActivateTowerBoost` @0x1004d44a8 | 32 |
| 4 (Bloon) | `ActivateBloonBoost` @0x1004d4eaa | 33 |
| other (Red Hot Spikes) | `CPowerFactory::FirePowerTasks` @0x10012b5aa | 51 |

The receiver mirrors the effect and consumes a use on its copy of the tracker (§1.3).

### 9.2 Tower Boost (CONFIRMED unless noted)

**Data** (`TowerPower_Boost.weapon`): a TowerModifier with Range 100000, PriorityLevel 1, Duration 12, `ModifyNewlySpawnedTowers` false, `ModifyMovingTowers` false, NumPersists −1, Cooldown `[0.55556, 0]`, FireDelay `[0.55556, 0]`.

**Activation.** `CApplyTowerModifierTask::FireAt` @0x100399e68:
- Collects towers with `CTowerManager::GetTowersInRange` @0x10016e580 (strict `d² < r²`; with r = 100000 × 0.625 = 62500 world units, §1.5, that is every tower of the player).
- Adds the modifier to each of them and to each of their `+0x128` aircraft (0x10039a22e–0x10039a26e, with no range or filter test). [RE-AIR] Aircraft are reached despite `ModifyMovingTowers` false: that flag (`+0x24a`) only subscribes the task to `CTowerMovedEvent`. Sentries are not in `+0x128`; they are tower-manager candidates of their own. `ApplyToUserTower` adds the user tower alone.
- Does not subscribe to tower-spawned or tower-moved events, so **towers placed during the 12 s are not boosted**.
- The modifier applies only to the caster's own towers (TargetingSide Self). INFERRED: the exact owner filter instruction was not isolated.

**Effect.** Cooldown and FireDelay × 0.55556.
- The weapon state machine re-evaluates `Mod.Cooldown(CooldownTime)` every tick against the elapsed timer (§6.1). **A cooldown already running is shortened at once, and lengthened back at once when the boost ends.** CONFIRMED from the per-tick comparison.
- Projectiles already in flight keep their fire-time snapshot (§6.2).
- Abilities are not affected (they use `AbilityCooldown`).
- Boosts stack multiplicatively with other modifiers on the same level, such as an opponent's Slow. Stackable defaults to true.
- **Re-activation stacks (CONFIRMED, RE-ECO).** `CApplyTowerModifierTask::AddModifier` @0x100398be8; the constructor defaults are ReplacesPriorityLevel (+0x3eb) = 0 and Stackable (+0x3ec) = 1 (0x100398022), and the data keys are read at 0x100398885 / 0x1003988bd. A second Tower Boost during the first adds another ×0.55556 modifier (sim: `power_reactivation = "stack"`).

**Duration.** `Process` @0x10039a3c4: `elapsed += dt`, and the modifiers are removed when `elapsed ≥ 12.0`. It counts real time, also between rounds.
- **Verified (real trace, 2026-10-19, ROADMAP A6 / A7, gap G3 closed): 721 modifier updates, 720 boosted TOWERS phases.** Battles TV trace `btdb_20261017_163720_mine_Arena_m1`, slot 0, Tower Boost used in frame 10817. The task is added before `CGame::Process` and so runs in its creation frame (§2.1 queues only tasks created during the pass). The `CApplyTowerModifierTask` is listed alive in frames 10817-11536 and with dead = 1 in frame 11537, whose update takes `elapsed` from 11.999989 to 12.016655 (the tracker, reset in frame 10817, carries the same float32 sum). Tasks run before towers (§2.1), so the towers are boosted in frames 10817-11536: in the activation frame the Monkey Apprentice's three weapons fire at timers 0.55 / 1.35 / 1.82 s against boosted cooldowns 0.492 / 0.937 / 1.167 s; frame 11537 is not boosted. `diff --ignore player.cash --ignore player.income --max-ticks 11560` is clean over the window: weapon `state` / `timer` / `shots` of every boosted tower on every tick, with the modifier gone in the tick where `elapsed ≥ 12.0`. The sim removes it in the TASKS phase of the same frame. Tests: `tests/trace_real/test_tower_boost_window_mine.py`, `test_engine_powers::test_tower_boost_boosts_exactly_720_tower_phases`. A second full window and re-activation stacking still wait for recording P1 (ROADMAP A7).

### 9.3 Bloon Boost (CONFIRMED unless noted)

**Data** (`BloonPower_Boost.weapon`): `ApplyBloonSpawnModifier` with Duration 12, SpeedMultiplier 1.2, Affects `"PlayerSent"` (flag 4). `AffectsChildren` defaults to true and `Persists` to −1.

**Activation.** `CApplyBloonSpawnModifierTask::Apply` @0x10018ebd8 builds an `SBloonSpawnModifier` (constructor @0x100106ece) and calls `CBloonManager::AddBloonSpawnModifier` @0x100109586 and `CRoundManager::ApplyModifierToWaves` @0x100156df2. The latter copies the Interval multiplier, which is 1, so spawn timing does not change.
- Bloon Boost targets the **opponent's** game.
- The caster applies it to its mirror of the opponent at once.
- The opponent applies it to its own, authoritative game when event 33 arrives. The window therefore starts one latency later on the field that matters.
- **[fix-sends] A spectator** receives the cast as one message and fires the power on its mirror at once (`HandleActivatedBloonBoost` @0x1004db6aa → `ActivateBloonBoost` @0x1004d4e46 → `FirePowerTasks` @0x1004d52b3): the window starts before the BLOONS upkeep of the tick whose frame first shows the caster's new use. The sim does this under `MatchConfig.spectator` (`match.powers.activate_power`; a normal match keeps the `bloon_boost` message). Swamp trace (field 1): use in frame 1438; the Red spawned in frame 1440 carries 11.950001 = 12 − 3 dt; the whole group loses BloonSpeedBoost in frame 2158 (the old one-tick-late window expired everything one tick late, the survey's "status lives one tick too long"). The status rule itself (duration = remaining at spawn, `remaining −= dt`, expired at ≤ 0 by `CModifySpeedStatusEffect::Process` @0x1001e1d54, children get the full duration back) matches the trace exactly and is unchanged.

**Lifetime.** `CBloonManager::Process` decrements `RemainingTime` each tick and removes the modifier at ≤ 0. The test is "> 0 before subtracting", so the modifier lives one tick past zero.
- **Verified (real trace, 2026-10-19, ROADMAP A7):** both Bloon Boost windows of the Battles TV Speed Bananza trace (player 1 at frame 1348 onto field 0, player 0 at 1438 onto field 1) diff clean through tick 2972: spawn window, children's copies, both statuses on every bloon, and every bloon position under the ×1.2 speed (`tests/trace_real/test_battles_tv_speed_bananza.py::test_battles_tv_speed_bananza_powers_clean_through_2972`).

**At spawn** (`CBloonManager::Add` @0x100109612, around 0x1001097ba–0x100109838):
- A sent bloon that **spawns** while the modifier is alive gets `CModifySpeedStatusEffect(BloonSpeedBoost 0x100000, ×1.2, duration = RemainingTime at spawn, layers = AffectsChildren ? −1 : 1)`.
- Bloons already on the track are not affected.
- It does not matter when the send was bought, only when the bloon spawns.

**Consequences.**
- A bloon spawning 10 s into the window is ×1.2 for only 2 s.
- The boost is a speed status, so it multiplies with slows (§3.1).
- Children copy the status (`GetCopy` @0x1001e1c90 resets the copy's remaining time (+0x18) to the **full** original duration (+0x14) unless +0x84 is set), so each child gets the whole remaining window again. **CONFIRMED (RE-ECO):** `PopBloon` calls `GetCopy` at 0x10010b7ce, and `CBloonManager::Add` creates the status with +0x84 = 0 (0x10010980a).

**[fix-sends] Visual statuses (CONFIRMED, step 7 of `Add`; no gameplay effect, but part of the bloon's status mask).**
- `ParticleEffect` set (Bloon Boost: `bloon_boost_status.json`), whatever the SpeedMultiplier: `CParticleEffectStatusEffect(BloonSpeedBoostEffect 0x200000, RemainingTime, layers = AffectsChildren ? −1 : 1, sprite, the modifier's filter)` (0x10010983d–0x100109921; ctor @0x1001fa5ba sets duration = remaining). `Process` @0x1001fa93a: `remaining −= dt`, expired only when `0 > remaining` (0x1001fab45; the speed status at `0 >= remaining`). `GetCopy` @0x1001fa830 builds the copy with the parent's **remaining** time as its duration. Swamp trace frame 1705: the Red 480 popped from the Blue 308 carries BloonSpeedBoost 11.433342 (full) and BloonSpeedBoostEffect 7.533388 (the parent's remaining); the copies expire with the group in frame 2158.
- `CompoundEffect` (`{type}_trail.json`, MOAB/Turbo/Empowered boosts): added only when the scene for the bloon's current type loads, i.e. MOAB, BFB, ZOMG (BloonSprites has `moab/bfb/zomg_trail.json` only): `CVisualStatusEffect(MOABSpeedBoostEffect 1<<35, RemainingTime, layers 1)`, +0x78 = −1, +0x7c = 1 (0x100109a23–0x100109a77): `Process` @0x10059fb2c expires it at `remaining <= 0` (no second sprite); one layer, so a pop or regrow drops it.
- `BonusHealthEffect` (`armour_overlay_{type}.json`, Beefy/Empowered MOABs): `CVisualStatusEffect(MOABHealthBoostEffect 1<<36, armour, armour_destroyed, Duration, layers 1)` with +0x78 = the bonus health (f32(HM·maxH) − maxH, or −1), +0x7c = 0. It never expires by time; its end is decided in `Process` from the bloon's health against Apply's health (+0x74) and the CAnimationSystem state of the "_destroyed" sprite (time vs length, PlayOnce of a 0.25 s scene). **Not emitted by the sim** (cosmetic animation state; lldb: watch +0x58 of the effect after the armour breaks).
- Python `engine.tasks.powers_bloon.apply_at_spawn` / `engine.status`; C++ `fs_bloons.cpp` carries BloonSpeedBoostEffect (Bloon Boost is native), MOAB-class compound effects run on Python (their powers are not native).

### 9.4 Red Hot Spikes (CONFIRMED unless noted)

**Data:**
- `TrackPower_RedHotSpikes.tower`: FireWeaponAndDestroy, LimitedAmount 3, CanBePlacedOnPath, PlacementRadius 8.
- `.weapon`: a projectile with NumPersists 20, TerminateOnZeroPersists, RemoveOnRoundEnd false, SpreadAngle 180, **CollisionType Continual**, damage 1 Plasma.

**Placement.** `CPowerButton::BeginPlacingPowerTower` @0x1004654ec → `CPowerButton::HandleEvent(CTowerPlacementDone)` @0x1004663b6 → `UsePower` + `FirePowerTasks`. The placement test is the on-path mask rule in `research/maps/placement.md`.
- **CONFIRMED (RE-ECO):** placement goes through `CTowerPlacementScreen` → `tower_placement::can_place` @0x10053bc10 → `CMap::CanPlaceTower` @0x1002273ce. That function does the PlacementRadius 8 HitTest and then `DoesTowerOverlap` @0x10016cfa6 (at 0x10022746a). So the radius applies and **the pile cannot overlap a tower**.
- **No cash cost (CONFIRMED):** `CalculateTowerBaseCost` @0x10053a000 returns PowerEnergyCost (`CGameRules+0x2d0`, 0 here) for types ≥ 1<<37. `buy_tower` @0x10053d749 spends energy, not cash (0x10053d887–0x10053d90d).

**Lifetime.** The data key `RemoveAfterRoundStart` (value 2) does **not exist as a string in the binary**, so it is never read. With `RemoveOnRoundEnd` false, **the spikes persist across rounds until their 20 pierce is used up.**

**Collision.** Continual collision has no hit memory (§5.3). A bloon overlapping the pile is hit again **every tick** and loses 1 pierce each time. A ceramic sitting on the pile for several ticks consumes several pierce.

**Camo (CONFIRMED statically).** The pile hits camo bloons. `CWeapon::Fire` @0x10036db8e gives every root task `CanHitCamo` = the weapon's `CanSelfTargetCamo` if present, else `Mod.CanTargetCamo(tower CanTargetCamo)`, which is true for every track power tower (0x10036dd7a-0x10036de31), Red Hot Spikes included. The sim fires the pile with the full track power context (`powers_track.power_context`: weapon task reference, `can_hit_camo` True), like the bundles; until 2026-10-18 it kept the old WS4 context (no camo) for golden compatibility (audit `docs/review/python_reference_audit_2026-10-18.md` E1). No recorded trace has a camo bloon on a pile yet (recording R1 of the audit).

**Spread.**
- The spread is drawn from the power tower's RNG (§5.2). `CPowerFactory::CreatePowerTowerInstance` @0x10012b470 seeds it from its seed argument, normalised, or, if that is 0, takes one MINSTD step from the constructor default state of 1 (`CBaseTower::CBaseTower` @0x1002b12a3 sets `+0x330 = 1`).
- **Seed (CONFIRMED, RE-ECO): 0.** `CPowerButton::HandleEvent(CTowerPlacementDone)` passes r8 = 0 to `FirePowerTasks` (0x1004664a5); `FirePower` also passes 0 (0x1004658a3). On the tower-factory path (0x10012b77f) a 0 seed takes one MINSTD step from 1, so the state is `48271`. A non-zero seed on that path keeps the constructor state 1; on the `CreatePowerTowerInstance` path it is normalised to `seed mod (2³¹−1)` or 1. The power tower has +0x33c set, so `CTowerManager::Add` @0x10016cafa sends no spawned event and the `clock()` reseed never runs.

**LimitedAmount 3** is parsed (`CTowerFactory::Create` 0x10009b37b, into STowerInfo+0x4c/+0x54) but **never read** (CONFIRMED, RE-ECO): no cap on simultaneous piles (sim: `track_power_limited_amount_cap = None`).

- **Verified (real traces, 2026-10-19, ROADMAP A7):** nine Red Hot Spikes uses diff clean on their mirrors: placement, spread seed 0, pierce, every pile hit and persistence across round starts. Each use is applied by the sim in its own frame, after the tick's phases (a mirror's late Track power).
  - Speed Bananza trace through tick 2972 (`test_battles_tv_speed_bananza_powers_clean_through_2972`): field 0 at 182, 657, 982; field 1 at 346, 627, 935. The pile is a new pierce-20 projectile owned by the transient power tower (an id never listed among the towers). The 182 pile is listed until frame 1459 and the 346 pile until 2105, both across the round starts at 360 and 1363. Every pile is listed until its pierce is spent (`test_red_hot_spikes_piles_persist_across_round_starts_until_used_up`).
  - Mine trace through tick 11560 (`tests/trace_real/test_tower_boost_window_mine.py`): slot 0 at 5433, 8204, 8836. The 5433 pile lives until frame 8830, across round starts 6009, 7184 and 8781.
  - **Camo (R1, session S 2026-10-21):** the pile pops camo bloons. S pile 611 (use 7100, among HUD-spawned camo Reds / Blues) took 39 hits, 12 on camo bloons; S2's pile 19 hits, all camo; both clean in the diff (`tests/trace_real/test_sandbox_audit_session.py::test_r1_red_hot_spikes_hit_camo_bloons`). The 2026-10-18 fix (full `power_context`, `can_hit_camo` True) is confirmed.

---

## 10. Other exactness details

- **Precision (CONFIRMED).**
  - float32: positions (`CVec2`), path distances, speeds, ranges, radii, bloon health, every timer (dt, cooldowns, statuses, waves, the income timer `CPlayerGameController+0x10`, power timers).
  - float64: cash (crypt double, `AddMoney(double, …)`), income (`CalculateIncome`), the match clock `CGameProfile+0x28`, the mirror's income timer.
  - Integer: lives, round, pierce, damage after modifiers.
  - Trigonometry goes through `MATHS::sqrtf/cosf/sinf/atan2` wrappers (double internally, rounded to float).
  - To match tick boundaries the simulator must accumulate in float32 with dt = 0.016666668f. Example: whether a timer reaches 6.0 on tick 360 or 361.
- **Container orders (CONFIRMED).**

  | Container | Order |
  |---|---|
  | bloons | vector, spawn order; children and regrows appended |
  | tasks | vector, insertion order; new ones appended after the pass |
  | towers | vector, placement order |
  | statuses | `std::map`, ascending bit |
  | modifiers | priority level, then insertion id |
  | grid cells | x-major, lists sorted by comparator |
  | AoE sort | not stable |
- **Lives (CONFIRMED).** Integer, owned by the field's owner. A partly damaged leaking bloon still costs its full file RBE.
- **Assault rule keys.** As far as these code paths show, the engine reads nothing Assault-specific beyond the data already documented in `research/economy_and_rules.md`.

---

## Verified against real trace 2026-10-17

The Sandbox trace `game_data/traces/btdb_20261017_001524_p99111_m1.btrace` (snowy_castle; Super Monkey, Boomerang, Buccaneer, Bomb Tower) matches the simulator on all 6907 ticks within 0.01 px (`python -m bloonsim.trace.diff ... --mode Sandbox --ruleset Sandbox --pos-tol 0.01` → NO DIVERGENCE). Fixes confirmed by it:

- **Bloon BaseSpeed × float32 9/14 at load** (70 → 45): `CBloonFactory::Create` @0x100082bb3 (`data.units.BLOON_SPEED_SCALE`).
- **Bloon paths in world coordinates** (node points + side offset): `JSONToNode` @0x100234ce1 / `CSparseGraphHelper::Load` @0x1002349b2.
- **Spatial grid 21 × 24 cells on world coordinates**: `CBloonManager::RebuildGrid` @0x10010c1f0.
- **Child spacing from world-x sprite bounds** (`GetMinX`/`GetMaxX` are world coordinates): `PopBloon` @0x10010b2a5-0x10010b310.
- **Tower launch point = position + rotated sprite FirePosition**: `CBaseTower::GetLaunchPosition` @0x1002b25ac (angle a0 from `CBaseTower::SetSprite` @0x1002b2388).
- **Weapon-sprite fire points**: `CWeapon::SetSprite` @0x10036e2e4, `CWeapon::GetLaunchPosition` @0x10036da86, used by `CWeapon::Fire` 0x10036df1d-0x10036df89; sprite angle from `CWeapon::Draw` @0x10036d4ae.
- **TargetsIndependently search origin** = tower + 0.1 × (weapon launch − tower), never turns the tower: `CBaseTower::ProcessWeapon` 0x1002b2f48-0x1002b2f84, `CWeapon::RotateToFaceTarget` 0x10036cf24.
- **Float32 fire directions**: weapon vector target − launch point (`CWeapon::Fire` 0x10036e019-0x10036e024; ForwardFiring 0x10036de58), MultiFire angle chain (`FireShots` @0x100417dc4), Forward normalisation (`CForwardMovement::OnWeaponFired` @0x1003f4e76, `GetVector2FromAngle` @0x1008d715a).
- **CleanTargets clears popped and path-end targets**: `CBloonManager::NullifyTargetIfInvalid` @0x10010cb50.
- **MultiLayerDamage expired on survive**: `CMultiLayerDamageEffect::Apply` @0x1001e92aa; **AddStatusEffect one effect per type**: `CBloon::AddStatusEffect` @0x100172b26.
- **MaxShots enforced in Fire** (the weapon keeps cycling wind-up/cooldown; farms too): `CWeapon::Fire` 0x10036dbbc-0x10036dbe1 (no test in `BeginFiring` @0x10036d284).
- **FirePlacementSequence clears the target** (and skips DisabledOnTargetModes): `CBaseTower::FirePlacementSequence` @0x1002b1cfc.
- **TimerFire counts down** (fires 1 + NumLoops times; a 0.1 s timer fires on its 7th tick): `CTimerFireTask::Process` @0x100497b48.
- **Aircraft LOGICAL_ORIGIN (16,0) / (256,0) and world-coordinate carrier curves**: `CCubicBezier::UpdateCache` @0x100705fae, `CAircraft::GenerateCurveToTarget` @0x10029df00.
- **Sandbox weapons always "round in progress"**: `CWeapon::Process` 0x10036cff7-0x10036d02f, `CWeapon::BeginFiring` @0x10036d2ca.
- **UseAbility** (verify2, replaces verify1's LATE_ACTIONS phase): applied at APPLY_ACTIONS as the ability button's `CWeapon::BeginFiring` (@0x10036d284 via `CAbilityButton::FireNextWeapon` @0x10033c19f: WINDUP, timer 0); the TOWERS phase fires it (trace 1 frame 4545 MOAB Assassin, trace 2 frame 18239 first Summon Phoenix flame).
- **SellTower** (verify2): the sell button only sets the tower's remove flag (+0x184, `CTowerUpgradeScreen_*::ButtonPressed` 0x1006cb064); `CTowerManager::Process` removes it after the tower's Process that tick (0x10016dede) and then sends `CTowerRemovedEvent`.
- **Sandbox start-round button** (verify2): `CRoundManager::StartRound(n)` @0x100157070 on the own field only (no fail-safe timer, no reseed); a Sandbox round end schedules nothing.
- **Sandbox `MatchConfig.sandbox` flag**: no StartGame (`CGameScreen::Process` 0x1004ce9b5-0x1004ce9c9), no loss (0x100216fe5-0x100216ff9), free sends (`CSandboxHud::SendBloons` @0x10035a4fa).
- **Tower vector draw-sorted after each placement**: `CTowerManager::DrawSortTowers` @0x10016e14e (from `tower_placement::complete_placement` 0x10053db6d).
- **Dead projectiles are listed one more frame** with dead = 1 (and px = x after a collision death; trace tick 1726): the trace export/diff reproduce it (`trace.sim_export.DeadTaskRecorder`); the sim still drops them in CLEAN_TARGETS.

### Battles TV trace, Speed Bananza (2026-10-17)

`game_data/traces/battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace` (swamp, Arena, ruleset Speed_Bananza = Default + Medium + Arena + FreePowerups + Speed + Bananza; MonkeyAce/BananaFarm/HeliPilot vs NinjaMonkey/BananaFarm/SuperMonkey, the three Boosts Only powers). Spectating, so `player.cash` and `player.income` are lagging network copies and are not compared (`--ignore player.cash --ignore player.income`). Confirmed:

- **Bananza income representation** (§2.3): frame 1 shows cash 1300, income 500, income_mult 1.0 on both fields. `GiveCashAmountModifier` scales the starting income (CGameRules ctor 0x10029cae4), `MoneyModifier` the starting cash (`CGameProfile::StartGame` 0x10024e177); the payout multiplier profile+0x138 stays 1.0. Five RedGroup1 sends move the (lagging) income 500 → 510, i.e. +2 each = IncomeChange 1 × BloonSpawnIncomeMul 2 added to the unscaled 500.
- **Speed.mode has no sent-wave multiplier** (§8.1): BloonSpawnTimeMul 0.4666662 / BloonSpawnGapMul 0.7 leave a sent RedGroup1 at interval 0.1, duration 0.8. The apparent 5/6 ratio in the first diff (real −0.0833 vs sim −0.1) is one tick of dt, not a multiplier: the G4 queue-head timing (§8.3).
- Matched (committed sim, before A4): ticks 1-37 on both fields (76 frames compared); first divergence trace tick 38, slot 1, `sent_queue[0].timer` (G4).
- **G4 closed (§8.3, ROADMAP A4):** a send arriving in an empty queue ticks in its arrival tick (first seen at −Interval + dt); waves behind a head are first seen at −Interval. After the change ticks 1-181 match.
- **Red Hot Spikes placement** (§9.4): the power tower is never listed (FireWeaponAndDestroy in its placement tick); the use shows as a tracker `uses` increment plus a new owner-less projectile with pierce 20 at the placement point (tick 182, field 0: (58, 90), stationary). `trace/inputs.py` derives `ActivatePower(power, x, y)` from it.
- **A mirror never sets the global power lock:** `player.global_cd` stays 0.0 through every power use on both (mirror) fields, while Speed_Bananza's PowerGlobalCooldown makes the sim's lock 3.98 s after the tick-182 use. `trace.diff` skips `player.global_cd` in spectating traces by default (`SPECTATOR_IGNORE`).
- **Monkey Farmer** (§6.4b): placed outside the loadout (field 1 tick 250; field 0 ticks 393, 499, 604: no count limit), free; fires every 2 ticks from the tick after placement; claims and collections match tick for tick.
- **Farm upgrade during a round** (§6.4, fix-farm): compared with `--ignore "towers.*.rng"` (plus cash and income), the sim matched through tick 793; the first divergence was tick 794, slot 0, farm 811's weapon (real WINDUP timer 0, sim still in cooldown with timer 0.8333): its 1/0 and 2/0 upgrades re-spread the cooldown to 5.7207/7 (`CWeapon::HandleEvent(CTowerUpgradedEvent)` @0x10036ccb4). After the fix ticks 1-1362 match (2725 frames) without spectator mode; with spectator mode (below, `--ignore player.cash --ignore player.income` only) ticks 1-1415 match (2831 frames) and the next divergence is trace tick 1416, slot 0, a Blue's statuses (real `BloonSpeedBoost`, `BloonSpeedBoostEffect`, sim `BloonSpeedBoost` only).
- **`round.active` stays 1 between rounds** (§2.4, fix-farm): the mine trace (`btdb_20261017_163720_mine_Arena_m1`, spectator mode) diverged at tick 1273 where the sim cleared it at its round end; with the flag kept, ticks 1-3020 match (6041 frames) and the next divergence is tick 3021, slot 0, `sent_queue.length` real 5 sim 4.
- **[spectator] Modelled since (`MatchConfig.spectator`, RUNBOOK §4):** a spectator (`CGameScreen+0x1070 == -1`) reseeds on every `SHostStartingARound` arrival (`HandleHostStartingARound` 0x1004dbe03-0x1004dbe0f), and its `StartRound` skips the fail-safe timer, round seed and ReSeedTowers (0x1004d2ca1-0x1004d2cb4 -> 0x1004d2e26); its `HandleEvent(CRoundEndedEvent)` schedules nothing (0x1004d79a3). `AddTimer` @0x1004d2ade drops a timer that would fire later than an existing timer for the same round, so some arrivals show only as a reseed (park trace t2777). A mirror's tower RNG on an upgrade is the owner's value carried by network event 17 (+0x14, written at 0x10021ce92 to the tower and its +0x128 list); the type-0 step in `HandleEvent(CTowerUpgradedEvent)` is skipped (0x100218911). In the park / swamp traces every upgrade shows exactly one MINSTD step (the two copies agree), but they need not: in the mine trace the Apprentice's 2/0 -> 2/1 jumps 25 steps (see "Battles TV trace, mine"). Modelled since fix-apprng: `UpgradeTower.rng_state` (spectator only), derived from the frame's RNG. Modelled since (fix-farm, §2.4), not spectator-specific: `CRoundManager+0x40` (`round.active`, also the weapons' round-in-progress gate, `CWeapon::Process` @0x10036cff3 / `BeginFiring` @0x10036d2c4) is cleared at a round end only when SandboxGame == 1 (`CGame::HandleEvent(CRoundEndedEvent)` 0x100217994-0x1002179a0; `CRoundManager::EndRound` is called only by `CSandboxHud::ClearBloons`), so outside Sandbox it stays 1 from round 1 on; the sim clears it at completion (mine trace, first divergence tick 1273).
- **A speed-0 MoveToPath holds the bloon on its first Process** (§5.9): ticks 10102 and 11097, slot 1, the child of a distracted bloon appears at the parent's distraction point and stays there one tick; the sim had moved the parent first.
- **A mirror's Temple victim leaves on the owner's sold event** (§6.1e): tick 12249 slot 1, the sim removed 926 with the Temple upgrade; the spectator keeps it one more tick (FireAt flags it only on the local player's field) and drops it on SOpponentSoldATower, which the deriver's `SellTower` reproduces.
- **Placement overlap is not the nearest-point test** (§6.2b): four placements (ticks 1892, 2826, 4171, 27423) the sim rejected as `overlap` are in the trace; `Collide(AABoundingBox2D, BoundingCircle2D)` @0x100852933 allows them (centre distance > max(W, H)/2 + r).
- **Tower reseed on a spectator is 7 ticks after the round start (now modelled, see above):** round 1 starts at tick 360 on both mirrors, but the towers keep their clock-seeded states until tick 367, where 743 = 282475249 (ReSeedTowers value #2), 744 = 1622650073 (#3) and 799 = #1 (16807) + 2 MINSTD draws (a pending banana's FireAt in the same tick). The order (field 0's towers first, then field 1's) confirms §7.2; the delay fits `HandleHostStartingARound` arriving one latency after the round start. The sim reseeds at its round start (tick 360), which is now the first divergence (tick 360, slot 0, `towers[0].rng` real 821756967 sim 16807). Ticks 1-359 match (719 frames).

### Battles TV trace, mine (2026-10-17)

`game_data/traces/battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace` (mine, Arena, Default; underground links; two natural routes of different length: route 0 1581 px, route 1 1497 px). Confirmed:

- **ChainTasks Attack skips underground bloons** (§5.6c, `Attack` @0x1003a0dcc copies the CWeapon filter with term 0x40 IsUnderground): tick 3385 slot 0, the Apprentice 2/0 Lightning Bolt chain hops only between bloons above ground; the sim's chain (candidates searched with underground bloons eligible) struck bloons in the tunnel at x 195, y 97-117 (inside route 0's underground span [359, 457] / route 1's [276, 374]). `engine.tasks.core._chain_attack` now uses the firing weapon's underground rule and TargetingFilter.
- **Homing First = max distance travelled** (§5.6f, `CTargetMovement::FindTarget` @0x100411d0c): at tick 3838 (field 1) Ninja 632's two Seeking Shurikens (3/1) turn +15° (the full TurnSpeed step) towards bloon 595 on route 0 (travelled 164.2, 1417 px to go). They turn away from the Reds on route 1 right in front of them (582: travelled 129.9, 1367 px to go). The sim used the tower rule (least distance to the end) and turned −6°. Run with spectator mode, `--ignore player.cash --ignore player.income --ignore round.active` and three scratch-driver options that are not in `trace.diff` yet: sent waves keyed by wave id rather than heap pointer, no cash gate on mirror actions, and ChainTasks Attack without underground bloons. Before the fix the first divergence was tick 3838, slot 1, `projectiles[0].x` (real 441.952, sim 442.680). After the fix tick 3838 matches and the next divergence is tick 4288, slot 0, `towers[0].rng` (Monkey Apprentice, unrelated). Pinned by `tests/verify/test_ninja_seek_mine.py` and `tests/ws9/test_ws9_homing.py`.
- **A mirror's upgrade takes the owner's RNG** (§7.2): tick 4288 slot 0, Apprentice 933 goes 2/0 -> 2/1 (Fireball) and its RNG jumps 1028631150 -> 1422677447, 25 MINSTD steps, in a frame where no weapon fires; the sim stepped once (real 1422677447, sim 1084839363). Not a missed draw: the owner's `CGame::HandleEvent(CTowerUpgradedEvent)` @0x100218904 steps the RNG on its authoritative game only (`cmpl $0, 0xe10(%rdi)` @0x100218911) and sends `SOpponentUpgradedATower` (event 17) with the new state at +0x14 (@0x1002189d4). The mirror's `CNetworkGameController::HandleEvent<17>` @0x10021c83c calls `CTowerManager::UpgradeTower` (@0x10021c9fb, while the tier is below the message's, path 0 then path 1), whose CTowerUpgradedEvent handler returns at once on the mirror, then writes `msg+0x14` mod 2³¹−1 (0 -> 1) to `tower+0x330` and every +0x128 sub-object (0x10021ce6c-0x10021ced9). The owner's and the mirror's copies drift apart (in this trace the other upgrades of the Apprentice and the farm jump 17, 0, 5 and 10 steps; the Ninja / Glue / Tack / Mortar / Heli ones 1), so the value is an input: `UpgradeTower.rng_state` (`MatchConfig.spectator` only; rejected UNSUPPORTED otherwise), which `trace.inputs.derive_actions(spectator=True)` takes from the upgrade frame's tower RNG (off by the draws when the tower also draws later in that tick). Without a value a mirror upgrade keeps the RNG. With the same scratch driver (wave id keys, cash top-up, no sender queue check, farm `state`/`timer`/`shots` ignored) tick 4288 matches and the next divergence is tick 6984, slot 0, `towers[1].rng` (BananaFarm 935: real 1890499911, sim 1151108263; the sim's farm fires and seeds its RandomFire from the RNG at 6984, while the real farm's RNG stays at its upgrade value from 6934 through 6986; the farm weapon's timing is the known farm issue whose `state`/`timer`/`shots` are ignored here). Pinned by `tests/verify/test_spectator_upgrade_rng.py`.

### Battles TV trace, park: manual towers and power targets ([fix-manual], 2026-10-17)

`game_data/traces/battles_tv/btdb_20261017_170603_park_Arena_m1.btrace`.

- **Manual-mode weapons on an empty field** (§6.1): slot 1, Dartling Gun 717 (0/1, ManualPassive). Ticks 5296-5548 (between rounds 4 and 5, no bloon from 5298): the game's weapon keeps cycling (cooldown 12 ticks, wind-up 1 tick, shots 204 → 222, a spread draw of the tower RNG per dart) with `round.active` = 1. The survey's `towers[*].weapons[0].state real 0 / sim 2` at 5308 is the sim's cleared `round.active` (the round-flag divergence above), not a manual-mode rule. A forced-bloon replay with the flag held at 1 matches state / timer / shots, the RNG and every dart path on 5296-5340 (`tests/verify/test_dartling_park_empty_field.py`, with the flag-clear control). The other `real 0 / sim 2` points of the survey (slot 0, Ninja 1081 at 7813, Boomerang 1095 at 10354, mode First, bloons on the field) match tick for tick under a forced-bloon replay: they are bloon-position cascades, no weapon rule.
- **Track power root projectiles have no target** (`docs/simulator/powers/track.md` §1): the three Monkey Acid blobs (slot 0, ticks 1965 / 4423 / 16968) are recorded with `CProjectile+0x2e8` = 0 at creation, although bloons sit 2.0 / 3.9 / 10.2 px from the drop point, inside the weapon's `Mod.TargetRange` 12.5. `CWeapon::Fire` hands its +0xc8 to every root task (0x10036df97) and `CProjectile::FireAt` @0x10041a02e stores it unconditionally (0x10041a051; tower darts keep theirs in the same trace), so FirePowerTasks' `GetFirstBloon(pos, r)` (0x10012b860-0x10012b9de) returned null there, for a reason the static code does not show. The sim fires a track power's root Projectile / RBEProjectile / Harpoon tasks with no bloon (`powers_track.root_task_context`; no behavioural effect: these piles have Continual collision and no terminate tasks). **Lightning Bolts' first bolt gets no bloon either ([s-bolt], session S 2026-10-21, see below).**

### Sandbox session S, park: powers, farm and bank money, sentries, tower order (2026-10-21)

`game_data/traces/validation/btdb_20261021_120854_park_Sandbox_m1.btrace` (S, recorder v5, local slot 1, 16 381 ticks) and `validation/btdb_20261021_135056_park_Sandbox_m1.btrace` (S2, the top-up, 11 969 ticks). Registry keys `sandbox_park_S` / `sandbox_park_S2`; `tests/trace_real/test_sandbox_session_s_diff.py`, `test_sandbox_audit_session.py`, `test_sandbox_farm_table.py`.

- **S diffs clean on every compared field through tick 16351** (Sandbox: cash, income and trackers ignored; the bank balance, every tower, weapon, task, bloon and aircraft compared). From 16352 to the end (30 frames) only the local `player.income_timer` differs, by exactly one dt (2.5177 vs 2.5344): the player's controller skipped one FixedProcess 29 frames before the recording ends (the leave-match transition); `--scan` lists that one path and nothing else. **S2: NO DIVERGENCE over all 11 969 ticks.**
- **Powers (local field):** two Red Hot Spikes piles (4869; 7100 among camo bloons, §9.4), Lightning Bolts twice (8690 on an empty field; 9321 with 13 camo Reds 20-80 px from the drop point: 15 bolts each, the **first bolt with no bloon** [s-bolt], the later ones on `GetClosestBloon`), Glue Storm (9676), Juggerlanche twice (9838, 10324: 15 juggernauts each in the sim's shuffled order and speeds; the out-of-range shuffle slot is **start + 0.0**, knob `screen_wipe_oob_slot_value` default right: x 286 replaced by x 256 in both uses), Exploding Mega Pineapples (10552, the AoE at 10613), Lots of Glue (10754, pierce 80). The Sandbox trackers never count `uses` and start at `MaxCooldown` (§9.1); `trace.inputs` derives the nine uses from the power towers' tasks ([s-powers]) and applies a local Track power after the tick's phases ([s-late], §9.1).
- **Farm and bank money (A10 Sandbox half, A12 farm half):** §6.4, the A12 table and `test_sandbox_farm_table.py`: 2/0 farm 7 bananas × 60 per round, the user's hover collections, the 0/3 bank's deposits + truncated 10 % interest per round start (balance compared every tick from the v5 record), the click (2162 at frame 6328, derived [s-bank]) and both sales, clean to tick 7000.
- **Sentries ([s-sentry], §6.3):** S Engineer 628 sold at 12486 with sentry 10630 flagged there and gone at 12487; S2 Engineer 1/0 with five sentries, two expiring naturally (3076, 3677; the expiry tick matches, no target at the expiry so R2 stays open) and three flagged at the sale 4176, gone 4177.
- **Tower order (T8):** S2's 32 Dart Monkeys: after each of the 9 placements made at 24-32 towers the recorded vector equals the stable `draw_sort_towers`; no exact-y tie occurred (grid y differ by 0.02-0.6 px), so N3's unstable-partition case is still unobserved.
- **Heli in Pursuit over regrow bloons (R8):** clean on all 70 pursuit changes (every one a step-0 re-pick after a pop); no pursued bloon regrew, the regrow redirect stays unobserved.
- **Not obtained (top-up needed):** R2 (an expiring sentry with a target), R7 (a Dart accepted on a park PATH pixel), R8 (a pursued bloon that regrows; **closed by session P below**), T8's tie (two towers at the identical float32 y).

### Private match session P, wattle_resorts: an authoritative online client (2026-10-21)

`game_data/traces/validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace` (recorder v5, a live online private match vs the user's second account, 18 168 frames; the recording client is the **guest**: `match.local_slot` 1 = `eSimulationType` 0, slot 0 the mirror, host slot 0). Lobby: Assault + **ClassicRules** + Private (no Boosts Only offered: each loadout keeps its own three powers, a lottery tower is rolled, the global power cooldown is 4.0). Both slots to round 17; the local lives reach 0 at frame 17973. Registry key `private_wattle_P1` (`private_park_P1` names the same file); `tests/trace_real/test_private_wattle_session_p.py`, `test_private_park_economy.py`, `test_private_park_powers.py`; unit side `tests/trace/test_client_mode.py`, `tests/verify/test_heli_pursuit_regrow.py`.

- **NO DIVERGENCE on either slot through frame 17972** with the local economy, lives, timers, trackers, sent queues, the bank balance and every tower / weapon / task / bloon / aircraft compared (`bloonsim.trace.diff` client mode, `MatchConfig.local_slot`; the mirror's cash / income / global lock are the owner's copies and are not compared). The only difference is the game-over frame 17973: the game clears `round.active` and skips the rest of that tick once the local lives hit 0 in its bloon phase (the farm's and the Heli's weapon timers frozen, the Heli's weapon targets cleared), while the sim runs the tick out and ends the match there (`MatchResult(winner=0, reason="lives")`). Nothing moves in the game from 17973 to 18168 (the frozen end screen).
- **Client roles (§1.3) on the sim side ([client]):** the local field is authoritative (cash-gated purchases, leaks cost lives, sends and powers computed); the other field is a mirror driven by the trace (SetCash / SetLives / RemoveBloon / mirror upgrade RNGs, purchases never cash-gated, leaks cost nothing). The local player's send enters the opponent mirror's queue **in the purchase tick** (`SendBloonWave` with sendNet on the local CGame of the opponent; P 1551: the Red is in slot 0's queue in the purchase frame, the cash drops in the same frame) and the queue-full check reads that mirror queue; the opponent's sends arrive after the network latency (1-15 frames on the same Mac). `match/client.py`, `trace.diff.client_local_slot`.
- **Guest round flow (§2.4, A5 guest half):** the guest adds its own StartGame timer `(1, 6.0)` (frame 1) and starts round 1 at 360 with no fail-safe and no scheduling of its own; every later timer is the host's `SHostStartingARound` converted with `max(0.0001, hostTime − myGameTime)` and added through `AddTimer`: the fail-safe copy 1-15 frames after each round start with its threshold reduced by that many dt (361: `(2, 22.658)` = window + 10 + 1 − dt), the 4.0 s timer of the guest's own completion (1258: `3.9667` = 4.0 − 2 dt), the 4.5 s host-completion timer and the +2.0 both-complete branch (14217: `1.8667` = 2.0 − 8 dt); 43 arrivals, 8 of them dropped by `AddTimer` and visible only as the tower reseed. All 17 round starts are tick-exact on both slots. Sim: `HostRoundScheduled(round, threshold)` → `rounds.message_timer`; `trace.inputs` reads the thresholds from the timer records ([client]). The host half (local slot = host) is unrecorded (P2 not played).
- **Income (§2.3, A2):** the authoritative income timer wraps every 360 frames from 360 to 17640 (49 payouts over 17 rounds), the carried float32 remainder growing from 2.3e−5 to 1.2e−3, cash + income at every wrap; exact on every frame.
- **Send cost (§8.1, A3):** 27 local sends (Reds, Blues, Green, Yellow, spaced Blue, Pink, Black, White, Rainbows: 9 distinct sets) each lower the cash by `quote().cost` in the purchase frame, and the eco by `IncomeChange` (251 → 520.1 over the match). No camo / regrow send by the local player.
- **Queue head (§8.3, A4) on an authoritative receiver:** the opponent's waves entering the local field's empty queue (1869, 6387, 13079, 13195) are first seen at `−Interval + dt`, the ones behind a head at `−Interval`.
- **Camo / regrow unlock (§8.1, A8):** the opponent's camo regrow Red (13079) and Blue (13195) arrive in round 12 = the sim's camo unlock round (offset 2 not applied to the toggles); round 11 is unobserved and the local player never toggled, so the exact lower bound still needs a local camo send in the first lit round.
- **Bank money (§6.4, A10) on an authoritative client:** the 1/3 bank (tower 607, bank from 11924) records its balance every frame: +15 per banana, the truncated 10 % interest at every round start (75 → 82 at 11983, 817 → 898 at 12779), the **MaxMoney cap 5000** reached by the round-16 interest (16995: 4605 → 5000) and held to the end with deposits refused; the sim matches every frame. The bank was never clicked: the withdrawal outside Sandbox stays unobserved (Sandbox: session S).
- **Powers (§9.1, A7 under ClassicRules):** the local Monkey Glue press at 9298 shows the tracker used (`uses` 1, `elapsed` 0) and `global_cd` = 4.0 − dt in the use frame (the press and the global lock before the tick's decrement), its tasks after the tick's phases ([s-late] holds on a live online client); Improved Bloon Boost at 17461. The opponent used no power. Tower Boost / Bloon Boost / Red Hot Spikes twice each (the plan's A7 letter) need a Boosts Only lobby or a player who presses them.
- **Heli (§6.3a, A11):** FollowPlayer 10049-13860 on the recorded v4 movement target (the owner's cursor; `player.cursor_x/y` holds the cursor only while the mouse button is down), LockInPlace 13861-13888, Pursuit from 13889: 239 target changes, 237 step-0 re-picks after a pop and the two regrow redirects (R8 above). Exact on every frame.
- **Hover collection ([p-hover], §6.4a):** the cursor pull's Process reads the cursor of its own frame, which is not the HUD sample that made the task (9355: sample (428.95, 35.73), the pickup's step toward (0.994, −0.109); 9356: (0.119, −0.993); collected at 9357). `trace.inputs` adds a cursor sample on the step's ray for every full 10 px step of a pulled pickup; the collections then match to the frame.
- **Sent-wave start timer ([p-wave], §8.3):** the exact-compare replay (`tol` 1e-12, positions with the `POS_ABS_TOL` floor) first diverged at 14507 on the YellowGroup1 timer (one ulp: the game starts at the raw −Interval); fixed, it is clean through the end of round 15 (`test_private_park_economy.py::test_local_economy_diffs_clean_through_round_15`) and the whole trace to 17376. The first excess after that is a mirror Super Monkey projectile's x at 17377, 2.6e-4 off (the [verify1] side-local vs screen-coordinate projectile integration, `trace.view.POS_ABS_TOL`; inside the diff's standard 1e-5 tolerance), so the whole-trace test keeps the standard tolerance.
- **Engine changes with unchanged goldens:** [p-pursuit] (no golden match has a pursued bloon regrow) and [p-wave] (no spawn tick moves). `semantics-v1` must move for them (not moved on the branch). Not an engine change: client mode, the guest timers and the hover derivation are match-layer / trace-tooling.

C++ status: `bloonsim/cpp/ccore.cpp` (movement, grid, targeting scan, collision prefilter) has the speed, world-path and world-grid changes and matches Python bit for bit; the full-tick engine (`bloonsim/cpp/full`) runs bloons / spawning / rounds / sends natively but routes every state with a tower or live task, and Sandbox matches, to Python (`bloonsim.fast.bridge.NATIVE_TOWERS = False`) until `fs_towers.cpp` is re-synced with the tower fixes above.

## Corrections to earlier research

| Earlier claim | Engine reality | Where |
|---|---|---|
| "Next round starts 4.5 s after spawning finishes, regardless of whether bloons are cleared" (`economy_and_rules.md` §6, README) | With `PauseBetweenRounds` (true in Default.mode) a player's round completes only once all its top-level natural bloons are gone; next start = min(host + 4.5, guest + 4.0, both + 2.0, fail-safe) | §2.4 |
| "Condition for the 2.0 s delay unknown" | Host finishes after the guest already finished | §2.4 |
| `FiresWeaponsInSequence`: "slots not listed fire independently" (`_schema_group_a.md`) | They never fire, unless ManuallyFired | §6.1 |
| Upgrade "rebuild model" | Upgrades are applied incrementally at purchase; the rebuild model is an approximation | §6.1 |
| Sent-MOAB children half health? (`bloons.md` Q4) | Children never get the ×0.5 or any spawn modifier | §3.3 |
| `info+0x40/+0x44` inferred to be BaseSpeed/SpeedMultiplier | CONFIRMED from the parser | §0 |
| "Game tick rate unknown; cooldowns ≤ one tick" | dt = 1/60; minimum 2 ticks per shot (1 wind-up + 1 cooldown) | §1.1, §6.1 |
| "Is `PowerCooldownMultiplier` 0.5556 applied?" | Never read; the cooldown is the raw 30 s | §9.1 |
| "Powers start the match about half-charged (inferred)" | CONFIRMED: elapsed = MaxCooldown × 0.5 | §9.1 |
| "Do Red Hot Spikes expire (`RemoveAfterRoundStart: 2`)?" | The key is never parsed; the spikes persist until their pierce is used | §9.4 |
| "Sent-MOAB half health while round < 30" | CONFIRMED in `Add` (`CGameRules+0x3c`), sent top layer only | §8.3 |
| BloonSpawnTimeMul applies to sends? | No, only to natural rounds | §8.1 |
| Bank interest and bank IncomeChange at round end (earlier ES / sim) | Both run at the **next round start** (`CRoundStartedEvent` handler); the round-end handler is empty; interest is truncated to an integer | §6.4 |
| First boost ready on tick 900 | 901 float32 updates (15 + 900·dt = 29.99977 < 30) | §9.1 |

## UNKNOWN list

1. ~~Child spacing per bloon type~~ [RE-BLOONS] CONFIRMED statically (§3.3).
2. ~~Whether `.path` segment lengths are pure Euclidean~~ [RE-BLOONS] CONFIRMED float32 Euclidean, per-node cumulative + R (§3.2). The side offset of the node points is still a run-time value (ulp-level effect on lengths); [merge] the scale `CGlobalVariables+0x2c` is CONFIRMED 1.0 (§1.5).
3. ~~How `CanTargetUnderground` interacts with `+0x2f8/+0x2f9`~~ [RE-BLOONS] CONFIRMED (§3.2, §4.3).
4. `PercentageChance` for statuses other than MoveToPath and Tornado.
5. RESOLVED [RE-AIR]: ReturnToSender is in §5.8, MoveToTouch in §5.2, aircraft flight in §6.3a. Still open: a launched plane's position before its first motion update, and the logical side origin (`aircraft_launch_position`).
6. RESOLVED [RE-AIR]: aircraft are boosted (§9.2).
7. ~~A Banana Farm placed between rounds (INFERRED: fires immediately).~~ RESOLVED (RE-ECO, §6.4): it fires immediately, 1 s apart, up to MaxShots. Seen in the Battles TV swamp trace (farm 799, §6.4); a farm upgraded *during* a round re-spreads its cooldown and rescales its shot count (`CTowerUpgradedEvent`, §6.4). [fix-farm] Outside Sandbox "between rounds" in this sense is only the pre-game: `CRoundManager+0x40` is never cleared at a round end (§2.4), so a farm placed between later rounds takes the mid-round reset.
8. Grid cell size (INFERRED 20×20). [RE-BLOONS] formula CONFIRMED (§5.3); the screen size `CGlobalVariables+0/+4` needs a run-time read (check #25).
9. ~~The fail-safe round timer~~ [RE-BLOONS] CONFIRMED: `CRoundManager::StartRound` @0x100157179–0x100157182 stores `CRound::GetDuration()` in `+0x3c`.
10. The meaning of the `CGameProfile+0x240` timer.
11. ~~Red Hot Spikes: what LimitedAmount 3 does, whether the PlacementRadius check applies, and the seed passed for its spread RNG.~~ RESOLVED (RE-ECO, §9.4): LimitedAmount is never read, the radius and overlap checks apply, and the seed is 0.
12. ~~The exact tick of the first boost availability.~~ RESOLVED (RE-ECO arithmetic + real trace 2026-10-19, §9.1): 901 tracker updates. The first update is in frame 1, so the tracker is ready in frame 901 and the earliest use is in the next tick (CONFORMANCE G2).
13. Which player slot the bot occupies (host = slot 0, INFERRED). This decides tower-reseed order and who schedules rounds. [RE-BLOONS] the host branch of `StartRound` runs for local slot `+0x1070 == 0` (or `+0x1074` set); which lobby player gets slot 0 is decided outside the game simulation (dynamic only). The map side of each slot and the order of same-tick actions from the two players are likewise run-time/network properties.
14. ~~The child-inheritance path of the Bloon Boost status (`GetCopy`, INFERRED).~~ RESOLVED (RE-ECO, §9.3): `PopBloon` → `GetCopy` resets to the full duration.

## Dynamic confirmation plan

Do **not** run this without the user's approval. These checks need a live game (Sandbox or a private match; for the network checks, a match against a second account).

**Setup:**
- `lldb -p $(pgrep BTDB-Steam)`.
- Every address below is an unslid file VA. Get the slide with `image list -o -f BTDB-Steam` and set breakpoints with `breakpoint set -s BTDB-Steam -a <addr>`, which applies the slide. You can also add the slide by hand.
- Use `breakpoint command add` with `p …` / `continue` to log without stopping. `$rdi` is `this` at function entry. `SGameTime const&` is in `$rsi`, and dt = `*(float*)$rsi`.

| # | Confirms | Breakpoint (file VA) | Read / expected |
|---|---|---|---|
| 1 | dt and tick rate (§1.1) | `CGame::Process` 0x100213f60 | `p *(float*)$rsi` → 0.0166667 every hit; ~120 hits/s (2 games × 60) |
| 2 | step and multipliers (§1.1, §1.4) | `CGameScreen::Process` 0x1004ce6fe | `p *(float*)($rdi+0x1120)` = 0.0166667, `+0x1128` = 1, `+0x112c` (≤ 1; < 1 while ahead) |
| 3 | simulation types (§1.3) | `CGame::ApplyPlayerDamage` 0x100216e76 | `p *(int*)($rdi+0xe10)`: 0 for own leaks; the mirror returns early |
| 4 | income cadence and float accumulation (§2.3) | 0x100223355 (payout branch in `CPlayerGameController::FixedProcess`) | `p *(float*)($r14+0x10)` before the subtract; log the tick index |
| 5 | round-1 delay (§2.4) | `CGameScreen::StartGame` 0x1004cbede (AddTimer call) | `p *(float*)$rdx` = 6.0 |
| 6 | round-end condition (§2.4) | 0x100214881 (CRoundEndedEvent fire) | at the hit, count bloons on track (`CBloonManager` vector size `(*(long*)(bm+0x10)-*(long*)(bm+8))/8`) vs the natural list head `bm+0x30a8`; children may remain |
| 7 | which round timer wins (§2.4) | 0x1004d79b2, 0x1004d7adb, 0x1004dbed3, 0x1004dc012, 0x1004d2d3d | `p $xmm0` (4.5/2.0/4.0/1.0/fail-safe), `p *(char*)($rbx+0x1163)`, `+0x1164`; then bp `CGameScreen::StartRound` 0x1004d2c58 to time the actual start |
| 8 | tower reseed (§7.2) | `CGameScreen::ReSeedTowers` 0x1004d2998, `finish` | dump `*(int*)(tower+0x330)` for each tower in `*(long*)(*(long*)($rdi+0x1050)+0xf0)` vector: expect 16807, 282475249, … in order |
| 9 | new-tower seed from clock() (§7.2) | 0x1002184e6 | `p $esi` (seed written to the tower) |
| 10 | weapon state machine and overshoot (§6.1) | `CWeapon::Process` 0x10036cfd8 and the fire branch 0x10036d113 | `*(int*)($rdi+0x60)`, `*(float*)($rdi+0x68)`, `*(float*)($rdi+0x190)`, `*(float*)($rdi+0x194)`; shot spacing = ⌈CD'/dt⌉ + ⌈FD'/dt⌉ ticks |
| 11 | Tower Boost modifier (§9.2) | `CModifierStack::CalculateCooldown` 0x1002b726c, `finish` | in `*(float*)$rsi`, out `$xmm0` (×0.55556 during the boost; check a cooldown already running shortens at once) |
| 12 | Tower Boost scope and duration (§9.2) | 0x10039a1f7 (GetTowersInRange result in FireAt), 0x10039a3fa (expiry) | vector in `$rax`; `*(float*)($rdi+0x22c)` reaches 12.0 |
| 13 | power trackers, initial charge (§9.1) | 0x10024e556 (tracker construction), `PowerUseTracker::IsReady` 0x100246a9e | `$xmm0/$xmm1/$xmm2` (CDMin, CDMax, initial elapsed = 15.0), `$r8d` (Count 3); log the tick when IsReady first returns true (expect 900 ticks after StartGame) |
| 14 | `PowerCooldownMultiplier` unused (§9.1) | watchpoint `watchpoint set expression -w read -- (rules+0x2e0)` | never triggers |
| 15 | Bloon Boost at spawn (§9.3) | 0x10010980d / 0x100109812 (CModifySpeedStatusEffect ctor in `Add`) | `$xmm0` = 1.2, `$xmm1` = window time left, `$edx` = layers (−1 expected) |
| 16 | Bloon Boost on children (§9.3) | `CModifySpeedStatusEffect::GetCopy` 0x1001e1c90 | `*(float*)($rdi+0x14)`, `+0x18`, `*(char*)($rdi+0x84)` |
| 17 | send queue and spawn timing (§8) | `CRoundManager::SendBloonWave` 0x1001567ae, `CBloonWave::SpawnBloon` 0x10034ac64, `IsBloonSendQueueFull` 0x100157302 | wave `+0x24` (interval), `+0x28` (timer) at each spawn, with the tick index: first spawn at 2·Interval; the queue refuses the 6th |
| 18 | send arrival latency (§8.2) | `CGameScreen::HandleSentBloonWave` 0x1004dcf4e on the receiver | compare with the sender's purchase time (`CGameProfile+0x28` on both machines) |
| 19 | bloon movement and dt (§3.1) | `CBloon::UpdateMotion` 0x1001731f0 | `$xmm0` (dt), `$xmm1` (speed), `*(float*)($rdi+0x340)` before and after |
| 20 | child spacing per type (§3.3; [RE-BLOONS] statically CONFIRMED, optional cross-check) | 0x10010b2ce / 0x10010b330 in `PopBloon` | `$xmm1` / `$xmm2` (half extent, spacing) with the parent type `*(int*)(*(long*)($r14+0x280)+0x30)`; expect Red 9.6, Ceramic 15, MOAB 20 |
| 21 | overkill and multi-layer (§3.4) | 0x10010b178 | `*(float*)($r14+0x300)` (negative = overflow), `*(long*)($r14+0x290)` status mask |
| 22 | regrow (§3.5) | 0x1001eac0e | `*(float*)($rdi+0xac)` timer, `+0xb0` = 3.0 |
| 23 | targeting choice (§4) | 0x1002b2fbb (after FindTarget) | `$rax` bloon, `*(float*)($rax+0x340)`, RBE `*(int*)(*(long*)($rax+0x280)+0x34)`, mode `*(int*)($rbx+0x244)` |
| 24 | range uses HitAddon (§4.3) | 0x100107ac1 | `$xmm0` = (r + HitAddon)², `$xmm1` = d²; test with a MOAB at the range edge |
| 25 | grid cell size (§5.3) | 0x10010c250 | `*(float*)($r14+0x30b8)`, `+0x30bc` (expected 20, 20) |
| 26 | pierce on an immune hit (§5.4) | 0x10041aa41 | the projectile's pierce `*(int*)($r14+0x278)` before and after on Black + Explosive |
| 27 | `PercentageChance` for other statuses (§5.7) | `CApplyStatusEffectTask::Apply` 0x100395b16 | `*(long*)($rdi+0x1f0)` type, `*(float*)($rdi+0x214)` chance |
| 28 | village non-stacking (§6.2) | `CTowerManager::CombineModifiers` 0x10016d59c | two villages covering one tower; read the combined level-0 modifier |
| 29 | Banana timing and value (§6.4) | 0x10036cb57 (spread cooldown), `CWeapon::Fire` 0x10036db8e (farm), `CCollectableTask::Collect` 0x1003b6650 | `$xmm1` = window/2; shot timestamps; payout `$xmm0` at 0x1003b6701; also test a farm placed between rounds (`*(int*)($rdi+0x140)`) |
| 30 | Red Hot Spikes persistence and RNG (§9.4) | 0x1004663b6, then `CProjectile::Process` 0x10041a702 on the spike projectile | pierce across a round change; the seed passed to `CreatePowerTowerInstance` 0x10012b470 (`$r8d`) |
| 31 | ability freeze between rounds (§6.1) | 0x10036d031 | hits while `roundManager+0x40 == 0` for ability weapons ([fix-farm] statically: outside Sandbox only before round 1, §2.4) |
| 32 | empty-region sync (§1.3) | `CGame::HandleDeclaredEmptyRegions` 0x100218e9e | how often it fires, and how many mirror bloons get flagged |
| 33 | [RE-BLOONS] MOAB-class RayIntersect radius (§5.6e) | 0x10042e3bb in `CRayIntersectionTask::FireAt` | `$xmm3` (radius) per MOAB/BFB/ZOMG damage state; small bloons should read Scale²·28.5 − 3 |
| 34 | [RE-BLOONS] side offset and node scale (§3.2) | `CMap::Load` 0x100227c88, `JSONToNode` 0x100234ce1 | offset vector per side (`CGlobalVariables+0x2c` = 1.0 is settled statically, §1.5); with #25 this fixes `player0_side` geometry and the ulp-level path lengths |
