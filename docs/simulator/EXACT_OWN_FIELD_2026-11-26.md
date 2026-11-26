# Own-field exactness gate, 2026-11-26

The bot's own recorded matches (`game_data/live_sessions/*/traces/validation/*.btrace`) replayed in the simulator
from the derived inputs (`trace.dataset.derive`: the opponent's sends enter our field at the tick its frames show
them in our sent queue), our field compared with the real frames (`trace.diff.run_diff` with `scan`; config
`trace.dataset.replay_config`). The opponent's field is a network mirror and is not judged. Frames from the real game
over on (`over2` rising) are not judged: the game stops processing the match there.

Rerun: `tools/exact_own_field.py <session dirs or .btrace>` (per trace: rounds, lives lost real / sim per round,
the lives timeline, round-end lives and cash, bloon types per frame, the first divergences on our field with their
round, refused inputs, frame gaps, held frames; totals at the end).

## Results (branch `exact`, after the fixes below)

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
2026-11-26 set 1.430 over 100 rounds for the seven traces of batch a (0.000 for c, 2.057 for d); November batch
2.527 over 91 rounds. Not run in the time box: the 18 larger November traces (arena_20261107T000608Z,
T014730Z, T021257Z, T053406Z, T170852Z, e10_match4 .. 7c, 9b, 10, 10b, 11 .. 18, 20, 21).

## Fixes (each affected more than one trace)

1. Held frames (class d / a: the trace and the input stamps). A frame of the local field whose game clock repeats the
   previous one: the game did not step (swan_lake 031458 t39724-t40055, 332 frames, `over1` set). The sim stepped
   on, so from there every timer was one tick ahead per held frame. `trace.inputs.HeldFrames`: run_diff holds the
   sim on those frames, and the derived input stamps subtract the held frames up to their tick. swan_lake: the
   income timer difference at t39724 is gone; lives match to round 31.
2. Banana pulls (class a, cash): a pull made and ended at its HUD sample in one frame got a second HoverCollect at
   the same point, which claimed a second banana in the same tick (bottomless_pit 014307 t10200: the game collects
   one at 10200 and the next at 10201). The pull-end sample is now skipped when it repeats the frame's latest
   sample (it is kept after a ray sample: sprinkler 042118 t7598). Cash +60 transients went from 3 of 7 traces at
   the first divergence to the residual cases of open issue 1.
3. Shred MultiLayerDamage (class c, both engines): `status._add_multilayer` / `fs_status.cpp add_multilayer` made a
   permanent MultiLayerDamage on every shredded Ceramic layer; the game's `CShredBloon::Process` @0x1001be28a adds
   `CMultiLayerDamageEffect(false, 0, true)` whose Apply (@0x1001e92aa) expires it at once (health >= 0 before the
   damage); `CBloon::Process` @0x100173012 erases it on the next walk. Now remaining 0, not permanent. in_ruins
   014836 t27465: one frame with MultiLayerDamage, as the game (before: on every shredded Ceramic for its life, in
   in_ruins and swan_lake).
4. Replay config: `trace.dataset.replay_config` (hand_aim off, `recorded_opponent_rounds` on a host client, as
   `trace.diff`'s command line) for `dataset.replay`, `match_reading`'s sim view and the gate; before it the
   host client's `OpponentRoundComplete` inputs were refused ("needs a host client").

## Open (not fixed in the time box)

1. Banana pulls, the remaining cases (a): a banana claimed in its first frame while the cursor moves (bottomless_pit
   t12253: the first step is 17.5 px, not a full 10 px step, so no ray sample; the sim's pull ends at the sample at
   once); sprinkler t12676 (417 frames) and farmyard t12289 not read.
2. Wizard projectile launch direction (c): a MonkeyApprentice 2-1 bolt differs by 1e-5 relative from its launch
   (mine 035532 t12829: 2.6e-4 px and growing 1e-5 a tick); also in_ruins t13210 and swan_lake t26814. In mine it is
   followed by a different target (t15325) and a Blue popped only in the real game (t15449): the smallest fork is
   `tools/dense_hits.py <mine trace> 0 12820 30`.
3. in_ruins t38409 r28: a Pink popped in the sim only (not read).
4. swan_lake t39723: every tower RNG differs in the frame before the hold (a reseed at another tick; not read).
5. frozen_river 153445 t6377: an Engineer sentry projectile (not read).
6. park 163103 t11450 r10: White / Zebra order with a BloonSpeedBoostEffect on the sim's White (not read).
7. cards 185204: the opponent's Knock Out power on our field is refused (`power_invalid_target`, ticks 2459, 8443);
   mine 035532 t34040 Monkey Glue refused the same way.
8. The sim's match does not end when the opponent's mirror lives reach 0 (the real game sets `over2`); the gate stops
   at the real game over.
