# Own-field exactness gate, 2026-11-26

The bot's own recorded matches (`game_data/live_sessions/*/traces/validation/*.btrace`) replayed in the simulator
from the derived inputs (`trace.dataset.derive`: the opponent's sends enter our field at the tick its frames show
them in our sent queue), our field compared with the real frames (`trace.diff.run_diff` with `scan`; config
`trace.dataset.replay_config`). The opponent's field is a network mirror and is not judged. Frames from the real game
over on (`over2` rising) are not judged: the game stops processing the match there.

Rerun: `tools/exact_own_field.py <session dirs or .btrace>` (per trace: rounds, lives lost real / sim per round,
the lives timeline, round-end lives and cash, bloon types per frame, the first divergences on our field with their
round, refused inputs, frame gaps, held frames; totals at the end).

## Results, first pass (branch `exact` 838cc18e plus the held lag per tick and the pull-end sample rule)

| trace | rounds | lives timeline | first divergence on our field (tick, round, what) | class |
|---|---|---|---|---|
| arena_20261126a glacier | 7 | reproduced | none | - |
| arena_20261126b bottomless_pit | 12 | reproduced | t12253 r11 cash +60 for 15 frames (a banana pull) | a (open 1) |
| arena_20261126c in_ruins | 38 | reproduced | t10901 r9 cash +60 (banana pull); t13210 r12 Wizard projectile y 3e-4; t38409 r28 a Pink popped in the sim only | a (open 1), c (open 2, 3) |
| arena_20261126d swan_lake | 35 | differs r32 (real 57 sim 105) | t10927 r10 cash +60 (banana pull); t26814 Wizard projectile 2.5e-4; t39723 r29 tower RNGs at the frame before the 332-frame hold | a (open 1, 4), c (open 2) |
| arena_20261126e mine | 26 | differs t22724 r20 (real 147 sim 146); sim dead r26 | t12831 r13 Wizard 2-1 projectile x 2.8e-4 (launch direction); t15325 r15 Wizard target 64 / 45; t15449 a Blue popped in the real game only | c (open 2) |
| arena_20261126f sprinkler | 21 | reproduced | t12676 r12 cash +60 for 417 frames (banana pull) | a (open 1) |
| arena_20261126g shallow_river | 15 | reproduced | none | - |
| practice_20261126a wizards_keep | 10 | reproduced | none | - |
| practice_20261126b supermonkey | 9 | reproduced | none | - |
| e10_match1 patch | 3 | reproduced | | |
| e10_match3 concrete_alley | 4 | reproduced | | |
| practice_20261124_plan wattle_resorts | 5 | reproduced | | |
| arena_20261106T040549Z ink_blot | 4 | reproduced | | |
| e10_match2 frozen_river | 16 | reproduced | t6377 r6 an Engineer sentry projectile | c (open 5) |
| e10_match8 battle_river | 5 | reproduced | | |
| arena_20261124_plan park | 10 | differs t12061 r10 (real 94 sim 90) | t11450 r10 White / Zebra order, a BloonSpeedBoostEffect on the sim's White | c (open 6) |
| e10_match19_moab cards | 12 | differs t7923 r7 (real 134 sim 137) | t2460 r2 AcePlane weapon timer; the opponent's Knock Out on our Ace refused (power_invalid_target) | a (open 7) |
| arena_20261106T043203Z farmyard | 10 | reproduced | t12289 r9 cash +120 for 157 frames (banana pull) | a (open 1) |
| arena_20261107T030143Z game | 14 | reproduced | | |
| arena_20261107T210808Z ying_yang | 8 | reproduced | | |

Totals over these 20 traces: lives timeline reproduced exactly in 16 of 20. Mean |lives lost real - sim| per round:
2026-11-26 set 1.430 over 100 rounds (seven traces of one batch; in_ruins 0.000, swan_lake 2.057); November batch
2.527 over 91 rounds.

## Fixes of the first pass (each affected more than one trace)

1. Held frames (class d / a: the trace and the input stamps). A frame of the local field whose game clock repeats the
   previous one: the game did not step (swan_lake 031458 t39724-t40055, 332 frames, `over1` set). The sim stepped
   on, so from there every timer was one tick ahead per held frame. `trace.inputs.HeldFrames`: run_diff holds the
   sim on those frames, and each derived input stamp subtracts the held frames up to its own tick (`lag_at`; an
   input added after the frame pass, e.g. a guest's round-start messages, keeps its tick's count).
2. Banana pulls (class a, cash): a pull made and ended at its HUD sample in one frame got a second HoverCollect at
   the same point, which claimed a second banana in the same tick (bottomless_pit 014307 t10200: the game collects
   one at 10200 and the next at 10201). The pull-end sample is skipped when it repeats the frame's latest sample (it
   is kept after a ray sample: sprinkler 042118 t7598).
3. Shred MultiLayerDamage (class c, both engines): `status._add_multilayer` / `fs_status.cpp add_multilayer` made a
   permanent MultiLayerDamage on every shredded Ceramic layer; the game's `CShredBloon::Process` @0x1001be28a adds
   `CMultiLayerDamageEffect(false, 0, true)` whose Apply (@0x1001e92aa) expires it at once (health >= 0 before the
   damage); `CBloon::Process` @0x100173012 erases it on the next walk. Now remaining 0, not permanent. in_ruins
   014836 t27465: one frame with MultiLayerDamage, as the game.
4. Replay config: `trace.dataset.replay_config` (hand_aim off, `recorded_opponent_rounds` on a host client, as
   `trace.diff`'s command line) for `dataset.replay`, `match_reading`'s sim view and the gate; before it the
   host client's `OpponentRoundComplete` inputs were refused ("needs a host client").

## Second pass (branch `exact2`)

Fixes:

5. Bloonchipper release curve (class c, both engines; `engine/status.py _curve_apply / _curve_process`,
   `cpp/full/fs_status.cpp curve_apply / curve_process`, `live/importer.py`). `CMoveOnCurveStatusEffect::Apply`
   @0x10018610a reads the tower's game rotation (+0xbc, in [90, 450)), takes
   `MATHS::DegToRad(f32(f32(f32(rot + 180) - 90) + a))` in float32 (`f32(f32(d * pi_f) / 180)`), `r1 = lerp(60, 100,
   u1)`, `a = lerp(-40, 40, u2)` (`MATHS::lerp` @0x1007db145), and builds the control points in world coordinates
   (tower world XY plus `cos * r`), the end point from `CPath::Move`'s world position. The sim used its heading-style
   rotation, `math.radians` in double and field-local points. Now the same, the bloon's position converted back to
   local (exact: world - origin 16). The "Wizard bolt direction" difference was the target bloon on such a curve: mine
   035532 t12798-12806 is bit-exact (rotation, target position, bolt); in_ruins t13210 and swan_lake t26814 are gone,
   and in_ruins t38409 (a Pink popped in the sim only) with them.
6. Round-start messages handled during a held match (class a; `trace/inputs.py SpectatorMessageScan`, `HeldFrames`).
   swan_lake 031458: during the hold t39724-t40055 the guest adds the timers (30, 0.0001) and (31, 56.80) with
   elapsed 0 (no update runs), two in one frame. They were missed (the scan wanted elapsed == dt, one per frame), so
   round 30 started one round late in the sim. Now every new (round, threshold) of a frame counts, and an input seen
   in a held frame is stamped before the next step (`HeldFrames.stamp_lag`). swan_lake: lives reproduced.
7. Banana collection (class a; `trace/inputs.py`, `match/actions.HoverCollect.claim`, `engine/collectables.py
   hover_collect`, `fast/bridge.py`, `cpp/full/fs_actions.cpp`, `fs_collectables.cpp col_hover_collect`, `fs.h`).
   Every claim of the game is a new `CCollectCollectableTask` in the frame (`CGameHudScreen::CollectableInput`
   @0x10056b846 makes one per HUD tick). The derivation's pull-end cursor sample moved the cursor but also claimed
   (bottomless_pit t10200). It is now `HoverCollect(claim=False)`: the running pulls follow the cursor, no new pull.
   The ray sample of a pull's step keeps claiming: with `claim=False` too, e10_match14 145045 t32222 misses a pickup
   6 px from the ray point that the game collects with no new pull listed (2767 frames -60), with a claim sprinkler
   t12676 takes a banana one tick early (5 frames +60) and match14 t13144 one (282 frames +60) (open 1).
   A tap (`FindTasksInRange` @0x1001716a6, radius 50) collects every pickup in range: the derivation put one
   `CollectAt` at each vanished pickup, which also took a listed one within 50 of it (sprinkler t13382: three
   pickups gone, a fourth 24.5 from one of them stays). `_tap_points` now places one tap that reaches exactly the
   gone ones when a per-pickup tap would take a staying one. sprinkler t13382 and farmyard t12289 are gone.
8. Knock Out target (class a; `trace/inputs.py`). A TargetTower power on the opponent shows on the target's field as a
   new `CApplyTowerModifierTask` of an unlisted owner at the target tower's position (cards 185204: use t2459 field
   0, task t2460 field 1 at the Ace). The use now names that tower (`opp_ordinal_ref`) and arrives in that frame;
   the refusal `power_invalid_target` is gone.

## Results, second pass

| trace | lives timeline | first divergence on our field now |
|---|---|---|
| arena_20261126a glacier | reproduced | none |
| arena_20261126b bottomless_pit | reproduced | t12253 r11 cash +60 for 15 frames (open 1) |
| arena_20261126c in_ruins | reproduced | t10901 r9 cash +60 (run before fix 7); t48631 r33 a Green / Red pop order |
| arena_20261126d swan_lake | reproduced (was: differs r32) | t10927 r10 cash +60 (run before fix 7); t39933 tower RNGs inside the hold (the sim applies the reseed at the hold's end; held frames only); t48958 r35 a bolt y 5e-4 |
| arena_20261126e mine | differs t22724 r20 (unchanged) | t15325 r15 Apprentice target real 64 / sim 45 (open 2) |
| arena_20261126f sprinkler | reproduced | t12676 r12 cash +60 for 5 frames (open 1) |
| arena_20261126g shallow_river | reproduced | none |
| practice_20261126a / b | reproduced | none |
| arena_20261106T043203Z farmyard | reproduced | none (was t12289 cash) |
| e10_match19_moab cards | differs t7923 r7 (unchanged) | t2460 r2 AcePlane weapon timer (open 3) |
| arena_20261124_plan park | differs t12061 r10 (unchanged) | t11450 r10 (open 4) |
| e10_match20_ceramic, 18_ceramic, 6, 21_ceramic, 11, 7c | reproduced 6 of 6 (109 rounds, mean 0.000) | |
| arena_20261107T000608Z volcano, T014730Z sprinkler, T021257Z frozen_river, T053406Z frozen_river, T170852Z park | reproduced 5 of 5 | |
| e10_match4 supermonkey | differs t31059 r24 (real 116 sim 114) | t19076 r18 a Ninja projectile x 3 px, the Ninja's RNG at t19080 (open 8) |
| e10_match10 yellow_brick | not judged | the trace has no map and none fits (class d) |
| e10_match10b yellow_brick, e10_match12 battle_sands | reproduced 2 of 2 | t15944 r16 cash for 1 frame (10b) |
| e10_match13_ceramic swamp | differs t38383 r28 (real 130 sim 128) | (open 9) |
| e10_match14_ceramic battle_sands | reproduced | t13144 r11 cash +60 for 282 frames (open 1) |
| e10_match15_ceramic battle_sands | differs t23494 r19 (real 90 sim 95) | t19257 r17 an AcePlane projectile 0.25 px; t18423 r16 cash +60 (open 1, 10) |
| e10_match5, e10_match9b, e10_match16_ceramic, e10_match17_ceramic | reproduced 4 of 4 | e10_match9b t29012 r23 an AcePlane projectile 0.25 px (lives reproduced) |

Totals (2026-11-26 set, nine traces): lives reproduced in 8 of 9 (first pass 7 of 9: swan_lake fixed); mean |lives
lost real - sim| per round 1.430 over 100 rounds for the seven-trace batch (mine only), in_ruins 0.000, swan_lake
0.000 (was 2.057). November first-pass set (11 traces): 9 of 11, 2.527 over 91 rounds (park and cards unchanged).
November traces judged now for the first time: 21 of 22 (e10_match10 has no map), lives reproduced in 18 of 21
(e10_match4, e10_match13_ceramic, e10_match15_ceramic differ). The run used the ray-sample rule `claim=False` for
the November-B and later runs before the final rule (claim) was set; e10_match14 / 15 were rerun with the final rule.

## Third pass (branch `exact2`, after the merge of main)

Fixes:

9. Knock Out on an aircraft (class c, both engines; `engine/subtowers.py _process_flying`,
   `cpp/full/fs_aircraft.cpp process_flying`). `CBaseTower::ProcessWeapon` @0x1002b2d96 returns before FindTarget and
   the weapon's Process when the tower's own stack is not functionally enabled (0x1002b2ddb,
   `CModifierStack::CalculateIsFunctionallyEnabled` @0x1002b837c reads only that stack). The planes of a knocked-out
   Ace get the modifier (`CApplyTowerModifierTask::FireAt`, `modifiers._targets_in_range`), but the sim ran their
   weapons anyway. cards 185204: no divergence on our field now (was t2460, lives from r7).
10. Spawn-modifier rank-up (class c, both engines; `engine/bloons.py add_bloon / _regrow / _upgrade_due`,
    `BloonTable.upgrade_to`; `cpp/full/fs_bloons.cpp add_bloon / do_regrow`, `Bloons::upgrade_to`, `fs_io.cpp`,
    `fast/bridge.py` pack, ABI 27). `apply_rank_increase_to_bloon` @0x100106da3 writes the pending type to +0x288 and
    leaves the type; `CBloonManager::Process` @0x10010b8d8 runs the bloon's Process (it moves as its own type) and then
    `UpgradeBloon` @0x10010bd22 when +0x288 is set: a new bloon of that type at the same distance, the statuses copied,
    appended after the loop. The sim changed the type at spawn. The Regen copy's Apply pushes the new type on the
    lineage. park 163103: Upgrade Bloons at t11441; a sent White spawns at t11450 and becomes a Zebra at t11451 after
    moving 1.538 (a White's step); a Black child regrows into a Zebra at t11632. park: lives reproduced, no divergence.
11. Match end (class a; `match/actions.GameOver`, `match/match._do_game_over`, `trace/inputs.py`). A client trace whose
    local frame shows `over2` with lives left: the opponent's message ended the match; `GameOver` by the mirror
    player at that tick sets its game over and END_CHECK ends the match there (the C++ engine hands that tick to the
    Python engine, as for the other mirror inputs). bottomless_pit 014307: the sim ends at t13045 with the real game.

Checked: tests/fast and tests/conformance in groups with `-n 2` on the merged code, all passing;
`test_powers_native::test_bloon_power_effects[power_bloon2]` no longer saw a filtered status at its sampled ticks
after fix 10 (digests equal), its "filter" expectation is kept for `power_bloon` only.

Findings without a fix:

- mine 035532 t15325 (open 2): Pink 5110 is 17 px from the tower, inside the range (75), not outside it. The scan's
  position source is `GetXY` (vtable +0x108) for the range test and `GetX`/`GetY` (+0x110/+0x118) for the grid
  rebuild, the recorded position in both; the recorded flags bytes (+0x2f8..) of 5110 and 5091 differ only in +0x2fa
  (no move, the curve); cell size 21 x 24 recorded in the round record; `CBaseTower::FindTarget` @0x1002b338c calls
  `GetFirstBloon(pos, range)` for First. No input to the scan found that differs.
- frozen_river 153445 t6377 (open 5): the sentry nail 1850 (NumPersists 2, `CutOffDistance` 161 x 0.625 = 100.625,
  8.385 px per tick) hits a Blue at t6377 (pierce 2 -> 1, the Blue pops into a Red at t6378). The sim's nail is
  dead in t6377 with pierce 1, the game's in t6378 with pierce 1, both before the cut-off distance (83.9 / 92.2
  travelled). What ends it is not found.
- AcePlane projectiles: a new plane projectile 0.16-0.25 px off in its first frame in e10_match7c t15488,
  e10_match9b t29012, e10_match13_ceramic t24165, e10_match15_ceramic t19257 (each then pops a bloon one frame
  apart); one cause not found. e10_match15 lives differ from r19, e10_match13 from r28.
- Banana pulls (task 5): every remaining case is a pull whose cursor between two HUD samples is not recorded; the
  ray sample is a point derived from the pull's step, not a recorded cursor. e10_match12 131921 t13931: the ray
  sample (15.31, 295.27) is 1.3 px from a banana at (16.55, 294.24) that the game never collects in that pull
  (it stays listed), while e10_match14 145045 t32222 needs the ray sample to claim. No rule on the recorded
  samples gives both; these are a recording limit. Each is one banana (60 dollars) collected early (+60, the sim
  claims at a ray sample) or late (-60), then equal again: bottomless_pit t12253 +60 15 frames; sprinkler 042118
  t12676 +60 5; in_ruins t13440 +60 2705; swan_lake t10927 +60 122; e10_match14 t13144 +60 282; e10_match15
  t18423 +60 13684; e10_match12 t13932 +60 1374; e10_match13 t13765 +60 11607; e10_match20 t9849 +60 292;
  e10_match21 t26286 +60 225; volcano 190700 t10467 +60 1587; frozen_river 003502 t11683 +60 8581; sprinkler
  204846 t19196 +60 96; e10_match10b t15944 -60 1 frame. Lives are reproduced in every one of these traces except
  e10_match13 and e10_match15 (AcePlane, above).
- e10_match6 t19790: a MOAB's MOABHealthBoostEffect (cosmetic, not emitted by `powers_bloon.py` step 7c); lives
  reproduced. e10_match12 t19843: a regen White is a Zebra without Regen in the sim (as before this pass).

## Results, third pass (all 2026-11 traces, merged code plus fixes 9-11)

| set | lives reproduced |
|---|---|
| 2026-11-26 (nine traces) | 8 of 9 (mine 035532 differs t22724 r20, open 2) |
| November first-pass set (11 traces) | 11 of 11 (park and cards now reproduced) |
| November traces judged in the second pass (21; e10_match10 has no map) | 18 of 21 (e10_match4 t31059 r24, e10_match13_ceramic t38383 r28, e10_match15_ceramic t23494 r19) |

The sim ends at the real `over2` tick in every trace except mine 035532 (no `over2` recorded), e10_match4 and
e10_match15 (lives differ), and e10_match16_ceramic (the sim ends at t24871, the game at t24951: the mirror's lives
reach 0 earlier in the sim; our field reproduced).

## Fourth pass (branch `exact2`)

The gate (`tools/exact_own_field.py`, `trace.diff.run_diff`) replays the Python engine (`match.match.Match`).

Fix:

12. Aircraft projectiles (class c, both engines; `engine/projectiles.py _step_world`, `cpp/full/fs_projectiles.cpp
    step_world`). A projectile whose owner is an aircraft, on the left field (origin 16, 0), steps in the side-local
    frame (`p.x += step`) and the trace shows `f32(local + 16)`; on the right field and for other projectiles the
    world-grid step stays (the side-local step on the right field moved arena_20261107T030143Z, e10_match11,
    e10_match19_moab, e10_match20 off and e10_match14's lives at r25; the world step reproduces them). e10_match7c
    002320 t15447: the Neva-Miss
    dart's recorded x 133.0125732421875 is `f32(f32(119.85963439941406 - 2.847069) + 16)` (local 117.01256561, the
    +16 a round-half-even tie); the world step gives 133.01255798. With the fix the dart is exact to t15488 (it
    passes 0.15 px from its target, where a 1e-5 difference turned it the other way). The turn of
    `CTargetMovement::Process` @0x10041195c also takes `atan2f(bloon GetXY - projectile GetXY)` on world positions
    (0x100411a0e) in both engines. Results: e10_match13_ceramic lives reproduced (was r28); e10_match7c first
    divergence t15659 (was t15488); e10_match15_ceramic still differs t23494 r19 (real 90, sim 100; was 95) with a
    new first divergence t19233: a new MonkeyAce dart 1 ulp off in its first frame (launch position, not read);
    e10_match12 t16501 an Ace dart 0.13 px (lives reproduced; the t19843 White / Zebra difference no longer
    occurs); e10_match10b t27628 an Ace dart 2e-4 px at x -25.6 (new; lives reproduced); e10_match9b, 16, 18
    unchanged in lives. The 2026-11-26 set and e10_match4 are unchanged.

Findings without a fix:

- mine 035532 t15325 (open 2). `CMoveOnCurveStatusEffect::Apply` @0x10018610a sets the bloon's distance +0x340 to
  distance + release offset once (`*(v2 + 832) = *(v2 + 832) + this[48]`), sets +0x2fa (no move) and stores 4 in
  +0x2a8 (the old value kept in the effect, +0xb8); the trace's `distance` is +0x340 (recorder `BLOON_DISTANCE`),
  so 939.60 is the value `GetDistanceToPathEnd` @0x100173a62 (CPath length - +0x340) uses. `GetFirstBloon`
  @0x10010781c compares only that (`BloonCompare_DistanceThenStrength` @0x100109397: RBE on a tie); no test of
  +0x2fa or +0x2a8 (eligibility +0x2fc / +0x2f8 / +0x2f9, range with `GetHitAddon` = info +60, the weapon's
  CTargetingFilter; GetFlags @0x10016077c reads type, +0x290, +0x298, +0x2a0, underground). RebuildGrid
  @0x10010c1f0 files each bloon by GetX/GetY / cell (21 x 24), stable-sorted by the same comparator, after
  CBloonManager::Process pops and appends children (@0x10010b8d8). Recorded at t15325: Pink 5091 (945.03, 70.4 px
  from the Apprentice at range 75) is alone in cell (8,10) at t15324 and t15325; it and Pink 5110 (939.60, on the
  curve) were both created at t15324 (from Zebra 4968 and Black 5085). The game still takes 5110; the input that
  removes 5091 from its scan is not found (no camo send in the trace; camo +0x290 is not recorded).
- frozen_river 153445 t6377 (open 5). The sim's nail ends by its cut-off in the 12th step (travelled 100.625 =
  Mod.ProjectileCutOff(161 x 0.625)); the game's moves a 13th step. `CForwardMovement::Process` @0x1003f4f3e and
  `OnWeaponFired` @0x1003f4e76 match the sim (travelled += sqrtf(step^2), `travelled >= cutoff`, cutoff =
  Mod.ProjectileCutOff at fire); the game's cutoff for this nail is above 100.625 (a sentry modifier is the lead).
- e10_match4 163025 t19076 (open 8): a NinjaMonkey projectile 3 px off, unchanged; not read further.
- e10_match12 t19843 (task 4): the difference was there before the rank-up fix (an earlier run of this branch,
  log `g_x2`); after fix 12 it is gone.

## Seventh pass (branch `exact2`)

Fixes (both engines unless noted):

18. Hit ring (`engine/projectiles.py ring_add / ring_child`, `bloons.py`, `tasks/core.py` chain, `fs_projectiles.cpp`,
    `fs_bloons.cpp`). `CBloonManager::HandleCollision` @0x10010c8e4 writes slot[index] of the 20-slot ring (+0x224,
    count +0x274, index +0x278) and `PopBloon` @0x10010b13c copies the parent's slots 0..count-1 into the child from
    its index 0. The sim kept a list trimmed from the front. e10_match18 t17255 (Ace dart pierce 7 / 8) and
    e10_match15 t23499 (Ace dart pops Yellow 11848) are gone; e10_match15 reproduces through round 24 (was r19/r23).
19. Weapon sprites (`engine/weapons.py draw_weapon_sprites`, `towers.py`, `subtowers.py`, `fs_weapons.cpp`,
    `fs_towers.cpp`, `fs_aircraft.cpp`). `CWeapon::Draw` @0x10036d4ae runs for every weapon of a tower before its
    weapon loop, also a FiresWeaponsInSequence slot the tick does not process. [draw] (Python, trace replay only) a
    frame written within 4 ms of the previous one ran in the same `CApp::DrawView`; no draw before it
    (`actions.SameFrame`, derived from `wall_ns` in `trace/inputs.py`). e10_match5 t8808: frames 8807 / 8808 are
    0.239 ms apart; the Sub's slot 1 launches at the sprite angle 294.64 of the draw before 8807 (exact to t8812).
20. RandomFire point on the world float32 grid (`tasks/core.py _random_fire_sub_tasks`, `fs_collectables.cpp`).
    frozen_river 153445 t11632: the Sentry stood at local x 117.39579010 (world 133.39578247 in the game); its nail's
    launch and direction were 2-3 ulp off. t11642 and t15238 are gone; frozen_river shows no divergence.
21. Round seed in the gate (`tools/exact_own_field.py`): with a Cobra in a loadout, `trace.round_seed.solve_from_trace`
    as the diff CLI's `--round-seed auto`. The seed (`CRoundFactory+0xa8`, `clock()` at game load) is not in a trace;
    `ApplyBloonAdjustments` @0x10010d2ea seeds MINSTD with spawn counter + seed. e10_match12 t19843 (White Regen in
    the game, Zebra in the sim) is gone; e10_match12 shows only a banana-pull cash transient (t13932, 32 frames).
22. Local Track power press (`trace/diff.py _TowersThenPowers`, trace replay only). `CPowerButton::UsePower`
    @0x10046594a fires no tasks; the InstantUse power tower's weapon fires in `CTowerManager::Process` as the newest
    tower, so the tasks come after every tower's and before the aircraft's, and first move next tick. e10_match5
    t9879: the Monkey Glue (owner power tower 624) is task 2424, the Ace's eight darts 2426-2433; the sim listed the
    glue after the darts (was fired after the tick's phases).

Recording artefacts (closed, with the address):

- Weapon target recorded where the sim has none: e10_match4 t20562 (Ninja slot 1, Flash Bomb), e10_match10b t14970
  (Cobra slot 1), e10_match5 t4542 (MonkeySub slot 1, Twin Guns). `CBaseTower::ProcessWeapon` @0x1002b2d96 returns
  before writing +0xc8 when the slot is not enabled, else writes `+0xc8 = FindTarget` unconditionally before calling
  the weapon's Process (vtable +88). `CBaseTower::Process` @0x1002b2658 with FiresWeaponsInSequence runs ProcessWeapon
  only for each sequence group's current slot (and ManuallyFired slots); every other slot gets
  `CWeapon::UpdateAnimation` @0x10036d228, which does not read +0xc8. The recorded pointer is a stale value no code
  reads before it is overwritten.
- swan_lake 031458 t39933: tower RNGs differ inside the 332-frame hold (`over1`, the game does not step); the sim
  applies the reseed at its next step; equal after the hold.

Known differences left (not fixed this pass; towers they touch):

- in_ruins 014836 t48631 r33: Green 134807 / Red 134887 pop order (lives reproduced; towers not read).
- e10_match15_ceramic t34850 r25: a Green 0.05 px off (Ace traces: AcePlane, Monkey Sub on that field; not read);
  lives differ r30 (real 48 sim 52 at t43842).
- e10_match5 t14592 r14: an AcePlane dart y 2.6e-4 off (MonkeyAce; lives reproduced).
- Banana pulls (open 1, MonkeyFarm): cash +60 transients, e10_match12 t13932 among them.
- The live sim's Track power use (`match.powers.activate_power` from APPLY_ACTIONS) fires the tasks before the tick's
  TASKS pass; the trace replay fires them after the towers (fix 22). Red Hot Spikes is a bot power: not changed.

## Sixth pass (branch `exact2`; merged with the fifth pass, below)

Fixes (both engines):

15. Target movement direction (replaces fix 12; `engine/projectiles.py spawn_projectile`, `fs_projectiles.cpp`).
    `CTargetMovement::OnWeaponFired` @0x1004117c2 stores the passed fire vector (`a5`, FireAt's direction) divided
    by `sqrtf(x*x + y*y)`, as `CForwardMovement::OnWeaponFired` does; the sim took `(sin, -cos)` of the heading. One
    world-grid step for every projectile on both fields (`_step_world`, no aircraft or side switch). e10_match7c
    t15447 dart: the recorded 133.0125732421875 is the world step from the passed vector (the sin/cos direction was
    2 ulp off in x).
16. Target movement turn target (`_move_target`, `move_target`): `want = atan2f(dy, dx)` (float32 libm, numpy's
    float32 arctan2 in Python), not double atan2 rounded. e10_match7c t17733 dart: y one ulp off with the double.
17. A shot with no target (`engine/weapons.py _rotate_to_face_target` and `fire`, `fs_weapons.cpp`).
    `CWeapon::RotateToFaceTarget` @0x10036cee6 stores weapon +0xd0 = bloon GetXY - tower GetXY (float32);
    `CWeapon::Fire` @0x10036db8e passes +0xd0 to the root tasks when +0xc8 (the target) is null (ctor (0, -1)); the
    sim used the heading's sin/cos. frozen_river 153445 t6365: Sentry 1280 fires nail 1319 after its 0.2 s fire
    delay with the target gone; with +0xd0 the nail's step length is 8.385416984 (sin/cos gave 8.385417938), its
    travelled after 12 steps stays below the cut-off 100.625 and it moves the 13th step as in the game (exact to
    t6378). `CForwardMovement::Process` @0x1003f4f3e and `OnWeaponFired` @0x1003f4e76 were re-read: they match the
    sim, and no modifier changes the sentry nail's cut-off (MonkeyEngineerSentry.upgrades has no CutOffDistance).

Findings without a fix:

- e10_match10b t14970 Cobra slot 1 (Misdirection) and e10_match4 t20562 Ninja slot 1 (Flash Bomb) record a target
  while the sim's is none. Both towers have FiresWeaponsInSequence; the slot is not processed in those frames
  (cooldown timer 0 not advancing, shots unchanged) and the recorded index walks down (Ninja 57, 56, 55 .. 51, then
  -1 at t20578), as a pointer kept in weapon +0xc8 would whose CBloon memory a new bloon reused. Inferred, not
  confirmed: `CBaseTower::ProcessWeapon` overwrites +0xc8 from FindTarget before the weapon's Process, so the
  recorded value is not read by the game. Also present with the code before fix 15.
- e10_match15 t23499: Ace dart 7120 pops Yellow 11848 in the game, not in the sim, with no position divergence
  recorded before it; not read.
- e10_match12 t19843: the White / Zebra rank-up difference is present again (lives reproduced).
- e10_match18 t17255: Ace dart 4784 hits in the game, not in the sim (pierce 7 / 8), a Blue pops one frame apart
  (lives reproduced); the same kind as e10_match15 t23499; not read.
- e10_match5 t4542 MonkeySub slot 1 target (real 75, sim none) and t8808 a MonkeySub projectile 11 px off (lives
  reproduced). Present before the merge of `mine` and unchanged with fix 15/16 or fix 17 reverted; not read.
- frozen_river 153445 t11642: a sentry nail y 4e-4 off, t15238 a sentry nail dead one frame apart (lives reproduced).

Results, sixth pass (fixes 13-17, after the merge of `mine`, whole gate):

| set | lives reproduced |
|---|---|
| 2026-11-26 (ten traces, practice a / b included) | 10 of 10 |
| November traces (31; e10_match10 has no map) | 30 of 31 (e10_match15_ceramic differs t29924 r23, real 52 sim 49; was r19) |

Ace traces (7c, 9b, 10b, 12, 13, 14, 15, 18): no AcePlane projectile position divergence remains; e10_match13 is
reproduced (was r28 before fix 12); e10_match7c and e10_match9b show no divergence on our field.

## Fifth pass (branch `mine`)

Cause of mine 035532 t15325 (open 2): Pink 5091 is underground in the game at t15325, so no First scan sees it.

- The trace: route 1 of mine (path_index 1) has the tunnel node#8, points at 871.1256 and 945.1324, entered by a link
  with flags 0x3 (underground bit 2); node#9 starts at 967.1551, so (945.1324, 967.1551] is a link gap. Zebra 4968
  (947.73 at t15322) pops in the gap; its Pink 5091 is created at t15324 at 942.37 (inside the tunnel), moves to
  945.03 at t15325 (still inside) and to 947.69 at t15326 (past it). The recorded First targets of the Apprentices
  over t14000-t16000 agree with "no bloon on a normal move inside a tunnel node is targetable" in 1968 of 2001
  frames of tower 608; the other 33 are all bloons that do not move (MoveOnCurve, MoveToPath, a Chipper's hold).
- The game: `CBloon::IsUnderground` @0x100173460 = type <= 0xFFF and (+0x37c & 2) and not (+0x355 & 2). +0x37c is
  the copy of the move flags `CBloon::UpdateMotion` @0x1001731f0 writes after `CPath::Move(d, SMoveResult)`
  @0x100240866 (flags = the located link's flags `GetNodeLinkTo`, | 0x200 when the located a4 and a5 nodes differ:
  a link gap). `CBloonManager::PopBloon` @0x10010b13c places each child with `CPath::Move` + `UpdateMotion(0, 0)` at
  its own distance (+0x37c from its own position) and then copies the parent's move result +0x344..+0x37b over the
  child's (the flags +0x354 included, +0x37c not). So until its first `UpdateMotion` a child is underground when its
  own located link carries the underground bit and the parent's flags carry no gap; its first move (the copied
  cursor, `LocatePositionOnPath` @0x100240aea searching back from the parent's node) writes both from its own
  position. Bloons that do not move (`CBloon::Process` @0x100173012 skips `UpdateMotion` with +0x2fa set, a
  stopping status) keep their flags, also when their distance changes without a move:
  `CMoveToPathStatusEffect::SelectTargetLocation` @0x1001e2754 scales +0x340 and calls the two-argument
  `CPath::Move` (no move result written), `CMoveOnCurveStatusEffect::Apply` adds the release offset.
- 5091: created in the gap's shadow (Zebra in the gap: not underground at t15324), underground after its first move
  (945.03 in (871.13, 945.13]), visible at t15326. The sim's [ug-hold] rule (the parent's path flag until the child
  passes the parent's distance, ~950) kept 5091 visible at t15325. interchange 230913 t6940 (the case the rule was
  made for): Pink 5241 is created at 103.95 inside the underpass by Black 5144 at 112.39 in the gap after it, and is
  hit in its creation tick (popped in the frame it first appears): the creation-tick rule above.
- mine t15660 (found after the first change): Yellow 5420, a Chipper shred child at 907.96 (inside the tunnel), is
  targeted in the game; its parent Green 5203 last moved at 1350.37 (a link gap), then MoveToPath set its distance to
  907.96 without a move, the Chipper sucked and shredded it: 5420 inherits the gap flag.
- Hypotheses (a)-(d) of the brief: (a) the eligibility bytes +0x2f8 / +0x2f9 of 5091 are 0 / 1 at t15324-t15326; the
  First scan has no hit-list term (`GetFirstBloon` @0x10010781c: eligibility, range, `CTargetingFilter::Filter`); the
  filter's IsUnderground term is the cause. (b) `RebuildGrid` @0x10010c1f0 sorts every cell by
  `BloonCompare_DistanceThenStrength` (boost list sort), and First compares across cells; the order is not the cause.
  (c) range: 70.44 from the tower, launch offset (0, 0) recorded; not the cause. (d) 5091 has no status at t15324-6.

Fixes:

13. Underground of new children (class c, both engines; `engine/bloons.py _pop / _move_gap / hold_move_gap /
    _drop_ug_hold`, `engine/paths.py RuntimeRoute.gaps / underground_raw`, `engine/status.py _mtp_apply /
    _curve_apply`, `cpp/full/fs_bloons.cpp pop_one / hold_move_gap / move`, `fs_status.cpp`, `fs.h`, `fs_io.cpp`,
    `fast/static.py`, `fast/bridge.py`, ABI 28). `BloonTable.ug_hold` is now id -> the inherited gap flag, for every
    child on a route with underground links and for a bloon whose distance changes without a move, dropped at the
    bloon's next move. A child's underground = can go underground and its distance in an `underground_raw` interval
    (last point of node k-1, last point of node k] of an underground node k and not the parent's gap flag (held, else
    the route's gap at the parent's distance).
14. Track-power pile (class a; `trace/inputs.py`). The previous frame's task pointers that mark a task as not new
    now leave out the tasks listed dead (freed after their frame): mine t34041, the Monkey Glue pile 15860 sits at the
    pointer of projectile 15849, dead in t34040, so the use had no position and was refused (open 6).

Results, fifth pass (fixes 13 and 14, the ten 2026-11-26 traces):

| trace | lives timeline | first divergence on our field |
|---|---|---|
| arena_20261126a glacier | reproduced | none |
| arena_20261126b bottomless_pit | reproduced | t12253 r11 cash +60 for 15 frames (open 1) |
| arena_20261126c in_ruins | reproduced | t13440 r12 cash +60 (open 1); t48631 r33 a Green / Red pop order |
| arena_20261126d swan_lake | reproduced | t10927 r10 cash +60 (open 1); t39933 tower RNGs inside the hold; t48958 r35 a bolt y 5e-4 |
| arena_20261126e mine | reproduced (was: differs t22724 r20) | none (was t15325) |
| arena_20261126f sprinkler | reproduced | t12676 r12 cash +60 for 5 frames (open 1) |
| arena_20261126g shallow_river | reproduced | none |
| arena_20261126h battle_sands | reproduced | none |
| practice_20261126a / b | reproduced | none |

Totals: lives reproduced in 10 of 10; mean |lives lost real - sim| per round 0.000 over 182 rounds. With fix 13
alone mine reproduced to round 25 and differed in round 26 (the refused Glue, real 59 sim 0 at the end).

## Open after the second pass

1. Banana pulls (a): the cursor of a pull's Process between HUD samples is not recorded. bottomless_pit t12253 (the
   first step is 17.5 px, no ray sample; the sim collects at once, 15 frames), sprinkler t12676 (5 frames),
   e10_match14 t13144 (282 frames), e10_match15 t18423. A ray sample claims or not: either rule leaves cases.
2. (closed in the fifth pass, fix 13) mine 035532 t15325 r15 (c): the Apprentice (First, windup) loses its target (Green 58 leaves range) and the game
   picks Pink 5110 (distance 939.60, on a Bloonchipper release curve, 17 px from the tower) over Pink 5091 (945.03,
   no status, 70.4 px, in range, same route 1, alone in its cell (8,10) of the 21x24 grid). Bloon positions,
   distances and routes of the window's cells are equal in both; GetFirstBloon @0x10010781c with
   `BloonCompare_DistanceThenStrength` @0x100109397 (`GetDistanceToPathEnd` = path length - +0x340) prefers 5091 on
   these values. Not found: what hides 5091 in the game (its cell list at the rebuild, a grid not rebuilt in that
   tick, or a child bloon's state: 5091-5094 are four Pinks with consecutive ids). Mine's lives differ from r20.
3. cards 185204 (c): with the Knock Out now applied, the AcePlane weapon timer still runs one tick on in the sim at
   t2460 (real 0.95, sim 0.9667): the sim's Knock Out does not stop the plane's weapons at the frame the game does.
4. park 163103 t11450 r10 (c): White / Zebra order, a BloonSpeedBoostEffect on the sim's White.
5. frozen_river 153445 t6377 (c): an Engineer sentry projectile (lives reproduced).
6. (closed in the fifth pass, fix 14) mine 035532 t34040: our Monkey Glue use has no derived position (no pile task in the frames; the last round, the
   sim is already dead).
7. The sim's match does not end with the real one: the game sets `over2` from the opponent's message (bottomless_pit
   t13045: the mirror's lives are still 5 at t13044). Frames after over2 are not judged; no input ends the sim's
   match.
8. e10_match4 163025 t19076 r18 (c): a NinjaMonkey projectile 3 px off, then the Ninja's RNG; lives differ r24.
9. e10_match13_ceramic swamp: lives differ r28 (not read).
10. e10_match15_ceramic t19257 r17 (c): an AcePlane projectile 0.25 px off; lives differ r19.
11. Mirror `RemoveBloon` inputs refused ("no such bloon", e10_match15 8, e10_match5 72): the opponent's field, not
    judged.

## Open after the first pass (kept for the record; items 2-4 and 7 closed above)

1. Banana pulls, the remaining cases (a): bottomless_pit t12253 (a banana claimed in its first frame while the cursor
   moves: the first step is 17.5 px, not a full 10 px step, so no ray sample); sprinkler t12676; farmyard t12289.
2. Wizard projectile launch direction (c): a MonkeyApprentice 2-1 bolt differs by 1e-5 relative from its launch
   (mine 035532 t12829); also in_ruins t13210 and swan_lake t26814.
3. in_ruins t38409 r28: a Pink popped in the sim only.
4. swan_lake t39723: every tower RNG differs in the frame before the hold.
5. frozen_river 153445 t6377: an Engineer sentry projectile.
6. park 163103 t11450 r10: White / Zebra order with a BloonSpeedBoostEffect on the sim's White.
7. cards 185204: the opponent's Knock Out power on our field is refused (`power_invalid_target`, ticks 2459, 8443);
   mine 035532 t34040 Monkey Glue refused the same way.
8. The sim's match does not end when the opponent's mirror lives reach 0 (the real game sets `over2`).
9. Not judged: the 18 larger November traces.
