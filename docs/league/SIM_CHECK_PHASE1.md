# Simulator check, Phase 1 (Task 1.1, `OPEN_ISSUES` 179), 2026-11-27

Scope: the bot's own late-game towers (Bloonchipper 3/x, 4/x, x/4; Monkey Apprentice 2/2, 2/3, 2/4). Path 0 is the
first number (Chipper: Suckier .. Omni-Shredder; Apprentice: Intense Magic .. Tempest Tornado), path 1 the second
(Chipper: Long Range Suck .. Supa-Vac; Apprentice: Fireball .. Summon Phoenix).

## Result

**Confirmed simulator-vs-live errors: none.** Nothing to fix; no `p1_simfix` task.

How the values reach the simulator: both engines read the tower, upgrade and weapon files of
`game_data/Assets/JSON` at load (`bloonsim/data/locate.py:14`, `data/towers.py`, `data/upgrades.py`); there is no
second table of prices, pierce, damage, cooldowns or durations in the code. A data value therefore cannot differ
from the simulator's. The only values that live in code are the ones the game itself hard-codes in its binary; they
are listed in section 2.

## 1. Values read from the game data (simulator = data by construction)

| item | value | game data file, key |
|---|---|---|
| Chipper 3/x Super Wide Funnel price | 4000 | `TowerDefinitions/Bloonchipper.tower` `UpgradePrices[0][2]` (read by `data/upgrades.py:205 upgrade_price`) |
| Chipper 4/x Omni-Shredder price | 6000 | same, `UpgradePrices[0][3]` |
| Chipper x/3 Triple Barrel, x/4 Supa-Vac price | 1600, 10000 | same, `UpgradePrices[1][2..3]` |
| 3/x weapon | `BloonchipperMoab.weapon`: range 110, cooldown 0.27, fire delay 0.03 | `UpgradeDefinitions/Bloonchipper.upgrades` "Super Wide Funnel" `TowerUpgrade.Weapons."0"` |
| 3/x does not suck ZOMG | `TargetingFilter.Exclude.BloonType ["ZOMG"]` | `WeaponDefinitions/Bloonchipper/BloonchipperMoab.weapon:15`; applied by `engine/targeting.py:329` |
| 3/x sucks MOAB and BFB | no other type excluded; MOAB/BFB have no `ShredBloon` / `BloonChipperSuck` in `StatusImmunity` | same file; `BloonDefinitions/MOAB.bloon:27`, `BFB.bloon:27` |
| 3/x shred on non-MOAB bloons | Amount 3, ShredsMultipleLayers true (weapon file: 2) | upgrades file "Super Wide Funnel" `TaskUpgrade` on tasks [0,0] and [1,0] |
| 4/x weapon | `BloonchipperZomg.weapon`: the same as the Moab weapon without the ZOMG exclusion | `WeaponDefinitions/Bloonchipper/BloonchipperZomg.weapon:10-16` |
| x/4 Supa-Vac | ability cooldown 40.0; 40 pulses 0.2 s apart; range 140; `VacStatus` Duration 8.0; ZOMG excluded | `WeaponDefinitions/Bloonchipper/BloonchipperSupaVac.weapon` |
| Apprentice 2/x Lightning | cooldown 1.6857, fire delay 0.2, NumPersists 4, NumJumps 3, cut-off 240, Plasma 1 | `WeaponDefinitions/MonkeyApprentice/ChainLightning.weapon` |
| Apprentice x/1 Fireball | cooldown 2.1, fire delay 0.2, pierce 1 (ForcePersists), area 72, MaxTargets 30, Explosive 1 | `.../Fireball.weapon` |
| Apprentice x/3 Dragon's Breath | cooldown 0.07, pierce 5, spread 30, life 0.4 s at speed 185 (74 px), Plasma 1 | `.../Dragonbreath.weapon` |
| Apprentice x/4 Summon Phoenix | ability cooldown 60; launches `PhoenixPlane.tower` | `.../SummonPhoenix.weapon` |
| Phoenix plane | lifetime 23.0 s (`Duration`); weapon cooldown 0.042857, pierce 5, life 0.8 s at speed 460, Plasma 1 + MOABMauler 1 per hit | `TowerDefinitions/PhoenixPlane.tower:12` (read at `engine/subtowers.py:116`); `WeaponDefinitions/PhoenixPlane/PhoenixPlane.weapon` |
| Apprentice prices | [200, 1200, 2000, 4200] / [250, 500, 2600, 4000] | `TowerDefinitions/MonkeyApprentice.tower` `UpgradePrices` |

Notes on the data:

- MOABMauler damage is a damage type, not a multiplier: every non-MOAB bloon file lists it in `DamageImmunity`,
  MOAB / BFB / ZOMG do not. A phoenix flame does 2 damage to a MOAB-class bloon and 1 to the rest.
- The phoenix description text says 20 s, the plane's `Duration` is 23.0. The simulator uses 23.0. Not seen in a
  judged game (section 4).

Resolved towers after the upgrade purchases (`tools/tower_audit.py --towers Bloonchipper --combos
3/0,4/0,3/2,4/2,2/4 --no-run` and `--towers MonkeyApprentice --combos 2/2,2/3,2/4 --no-run`, run 2026-11-27): the
Python and C++ engines hold the same weapon files, ranges, cooldowns and store caps for every one of these combos,
and the values are the data's (lengths x 0.625, the engine's unit): Chipper 3/0 cost 5250, `BloonchipperMoab.weapon`,
cooldown 0.2025 (0.27 x Suckier 0.75), shred Amount 3; 4/0 cost 11250, `BloonchipperZomg.weapon`, shred Amount 3
kept; 3/2 cost 6000, DamageRate 0.4, store 12; 2/4 cost 13600, Supa-Vac slot 2 cooldown 40, Vac 8.0 s, range 87.5
(140); Apprentice 2/2 cost 2650, bolt pierce 9, Lightning 4 x 3 jumps, Fireball pierce 1 area 45 (72); 2/3 cost
5250, Dragon's Breath cooldown 0.07 pierce 5; 2/4 cost 9250, Summon Phoenix cooldown 60.

## 2. Values hard-coded in the game binary (simulator vs binary read)

| item | simulator | binary | agree |
|---|---|---|---|
| Shred of a MOAB: 2 layers of 100 damage, rate at least 0.4 s, duration 2 x rate | `engine/status.py:1235-1240`; `cpp/full/fs_status.cpp:541-545` | `CShredBloon::Apply` @0x1001bdda8 (`docs/simulator/ida/bloons.md` §1) | yes |
| Shred of a BFB or ZOMG: 6 layers of 65 damage, rate at least 0.4 s, duration 6 x rate | `engine/status.py:1241-1246`; `fs_status.cpp:546-550` | same | yes |
| Spit-out of a MOAB-class bloon: path distance + 0.75 x the distance it would have moved while shredding | `engine/status.py:1308`; `fs_status.cpp:594` | `CShredBloon::Remove` @0x1001be532 | yes |
| Bloon store capacity 10 (12 Faster Shred, 36 Triple Barrel from data); no grab while a MOAB-class bloon is stored | `unknowns.py:461` | CBloonStore ctor @0x100355791 | yes |
| Supa-Vac hold: full `Duration`; BFB at most 0.5 x, ZOMG at most 0.25 x; pull speed 50 | `engine/status.py:1535-1573` | `CVacStatusEffect::Apply` @0x1001c54f2 | yes (binary read only) |
| Chipper does not turn while Supa-Vac's cooldown timer <= 8.0 | `engine/weapons.py:524-531`; `cpp/full/fs_weapons.cpp:582` | @0x100b10814 | yes (binary read only) |
| Phoenix plane removed when its elapsed time >= `Duration` (23.0 from the data) | `engine/subtowers.py:116-121` | `CBaseTower::Process` (`docs/simulator/engine_semantics.md:1457`) | yes (binary read only) |
| Lightning chain (0.05 s per jump, 0.65 s linger, last unlit bloon in grid order) | `engine/tasks/core.py chain_tasks` | `CChainWeaponTask` @0x1003a1632 (`ida/apprentice.md`) | yes |
| Fireball target list (first 30 in grid order), ForcePersists | `_aoe_rows`, `spawn_projectile` | `CAreaOfEffectTask::FireAt` @0x10039bab0 | yes |
| Dragon's Breath spread draw | `spawn_projectile` | `CProjectile::FireAt` @0x10041a02e | yes |

## 3. Simulator replay against recorded live games, rounds 18 and later

Tool: `tools/exact_own_field.py` (our field only; the opponent's field is a network copy and is not compared).

Already written (`docs/simulator/EXACT_OWN_FIELD_2026-11-26.md`, fifth pass): the ten 2026-11-26 traces reproduce
the lives timeline exactly, 0.000 mean lives difference over 182 rounds. The ones that reach round 18 with these
towers on our field (`reading.md` of each session):

| trace | rounds | our late towers | lives rounds 18+ |
|---|---|---|---|
| arena_20261126c in_ruins | 38 | Chipper 3-1 from r19, 3-2 from r23 (two from r34), 2-3 from r32; Apprentice 2-2 from r20, 3-2 from r23, 2-3 from r30 | equal |
| arena_20261126d swan_lake | 35 | Chipper 3-2 from r27 (two from r34), 3-1, 3-0; Apprentice 2-3 from r23 (four by r32), 4-2; Apprentice 2-4 bought r34 | equal |
| arena_20261126e mine | 26 | Chipper and Apprentice (tiers not read here) | equal |
| arena_20261126f sprinkler | 21 | not read here | equal |

Natural rounds carry MOABs from round 27 and BFBs from round 33 (`GameModeDefinitions/Default/Default.rounds`), so
in_ruins rounds 27-38 and swan_lake rounds 27-35 are a Chipper 3-x shredding MOABs and BFBs next to Dragon's Breath,
Lightning and Fireball on a field with natural MOABs and BFBs, with the lives equal in every frame and no MOAB-class
divergence listed. Not read frame by frame here: that a `ShredBloon` status sat on a MOAB or BFB in those frames
(the scan compares bloon statuses and lists none; a direct read of one such frame would close `OPEN_ISSUES` 179 for
the shred constants).

Run for this task (2026-11-27, main 8c4424af), three sessions not in that document:

| trace | rounds | our late towers | lives timeline | lives rounds 18+ real / sim | divergences on our field |
|---|---|---|---|---|---|
| arena_20261127_net3 supermonkey | 26 | Chipper 2-3 x2, 2-1 x3; Apprentice 3-1 x3, 2-1; a ZOMG sent to us in r23 | reproduced | 135/135 to r24, 116/116 r25-26; the sim's match ends at the same tick (t35814, ZOMG leak) | t31049 an Apprentice bolt y 1e-3 px; t31972 cash +60 for 2 frames (banana pull); t34007 r25 one Chipper grab projectile dead in the sim one frame before the game |
| arena_20261127_net8 leaky_pipes | 28 | Chipper 2-3 from r20, 2-1 x3, 2-2 x2, 3-1 from r27; Apprentice 2-1 x3, 2-2 from r22; natural MOABs r27-28 | reproduced | 132/132 r18-27, 2/2 at the end of r28 (lost 130 / 130); the sim's match ends at the same tick (t39638) | t27632 r22 cash -60 for 72 frames (banana pull); bloon types on the field equal in every frame of every round |
| arena_20261127_net5 shapes | 35 | Chipper 2-2 x3, 2-3 (five by r32), 2-4 from r28; Apprentice 2-2, 3-2 from r23, 4-2 from r25, 2-3 from r28, 2-4 in r35; natural MOABs from r27, lost 104 to a MOAB in r35 | not obtained | not obtained | the run on this trace (227 MB, 50283 ticks) was stopped unfinished after the other two; open |

ZOMG-room recordings (`game_data/traces/replays/*.btdbreplay`, `docs/simulator/REPLAY_2026-11-26.md`): these are
input records of both players without frames; 45 of 65 pass and the first lives difference is in rounds 2-9 for most
of them, with hand-steered towers (Heli, Ace, Dartling) in 47. A late-round lives difference there cannot be tied to
a Chipper or Apprentice value. Not used as evidence either way.

Open observation, not an error in a tower value: net3 t34007, one Bloonchipper grab projectile is dead in the sim
and still flying back in the game for one frame (real at 416.7, 126.6; sim at 518, 192); the lives, the bloons and
the cash of that round are equal. Cause not read.

## 4. Could not verify

| item | why | what would verify it |
|---|---|---|
| net5 (the only trace with a x/4 Chipper and a 2/4 Apprentice on our field, and a MOAB leak) | its replay did not finish inside this task | `tools/exact_own_field.py game_data/live_sessions/arena_20261127_net5`, read rounds 27-35 |
| That a `ShredBloon` sat on a MOAB / BFB in in_ruins or swan_lake rounds 27+ | not read frame by frame | one frame of either trace with a MOAB carrying `ShredBloon` beside the sim's frame |
| Phoenix plane lifetime 23.0 s (data) against the description's 20 s; phoenix damage in a game | the bot has never used an ability live (`act.jsonl` of every session: no ability action); the phoenixes in swan_lake and in_ruins are the opponent's, on the mirror field | one frame trace (sandbox or practice, owner's go) with a 2/4 Apprentice using the ability: frames from the launch to the plane's removal |
| Supa-Vac ability (hold times, 40 s cooldown) in a game | same: bought in net5 (Chipper 2-4 from r28), never used | the same kind of trace with a x/4 Chipper using the ability on a MOAB and a BFB |
| Chipper 4/x Omni-Shredder on a ZOMG (6 x 65 per shred) in a game | no trace has a 4/x Chipper on our field | a trace with a 4/x Chipper and a ZOMG (natural round 43 or a sent one) |
| The opponent's towers against BFBs (net8 forecast, `LIVE_AUDIT_PHASE0.md:99`) | the opponent's field is a network copy; SuperMonkey / Sniper / Spike Factory are not the bot's towers | outside this task |
