# The bot's three powers: Tower Boost, Bloon Boost, Red Hot Spikes

Game behaviour from the 6.24 data files and the decompile (`tools/ida_run.py --db simpow`), the simulator code in
both engines, and real casts in the bot's own traces replayed with `tools/dense_hits.py TRACE SLOT AT N --power NAME
TICK` (a fork of the live importer's state at AT, the real entries injected into the sim at their real distance, the
cast in the sim, both fields read per tick). Earlier verified work used here: `engine_semantics.md` ("ES") §9,
`port_p4.md` / `port_p6.md` (PowerUseTracker, CPowerFactory, CApplyBloonSpawnModifierTask). Note:
`league.game.BOT_POWERS` holds `TrackPower_MonkeyGlue, EconomyPower_EcoBoost, BloonPower_ImprovedBoost`, not these three.

## Common: trackers, cooldown, the global lock

- `CGameProfile::StartGame` @0x10024e100: one PowerUseTracker per power (ctor @0x10024fc44): max uses = `Count`,
  CDMax = `MaxCooldown`, CDMin = `MinCooldown`, start elapsed = `MaxCooldown x 0.5` (HasInitialCooldown, absent in all
  three files = SPowerInfo default 1). `Update` @0x100246a4a: `elapsed += dt` (float32) while `elapsed < cooldown`;
  `IsReady` @0x100246a9e `elapsed >= cooldown`; `Use` @0x100246988 `uses += 1, elapsed = 0`. Cooldown
  `GetCooldownDuration` @0x100246b8c = `max(CDMax - sum of BoostReducer towers, CDMin)`.
- `CPowerButton::ButtonPressed` @0x100464ee2 refuses on the global lock (profile +0x240 > 0), a missing tracker,
  `!IsReady` or `RemainingUses <= 0`; `UsePower` @0x10046594a: energy (PowerEnergyCost), `Use`, lock =
  `PowerGlobalCooldown` (CGameRules +0x2f0; 0 in BoostsOnly.mode). The riverside arena trace has Tower Boost at frame
  5577 and Red Hot Spikes at 5604 (27 ticks): the lock there is under 0.45 s.
- Real (riverside, wattle, cards traces, frame 1): Tower Boost and Bloon Boost trackers 15.0 + dt, Red Hot Spikes 0.
- Sim: `match/powers.py:75` init_trackers, `:100` cooldown_of, `:269` activate_power (checks `:295-300`, use
  `:320-322`), `:431` process_profile; C++ `cpp/full/fs_match.cpp:461` cooldown_of, `:478` process_profile, `:647`
  do_power (Bloon), `cpp/full/fs_powers.cpp:596` pw_activate (Tower, Track). Equal.

## Bloon Boost (`BloonPower_Boost`)

1. Uses 3; first ready 15 s after the match start (901 tracker updates, ES §9.1); cooldown 30 s (MinCooldown 10
   only with Cobra BoostReducer towers); the global lock as above.
2. Cast: category Bloon, TargetingSide Opponent. `CPowerButton::FirePower` @0x100465736 -> `ActivateBloonBoost`
   @0x1004d4eaa on the caster's mirror of the opponent at once, network event 33 to the opponent, whose client fires
   it on its own (authoritative) field on arrival. The weapon's `ApplyBloonSpawnModifier` (`Apply` @0x10018ebd8):
   an SBloonSpawnModifier (Duration 12, SpeedMultiplier 1.2, Affects PlayerSent = 4, AffectsChildren true, Persists
   -1) added to the field's CBloonManager (@0x100109586) and to every queued sent wave (`ApplyModifierToWaves`
   @0x100156df2: only the Interval multiplier, 1.0, so no spawn time changes).
3. Which bloons: `CBloonManager::Add` @0x100109612, per modifier: a **sent** bloon (Affects 4; natural round bloons
   never) that **spawns** while the modifier is alive gets `CModifySpeedStatusEffect(BloonSpeedBoost, x1.2,
   duration = the modifier's remaining time)`, no type test: MOAB-class included. Bloons already on the track at
   the cast are not affected; bloons in the send queue at the cast are, if they spawn inside the window. The window
   starts before the BLOONS upkeep of the cast frame's tick; `CBloonManager::Process` decrements it each tick.
4. Children: `PopBloon` copies the status (`GetCopy` @0x1001e1c90) with the **full** original duration back
   (layers -1). A second speed modifier finds the status present and is discarded (`AddStatusEffect` refresh 0):
   the oldest wins. Visual BloonSpeedBoostEffect (ParticleEffect) is carried too (no gameplay effect).
5. Duration: the status lasts the modifier's remaining time at spawn (a bloon spawning 10 s in is x1.2 for 2 s);
   `Process` @0x1001e1d54: `remaining -= dt`, expired at `<= 0`.

Simulator: `match/powers.py:331-347` (the cast: a `bloon_boost` message with the network latency in a plain match;
at once on the mirror in a client or spectator config), `:401` `_apply_power_message`; `engine/tasks/powers.py:30`
apply_bloon_spawn_modifier; `engine/tasks/powers_bloon.py:130` apply_at_spawn, `:194` upkeep; C++
`cpp/full/fs_match.cpp:647` do_power, `:257` bloon_boost_arrival, `cpp/full/fs_powers.cpp:1541` pw_apply_at_spawn.
Both engines follow the steps above statement by statement. **Equal; no change.**

Real casts (our side cast it; SLOT 1 = our mirror of the opponent's field):

- `e10_match16_ceramic/.../btdb_20261105_172851_riverside_Arena_m1.btrace 1 9540 300 --power BloonPower_Boost 9544`
  (our tracker shows the use in frame 9544): 20 bloons entered in 300 ticks. The 6 sent Blacks: BloonSpeedBoost
  remaining at entry real = sim to 4 decimals (11.6333 at 9565 = 12 - 22 dt, then 11.0333, 10.4334, 9.2334, 8.6334,
  8.0334), speed 1.6650 px/tick in both (= 1.3875 x 1.2), track distance real - sim 0.000 over 46-132 ticks each.
  The 14 natural Reds: no status in either, 0.7875 px/tick, distance difference 0.000. `--core py` and the default
  `cpp` give the same output.
- `e10_match17_ceramic/.../btdb_20261105_180624_cards_Arena_m1.btrace 1 25065 300 --power BloonPower_Boost 25069`:
  a sent **BFB** entering at 25095: remaining 11.55 real = sim, 0.2700 px/tick in both (0.225 x 1.2), distance
  difference 0.000 over 271 ticks. 23 natural Blacks unboosted in both. One Black entering in the same tick as the
  BFB is boosted in the sim only: the tool marks every entry of a tick whose send queue shrank as sent, and that
  Black is a natural one (the 12-13 tick cadence of the round's Blacks), so it is a tool label, not a sim rule.

What cannot be compared in our traces: the opponent's own field (his window starts one network latency later, on
event 33; the sim's plain match models that with `UnknownsConfig.network_latency_s`); the spawn ticks of our sends
on his field (the replay injects the real entries). The window's end (720 ticks after the cast) is outside the 300
ticks compared here; ES §9.3 verified it on the Speed Bananza trace. Not seen in these casts: a boosted bloon's
children (verified in ES §9.3), a boosted MOAB's children.

## Tower Boost (`TowerPower_Boost`)

1. Uses 3; first ready 15 s after the match start; cooldown 30 s (MinCooldown 15 only with Cobra BoostReducer
   towers); the global lock as above.
2. Cast: category Tower, TargetingSide Self: `ActivateTowerBoost` @0x1004d44a8 -> `CPowerFactory::FirePowerTasks`
   @0x10012b5aa on the caster's own field, network event 32 for the mirror. The weapon's TowerModifier
   (`CApplyTowerModifierTask::FireAt` @0x100399e68, re-read): Range 100000 x 0.625 = 62500 world units, strict
   `d^2 < r^2` from (0, 0) through the field's own `CTowerManager::GetTowersInRange`: every tower of the caster's
   field **standing at the cast**, sentries included (they are tower-manager towers), the power agent (the task's
   user tower) excluded; for each such tower every entry of its +0x128 list (its aircraft) gets the modifier too, with
   no range or filter test. Towers placed later are not boosted (ModifyNewlySpawnedTowers false: FireAt subscribes to
   CTowerSpawnedEvent only when +0x249 is set), nor re-added when moved (ModifyMovingTowers false).
3. Effect: PriorityLevel 1, Cooldown and FireDelay `x 0.55556` (attack speed x1.8). The weapon state machine reads
   `Mod.Cooldown` / `Mod.FireDelay` every tick, so a running cooldown is shortened at once and lengthened back at
   once at the end; projectiles in flight keep their fire-time stack; abilities (AbilityCooldown) are not changed.
   A Banana Farm's weapon is a tower weapon like any other: its cooldown is shortened (the bananas come sooner; the
   farm weapon's `MaxShots` per round is not a stat the boost changes).
4. Duration: `Process` @0x10039a3c4 `elapsed += dt`, removed at `elapsed >= 12.0`: 721 updates, 720 boosted TOWERS
   phases (ES §9.2), real time (between rounds too).
5. Stacking: Stackable default 1, ReplacesPriorityLevel 0 (AddModifier @0x100398be8): a second cast would add a
   second x0.55556, but the 30 s (min 15 s) cooldown is longer than the 12 s window, so two never overlap. A Village
   aura (level 0) and the boost (level 1) multiply: the stack evaluates `x*a + b` per modifier, ascending level.

Simulator: `match/powers.py:326-330`, `engine/tasks/powers_tower.py:90` activate_tower_power, `:114`
fire_tower_power_tasks, `engine/modifiers.py:508` _targets_in_range (aircraft `:541-547`), `:551`
fire_tower_modifier, `:616` process_tower_modifier_task, `:125` apply_stack; C++ `cpp/full/fs_powers.cpp:311`
fire_tower_power, `cpp/full/fs_modifiers.cpp:507` fire_tower_modifier, `:472` process_tower_modifier_task.
**Equal; no change.**

Real casts (our own field, the authoritative one):

- `e10_match18_ceramic/.../btdb_20261105_184417_wattle_resorts_Arena_m1.btrace 0 8055 300 --power TowerPower_Boost
  8062`: every fire tick of every weapon equal over 300 ticks: three Monkey Engineers 14 / 14 each (22-tick period),
  the Banana Farm 3 / 3 (8067, 8166, 8265: a 99-tick period; its unboosted cooldown 2.9366 s is 176 ticks), the Ace's
  aircraft weapons 4 / 4 (78-tick period, unboosted 2.2857 s = 137 ticks), 3 / 3 and 65 / 65; aircraft positions
  equal at +1..+300. The real modifier task is listed in frames 8062-8782 (721 frames). `--core py` gives the same.
- `e10_match16_ceramic/.../riverside...btrace 0 5570 300 --power TowerPower_Boost 5577`: Bloonchipper, Banana Farm
  and aircraft fire ticks equal until 5611; after that the fields differ because our real Red Hot Spikes at 5604
  is not in the sim (one power per replay).

Not proven on a trace: a sentry, a Village-buffed tower, a tower placed or moved inside the window, and a tower
upgraded inside the window (whether the upgrade keeps the tower's modifier stack is not read here).

## Red Hot Spikes (`TrackPower_RedHotSpikes`)

1. Uses 3; MaxCooldown 0: ready at the match start and again at once after each use (elapsed 0 >= cooldown 0);
   the global lock as above.
2. Placement (PlacementMode Tower): `CPowerButton::BeginPlacingPowerTower` @0x1004654ec ->
   `HandleEvent(CTowerPlacementDone)` @0x1004663b6 -> `UsePower` + `FirePowerTasks` (seed 0). The test,
   `tower_placement::can_place` @0x10053bc10 -> `CMap::CanPlaceTower` @0x1002273ce: the PlacementRadius 8 HitTest on
   path pixels only (CanBePlacedOnPath true, land and water false), then `DoesTowerOverlap` @0x10016cfa6 (not over a
   tower). No cash: `CalculateTowerBaseCost` @0x10053a000 returns PowerEnergyCost for power tower types.
3. The pile: `FirePowerTasks` builds a transient power tower (RNG 48271), fires its weapon inside the call and marks
   the tower dead (`port_a.md`). One Projectile: NumPersists 20 (pierce 20; the .tower's "10 bloons" text is not the
   data), TerminateOnZeroPersists, CollisionType **Continual** (no hit memory: a bloon on the pile is hit every tick,
   1 pierce each), Damage 1 Plasma, SpreadAngle 180 from the tower RNG. Camo: hit (`CWeapon::Fire` @0x10036db8e,
   the tower's CanTargetCamo true). Lead: popped (Lead.bloon DamageImmunity Piercing, Fire, Juggernaut, MOABMauler;
   no Plasma). MOAB-class: 1 damage per tick of overlap, 1 pierce each.
4. Lifetime: none; RemoveOnRoundEnd false, `RemoveAfterRoundStart` (2) is not a string in the binary: the pile stays
   across rounds until its 20 pierce is used. Timing: the game creates it after the cast frame's phases (frame F
   shows the use and the pile at pierce 20; its first hit is in F+1, ES §9.1 [s-late]); the sim fires it at the start
   of the tick its action is applied, so a cast applied in the tick of F+1 hits as the game does (its tracker shows
   the use one tick later, which changes nothing with cooldown 0).
5. Limit: Count 3 = three piles per match. LimitedAmount 3 is read by `can_place_another_tower` @0x10053d410 for the
   setup's limited towers (`port_p6.md`, which corrects ES §9.4's "never read"); with Count 3 the use count caps it
   the same.

Simulator: `match/powers.py:308-315` (placement and limit checks), `:164` _track_power_placement_ok, `:208`
_fire_power_tasks, `:356-365`; `engine/tasks/powers_track.py:121` power_context, `:174` run_root_tasks; C++
`cpp/full/fs_powers.cpp:491` placement_ok, `:503` fire_track_placed. **Equal; no change** (the header comment of
`fs_powers.cpp` named Red Hot Spikes as the legacy no-camo context; `LEGACY_CONTEXT_POWERS` is empty: corrected).

Real cast: `e10_match18_ceramic/.../wattle_resorts...btrace 0 1685 300 --power TrackPower_RedHotSpikes 1692` (drop
148.25, 103.50 sim coordinates): real pile 20 -> 12 pierce over 294 frames, 8 pops; sim 8 pops, pierce 12 at the end,
first hit in the same tick; the field (bloons, layers, lives) equal at +1 / +30 / +60 / +120 / +200 / +300 and all 36
entered bloons' track distances equal (0.000). `--core py` gives the same. Earlier: nine uses in ES §9.4.

Not proven on a trace: a MOAB-class or Lead bloon on a pile, the overlap refusal next to a tower.

## Tool notes (`tools/dense_hits.py --power`)

- An Opponent power (Bloon Boost): SLOT is the target's field; the other slot casts with `transit_ticks=1` one tick
  early, so the modifier is added in the NETWORK phase of the tick of frame TICK (the frame whose tracker first
  shows the use).
- A placed power: frame TICK is the one that first shows the pile (its drop point is read there); the sim casts in
  the next tick, the pile's first hit as in the game.
- The "sent" flag of an injected bloon is a heuristic (the send queue shrank that tick); a natural bloon entering in
  the same tick as a send is labelled sent (cards 25095).
