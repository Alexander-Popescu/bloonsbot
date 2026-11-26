# Replay cases: seats whose lives leave the record's

## Rounds 6-10

Source: `tools/validity_seats.py --run` on the 35 pool records (6 parts, `game_data/league/smoke/vs_{0..5}.json`,
worktree `ida-frame` at `9db4628c`), `--table` of the six files, then `--rush MID SEAT T0 T1 --towers` per seat
(logs `game_data/bg/*.log`). "first" = the first lasting difference (tick, round, sim − record).

Band table (this code): band 6-10: seats 70, median 5.5, worst 52, seats with a lasting difference 60; band 11-15:
seats 62, median 6.0, worst 73, with a difference 54. No engine change was made in this pass, so there is no after
column.

Seats whose first lasting difference is in rounds 6-10, by their largest round-end difference in rounds 6-10
(DUDOPGU/1 excluded; its first difference is in round 3 anyway):

| seat | map | first | rounds 6-10 round ends | defender towers |
|---|---|---|---|---|
| DUEFRCU/0 | snowy_castle | t11025 r8 −1 | 8:−1 9:−27 10:−27 | CobraMonkey, MonkeyBuccaneer |
| DUDOLAO/0 | shapes | t6968 r6 +3 | 6:+4 7:−9 8:−6 9:−10 10:−17 | BananaFarm, HeliPilot, MonkeyFarmer |
| DUEKHHY/1 | hydro_dam | t8345 r7 +1 | 7..10: +16 | Bloonchipper, MonkeyBuccaneer ×2 |
| DUDOXOR/0 | supermonkey | t7155 r6 +4 | 6:−11 7..10: −8 | BananaFarm, HeliPilot, MonkeyFarmer |
| DUEKWXS/1 | sprinkler | t8438 r7 +3 | 7..10: +11 | MonkeyEngineer |

Next in line: DUEKAPK/0 (MonkeySub, 8..10: +11), DUDOBVS/0 (HeliPilot, 6:−6 7..10: −10), DUEKUCB/1 (Buccaneer,
6:−10), DUEKFFT/1 (Engineer, 8..10: −9), DUDOHXT/0 (Tack, 7:−8). HeliPilot is the only damage tower of DUDOLAO/0,
DUDOXOR/0 and DUDOBVS/0.

### DUEKHHY/1 (hydro_dam), ticks 8200-9400: the sim pops what the game leaked
- Bloons: the round's Reds / Greens and the opponent's Black sends (33, gaps 36 / 36 / 72); opponent powers
  BloonPower_QuickShot at 8246 and SabotagePower_KnockOut at 8518 on (255.3, 163.64), which is Buccaneer 40 at
  field (15.3, 163.6). The sim has a defender tower not functionally enabled from 8526 to 9004 (479 ticks).
- Towers (end of window): Bloonchipper 1482 (89.2, 121.0) 0/0 Strong: 84 shots, 82 pops; Buccaneer 40 (15.3, 163.6)
  1/0 Close: 56 shots, 264 pops; Buccaneer 4442 (59.8, 192.8) 1/0 First: 43 shots, 141 pops.
- Lives: the record loses 24 while Buccaneer 40 is knocked out (8765 −4, 8771 −4, 8798 −1, 8830 −3, 8877 −4,
  8879 −4, 8926 −3, plus 8345 / 8356 −1 each); the sim loses 9 (8836 Green −3, 8880 Yellow −4, 8914 Blue −2, all
  children of popped Blacks, each aimed at only by Buccaneer 4442: 76 / 48 / 10 ticks).
- Established: the difference is the knock-out window; the record gives no per-tower pops, so which of the two
  remaining towers does less in the game is not known. Not pinned (QuickShot's effect on the sends and the
  knock-out duration / target are the two candidates; neither was read in the binary).

### DUDOXOR/0 (supermonkey), ticks 6900-7750: the sim leaks what the game popped
- Bloons: Black sends (19, gaps 72 / 36 / 36) and the round; the opponent's Lightning Bolts at 7708.
- Towers: HeliPilot 189 (72.1, 146.2) 0/0, pad mode Any; its HeliPilotAircraft 190 (end position (152.4, 231.5)),
  mode First: 54 shots, 193 pops. Farms and a Monkey Farmer.
- Lives: record lost 41 in the window (first steps 7155 −4, 7160 −4, then from 7424), sim 55 (from 7263: 19 leaks,
  all children: Red 4, Blue 3, Yellow 5, Green 5, Pink 2). The leaked bloons were aimed at by the helicopter for 3-31
  ticks each, some never.
- Binary: `CAircraft::FindTargetFromParentMode` @0x10029de16 gives no target for the pad's mode Any (only First 1,
  Last 2, Close 4, Strong 8). The helicopter's `InitialFlightMode` is FollowPlayer
  (`HeliPilotAircraft.tower`), whose goal is the movement target +0x380 (aircraft.md), i.e. the player's recorded
  movement position. So the helicopter's position in the replay is set by the recorded movement inputs; its firing
  direction is its facing (ForwardFiring, `CWeapon::Fire` 0x10036de4e).
- Not pinned: whether the replay feeds the movement target as the game does, and the generic move / rotation of
  FollowPlayer (`UpdateMotionOffPath` @0x10029f35c, `UpdateRotationToTarget` @0x10029fa6a, not read). The same
  helicopter-only defence is in DUDOLAO/0 and DUDOBVS/0, both with the sim losing more.

### DUEFRCU/0, DUDOLAO/0, DUEKWXS/1
Not examined in this pass (time box).
