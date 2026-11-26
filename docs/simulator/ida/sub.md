# Monkey Sub window DUDOPGU seat 1, ticks 11300-12000 (2026-11-25)

Code: `ida-proj` with `ida-frame` and `rush-cost` merged. Measured with `tools/validity_seats.py --rush DUDOPGU 1
11300 12000` (per-tower lines added in this commit). Map water_hazard, defender seat 1 on the right field.

## The record (seat 1, non-send actions to tick 12000)

| record tower | sim id | placed | position | upgrades (tick, upgrade) | targeting |
|---|---|---|---|---|---|
| 0 | 27 | 788 | (108.74, 72.74) | 2096 Twin Guns, 2702 Barbed Darts, 9410 Airburst Darts → 1/2 | First (no SetTargeting) |
| 1 | 5069 | 9564 | (226.59, 54.39) | 9598 Twin Guns, 10830 Airburst Darts → 0/2 | First |
| 2 | 7618 | 11324 | (75.47, 222.80) | 11485 Barbed Darts, 11703 Twin Guns → 1/1 | First |

Powers of this seat before the window: SabotagePower_EcoChoke (908, 2274, 3606), EconomyPower_SaltedWounds (2956,
4894), TrackPower_LightningBolts (9963). In the window the sender sends YellowGroup1 (5 Yellows) about every 22
ticks from 10906, then Pinks.

## The sim in the window

| tower | shots per weapon slot | projectiles | pops | shot interval |
|---|---|---|---|---|
| 27 MonkeySub 1/2 | slot 0: 14, slot 1: 15 | 116 | 265 | one barrel every 24 ticks, alternating |
| 5069 MonkeySub 0/2 | 15, 15 | 120 | 243 | the same |
| 7618 MonkeySub 1/1 | 12, 4 | 16 | 57 | 47 ticks (1/0) until the Twin Guns buy at 11703, then 24 |

- The fire rate is the Twin Guns sequence (`FiresWeaponsInSequence` true, group [0, 1], CooldownTime 0.38 each):
  one barrel per 0.38 s + the wind-up tick = 24 ticks. A 1/0 Sub (one barrel, CooldownTime 0.76) fires every 47
  ticks. This is the `ida-frame` sequence loop (frame.md §2), not re-read here.
- Pops per shot: 27 ≈ 9.1 and 5069 ≈ 8.1 of a maximum of 10 (dart NumPersists 1, ForcePersists, then MultiFire 3
  Forward fragments of NumPersists 3); 7618 ≈ 3.6 of 4 (Barbed Darts, NumPersists 4, no Airburst).
- Leaks: 10 Yellows leaked whole (4 lives each) plus 10 Blue, 6 Green, 5 Red children: 83 lives. The record lost 26 in
  steps of 1 and 3 (Red and Green sized), so in the game no Yellow leaked whole.
- Every leaking Yellow spent 59 ticks inside the range of each barrel of 27 and of 5069 and 6-126 ticks inside
  7618's. None was the target of any shot. Every shot those barrels fired while a leaking Yellow was in their range
  targeted a bloon further along the same route (Greens, Blues, Reds at distance 680-790 against the Yellow's
  530-770). Those are the "First" picks of `CBaseTower::FindTarget` (frame.md §3). The darts' fragments (Forward,
  3 × pierce 3) did not reach the Yellows behind the target either.

So in the sim the Yellows pass because each Sub is always busy on the bloon nearest its range exit, and the 2.5
shots per second per Sub are spent there. Range, targeting mode, pierce use and fire rate all behave as the code
specifies; the sim reaches ~92 % of the maximum pops per shot.

## Binary

- No Sub-specific code was found: `find Submarine` gives nothing, `find MonkeySub` gives only strings (weapon file
  names, skins, achievement keys). The tower type flag is 0x200000 (frame.md).
- Placement on water (`CanBePlacedInWater`, `CanBePlacedOnLand` false) is a placement test only; no range code that
  reads it was found in this pass.
- Upgrade order: the record bought Twin Guns, Barbed Darts, Airburst Darts in that order. Airburst Darts' `Replace
  NumPersists 1, ForcePersists true` comes after Barbed Darts' `Adjust NumPersists +2`, so the dart has pierce 1. The
  sim resolves the same value (`--tower MonkeySub 1/2`). Whether the game re-applies the upgrade files in path order
  instead of purchase order was not read.

## How a purchase changes the weapons (read 2026-11-25, database `proj2`)

- `CTowerManager::UpgradeTower` @0x10016e70e: location = (path, that path's current level); `CTowerFactory::
  ApplyUpgrade` @0x1000a270a on the live tower, then `IncrementUpgradeLevel`. Nothing is rebuilt from the base
  definition. (`BuildUpgradedTowers` @0x1000a246e builds throw-away towers for every tier pair, path 0 tiers then
  path 1, only to `CWeaponFactory::CacheWeapon` their weapons; the towers are destroyed.)
- `ApplyUpgrade` applies only the bought upgrade: `ApplyTowerUpgrade(s)` (flags +0x78 / +0x79), then
  `ApplyWeaponUpgrade(s)` (+0x7a / +0x7b) with slot filter −1; for an aircraft upgrade (+0x7c) the same on each
  aircraft.
- `ApplyTowerUpgrade` @0x1000a2f08: a `Weapons` entry adds a fresh weapon (`CTowerFactory::AddWeapon` @0x10009fd0e) or
  removes one (empty name: `CWeaponSlot::RemoveWeapon`), then replays on that slot only every owned upgrade's
  WeaponUpgrade entries, path 0 tiers 1..level then path 1 tiers 1..level, with the levels before this purchase
  (the loop after the AddWeapon call; the sim cites it as @0x1000a32cc).
- Task ops: `CWeaponFactory::ApplyTaskUpgrades` @0x1000b04b0: SelectByLocation (1) / SelectByType (2) pick the task;
  Replace (4) and Adjust (8) both call `ReadTask(json, existing task, merge = 1, mode)` on the live task object, in
  the order the ops are listed. A Replace overwrites the current value, an Adjust adds to the current value; there
  is no separate base or per-tick recombination.
- On-hit / on-terminate: `CProjectile::OnCollision` fires only the TasksToProcessOnCollision list; Terminate fires
  TasksToProcessOnTerminate (projectiles.md §1, §3). Airburst sets the dart's collision list [0] (Damage) and the
  terminate list [1, 2] (the MultiFire; index 2 does not exist), so the burst fires once, when the pierce-1 dart
  terminates.
- Sub 27 (Twin Guns 2096, Barbed Darts 2702, Airburst Darts 9410): Barbed `Adjust NumPersists +2` → 4, Airburst
  `Replace NumPersists 1, ForcePersists` → 1. Sub 7618 (Barbed, then Twin Guns): the new slot 1 is replayed with
  Barbed → both slots NumPersists 4.
- Sim: `bloonsim/data/upgrades.py` policy `swap_replay = "binary"` (the default): `_apply_purchase_binary` 750-765
  (one purchase on the current state, counters before it), `_bin_tower_upgrade` 682-747 (fresh weapon, replay path 0
  then path 1 restricted to that slot), `_bin_weapon_upgrade` 636-679; the engine applies a purchase by appending the
  path to `TowerState.upgrade_seq` (`engine/towers.py` 481-500). `--tower MonkeySub` gives pierce 1 for 27's darts
  and 4 for 7618's. No difference; nothing changed.

## Not settled

- The cause of the 57-life gap is not found. What the data rule out in the sim: the range, the targeting mode, the
  fire rate (taken from `ida-frame`) and pierce use per shot. What it does not test: the bloon spacing and speed of
  the sent Yellows against the game (the record has no positions), whether the game's Yellows get hit by other
  shots' fragments, and the dart's homing (`CTargetMovement`, projectiles.md §2: matches the sim).
- No real trace (`.btrace`) of this match exists to compare shots or bloon positions.
- The DUEFRCU seat 1 round-8 window was not looked at.
