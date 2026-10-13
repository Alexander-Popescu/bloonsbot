# Battle Powers: Bloons TD Battles (multiplatform 6.24), Assault, Boosts Only

Scope: the bot's loadout is forced to Tower Boost, Bloon Boost and Red Hot Spikes in **Assault** mode in the **Boosts Only** arena (no energy cost, global cooldown 0). The other powers and the ClassicRules rules below are kept for reference (ClassicRules; not our scope).
All file paths are relative to `game_data/Assets/JSON/`. Game data wins over the wiki; discrepancies are flagged.
The wiki cross-check used bloonswiki.com (`Template:BTDB power nav`, the per-power pages, `Power`, `Bloons TD Battles (multiplatform)`), fetched 2026-10-09.

Per-category detail (stats, exact effect values, stacking, counter-play):
- [powers/tower.md](powers/tower.md): Tower Powers (13 + banned Mega Boost)
- [powers/bloon.md](powers/bloon.md): Bloon Powers (13 + banned Mega Boost)
- [powers/economy.md](powers/economy.md): Eco Powers (13)
- [powers/sabotage.md](powers/sabotage.md): Sabotage Powers (13)
- [powers/track.md](powers/track.md): Track Powers (13)

---

## 1. Inventory of `PowerDefinitions/` (79 files = 78 `.power` + `CacheList.json`)

| Group | Count | Usable in ClassicRules (not our scope; Boosts Only forces Tower Boost, Bloon Boost, Red Hot Spikes)? |
|---|---|---|
| Tower (`Category: Tower`) | 13 + `TowerPower_MegaBoost` | 13 yes. MegaBoost **no** (banned) |
| Bloon (`Category: Bloon`) | 13 + `BloonPower_MegaBoost` | 13 yes. MegaBoost **no** (banned) |
| Economy (`Category: Economy`) | 13 | yes |
| Sabotage (`Category: Sabotage`) | 13 | yes |
| Track (`Category: Track`) | 13 | yes |
| Card (`Category: Card`): Bounty, ChainLightning, CleansingBomb, Juggerlanche, Kidnap, MonkeyChill, OrbitalStrike, Purge, Tax, TestPower | 10 | **no**, Card Battle only / test (see section 8) |
| `BLANK` (no category, icon `no_powers`) | 1 | placeholder for an empty slot, ignore |

Each regular category is one tier-1 base power plus three 4-step unlock paths (tiers 2–5). This structure comes from `RequiresUnlocked` in the `.power` files and matches the wiki.

## 2. Effective rules for Assault + ClassicRules (ClassicRules; not our scope. In Boosts Only: `PowerEnergyCost` 0, `PowerGlobalCooldown` 0, `ForcedPowers` = Tower Boost, Bloon Boost, Red Hot Spikes, from `BoostsOnly.mode`)

How rules are layered: `Default/Default.mode` is the base, then `Modes/Assault.mode`, then the ruleset `RuleSets/ClassicRules.ruleset` (`"rules": ["ClassicRules"]`), which points at `Modes/ClassicRules.mode`.
ClassicRules.mode only contains LobbyRules (map skip, randomise, lottery). Assault.mode only adds cash and limit values. So **every power parameter except the three `*Limit` keys comes from `Default.mode`.**
The layering order is inferred from file structure; the engine is not visible.

| Key | Value | Source | Meaning / status |
|---|---|---|---|
| `PowerEnergyCost` | 1 | Default.mode Rules | Battle Energy cost. Most likely 1 per activation (ClassicRules UI: "Spend energy to gain boosts!"). Per-use vs per-match is **UNKNOWN**. FreePowerups/Tournament/Sandbox/Training/MegaBoosts/Powerup modes set it to 0. |
| `PowerCooldownMultiplier` | 0.5555555556 | Default.mode Rules | Probably scales every power's cooldown. Evidence: `Modes/Powerup.mode` sets it to 0, and its ruleset text says boosts "have no cooldown". If so, effective cooldown = `MaxCooldown` x 0.5556, e.g. 30 s → 16.67 s. **Unverified.** The wiki lists raw `MaxCooldown` (30 s). |
| `PowerGlobalCooldown` | 4.0 | Default.mode Rules | Inferred: after any power is used, all your powers are locked for 4 s. BoostsOnly and Sandbox set it to 0. **Unverified.** |
| `MaximumPowers` | 3 | Default.mode LobbyRules | 3 power slots. The wiki adds "cannot choose more than one Power from a single category"; that rule is not visible in JSON. In-game hotkeys **5 / 6 / 7** = power slots 1/2/3 (wiki). |
| `BannedPowers` | `TowerPower_MegaBoost`, `BloonPower_MegaBoost` | Default.mode LobbyRules | not overridden by Assault/ClassicRules |
| `ForcedPowers` | none | - | (BoostsOnly forces Tower Boost / Bloon Boost / Red Hot Spikes; MegaBoosts forces the two Mega Boosts) |
| `DisablePowers` | absent (false) | - | `Modes/ClassicNoPowers.mode` ("OLD SCHOOL") sets true |
| `TowerBoostLimit` / `BloonBoostLimit` / `RedHotSpikesLimit` | 3 / 3 / 5 | Modes/Assault.mode Rules (also Practice.mode; Defense.mode uses 3/0/5) | **UNKNOWN semantics.** Possibly a legacy cap from the pre-Powers boost system. Per-power `Count` already gives 3 uses for Tower Boost / Bloon Boost / Red Hot Spikes, so the 5 does not match. |
| `CanSendBloons` | true | Default.mode | bloon powers are meaningful |
| `BloonSpawnSendToSelf` | false | Default.mode | bloon-power effects land only on the opponent |
| `GiveCashTimer` / `GiveCashAmount` | 6.0 s / 250 (Assault) | Default.mode / Assault.mode | income tick (relevant to eco and eco-sabotage timing) |

Mode/ruleset bans elsewhere, which do **not** apply to us: Defense bans `EconomyPower_CopyEco`; SuddenDeath bans `EconomyPower_SaltedWounds` and `TrackPower_Shield`; CardBattle bans `BloonPower_CamoRegrowEfficiency` and `EconomyPower_BudgetBloons`.

## 3. Per-power fields (what each `.power` key means)

| Key | Meaning (inferred from data + wiki) |
|---|---|
| `TypeName` | internal ID |
| `Category` | Tower / Bloon / Economy / Sabotage / Track / Card |
| `Count` | uses per match (1–15 in data). There is no per-match energy pool in the JSON. |
| `MaxCooldown` | base cooldown in seconds; this is what the wiki shows as "cooldown" |
| `MinCooldown` | floor the cooldown can be reduced to by COBRA upgrades. Monkey Stim: Tower −5 s, "min 15"; Finish Him!: Bloon −10 s, "min 10". Source: `TowerDefinitions/CobraMonkey.tower` UpgradeDescriptions and `UpgradeDefinitions/CobraMonkey.upgrades` (`BoostReducer`). |
| `UnlockCost` | Powers XP needed to unlock: 0/absent (tier 1), 500 (T2), 2500 (T3), 5000 (T4), 7500 (T5). The wiki "Power" page has the same table. |
| `RequiresUnlocked` | prerequisite power (previous tier on the same path) |
| `PlacementMode` | `InstantUse` (click/hotkey), `Tower` (drag onto map like a tower), `TargetTower` (pick an opponent tower: Knock Out) |
| `TargetingSide` | `Self` / `Opponent`: which player's side is affected |
| `TowerType` / `Weapon` | agent tower and weapon that implement the effect |
| `HasInitialCooldown` | only present on `TrackPower_Shield` (= false). This suggests the default is true, i.e. powers start a match on cooldown. **UNKNOWN**. |
| `PlacementPosition` | only Spike Storm, [120, 160] (spawn origin) |

## 4. Cost, obtaining and consumption

| Aspect | Finding | Source |
|---|---|---|
| In-match cash cost | **None** for Tower/Bloon/Eco/Sabotage powers. Track "towers" have `BaseCost: 1`; whether $1 is charged is **UNKNOWN**. | `.power` files have no cash field; `TowerDefinitions/TrackPower_*.tower` |
| Battle Energy | `PowerEnergyCost: 1` in ClassicRules (ClassicRules; not our scope; 0 in Boosts Only and in Free Powerups rulesets). The energy regen rate and cap are **not in JSON**: **UNKNOWN**, probably server or binary side. | Default.mode, FreePowerups.mode, RuleSets/*.ruleset UI text |
| Energy purchases | "Free Energy" (watch ad), Small/Large/Tasty/Powerful Energy Potion IAPs ($1.99–$19.99), "Power Cell" IAP: "Triples energy regeneration" (purchase limit 1). Battles Master/Champion packs carry the ENERGY tag. The energy amounts are not in JSON (**UNKNOWN**). | `premium_items.json` |
| Unlocking | Spend Powers XP per `UnlockCost`, following the `RequiresUnlocked` chain. Wiki: each category has its own XP pool, and Universal XP can unlock any power. XP is earned by finishing games. | PowerDefinitions; wiki "Power" |
| XP IAPs | "XP Multiplier" x3 for 5/15/50 wins, x10 for 5 wins ("Earn x3 Powers and Universal XP…"). Hidden "XP Converter" products `Powers_Xp_Convert_500…6000`; what they convert is **UNKNOWN**. | `premium_items.json` |
| Inventory | Powers are **not** consumable inventory items in this version. Once unlocked they are reusable every match, limited only by `Count` uses per match and energy per use. `Default.mode` `Setup.Inventory` is empty. "OneUseTower" inventory items (Monkey Farmer, Robo Farmer) are towers, not powers. | Default.mode; premium_items.json |
| Loadout | Choose up to 3 (`MaximumPowers`), max one per category (wiki). The bot input should be `available_powers: set[TypeName]`, filtered by bans and the one-per-category rule. | Default.mode; wiki |

## 5. Unlock / upgrade chains

These are *unlock* chains, not in-match upgrades. Each power is separate and you equip one per category. The XP cost of each step is in brackets.

| Category | Base (T1) | Path 1 (T2 → T5) | Path 2 | Path 3 |
|---|---|---|---|---|
| Tower | Tower Boost | Range Boost [500] → Camo Shred [2500] → Pop Boost [5000] → Damage Boost [7500] | Improved Towers Boost → Long Tower Boost → Intense Tower Boost → Empowered Towers | Big Bloon Beatdown → Big Bloon Buster → Big Bloon Slow → Bloon Snipe |
| Bloon | Bloon Boost | Crowded Bloons → Jam Packed → Upgrade Bloons → Camo Regrow Efficiency | Improved Bloon Boost → Quick Shot → Long Bloon Boost → Super Bloon Boost | MOAB Boost → Beefy MOABs → Turbo MOABs → Empowered MOABs |
| Eco | Eco Boost | Salted Wounds → Cash Injection → Rubber to Gold → Budget Bloons | Copy Eco → Improved Eco Boost → Eco Amplifier → Super Eco Boost | Better Soil → Fertile Soil → Genetically Enhanced Crops → Dual Eco Boost |
| Sabotage | Slow | Long Slow → Extra Slow → Tower Blindness → Cripple | Sell Freeze → Eco Nerf → Eco Choke → Price Gouge | Deactivated Abilities → Knock Out → Team Tower Stun → Power Lock |
| Track | Red Hot Spikes | Better Bundles → Even Better Bundles → Best Bundles → Spike Storm | Monkey Glue → Lots of Glue → Monkey Acid → Glue Storm | Exploding Mega Pineapples → Lightning Bolts → Juggerlanche → Shield |

Path numbers follow the wiki navbox. Display names come from the wiki because the game JSON has no display-name strings for powers. Internal names are in the category files.
The "Boost → ImprovedBoost → … → MegaBoost" idea from the task brief does **not** hold: Mega Boosts are not part of any chain (no `RequiresUnlocked`, no `UnlockCost`) and exist only for the Mega Boosts ruleset.

## 6. Quick reference: all 65 usable powers

Uses = `Count`. CD = `MaxCooldown` in seconds; × `PowerCooldownMultiplier` 0.5556 if it applies. Dur = effect duration in seconds. Values are from the weapon files; full detail is in the category files.

| Internal name | Uses | CD | Dur | Core effect |
|---|---|---|---|---|
| TowerPower_Boost | 3 | 30 | 12 | own towers attack x1.8 |
| TowerPower_RangeBoost | 3 | 30 | 20 | x1.5 attack rate, x1.6 range |
| TowerPower_CamoShred | 3 | 30 | 20 | x1.2 rate, camo detection, +1 dmg and layer-soak vs camo |
| TowerPower_PopBoost | 3 | 30 | 20 | x1.2 rate, x2 pierce |
| TowerPower_DamageBoost | 3 | 30 | 13 | x1.2 rate, +1 damage, multi-layer pops on non-MOAB |
| TowerPower_ImprovedBoost | 3 | 30 | 10 | x2.0 rate |
| TowerPower_LongBoost | 3 | 30 | 20 | x1.6 rate |
| TowerPower_IntenseBoost | 3 | 30 | 9 | x2.1 rate |
| TowerPower_Empowered | 3 | 30 | 16 | x1.85 rate, x1.2 range |
| TowerPower_BigBloonBeatdown | 4 | 30 | 22 | x2 damage to MOAB-class |
| TowerPower_BigBloonBuster | 3 | 30 | 18 | x3 damage to MOAB-class |
| TowerPower_BigBloonSlow | 3 | 30 | 15 | MOAB-class speed x0.25 (desc says -60%) |
| TowerPower_Snipe | 5 | 10 | instant | kill the strongest bloon on own side |
| BloonPower_Boost | 3 | 30 | 12 | sent bloons +20% speed |
| BloonPower_CrowdedBloons | 3 | 20 | 15 | send spawn interval x0.667 |
| BloonPower_JamPacked | 2 | 20 | 12 (desc 10) | spawn interval x0.5, +15% speed |
| BloonPower_UpgradeBloons | 3 | 20 | 20 / 15 bloons | next 15 Red–Zebra sends +1 rank (max Rainbow) |
| BloonPower_CamoRegrowEfficiency | 3 | 20 | 15 | camo/regrow send cost x0.6 |
| BloonPower_ImprovedBoost | 3 | 30 | 12 | +40% speed |
| BloonPower_QuickShot | 3 | 30 | 20 / 8 bloons | next 8 non-MOAB sends +100% speed |
| BloonPower_LongBoost | 3 | 30 | 20 | +25% speed |
| BloonPower_SuperBoost | 3 | 30 | 10 | +50% speed |
| BloonPower_MoabBoost | 3 | 30 | 15 | MOAB-class sends +50% speed |
| BloonPower_BeefyMoabs | 3 | 30 | 20 | MOAB-class sends +50% HP |
| BloonPower_TurboMoabs | 3 | 30 | 20 / 2 bloons | next 2 MOAB-class sends +75% speed |
| BloonPower_EmpoweredMoabs | 3 | 30 | 15 | MOAB-class sends +35% HP and speed |
| EconomyPower_EcoBoost | 3 | 30 | permanent | income += 4 × round |
| EconomyPower_SaltedWounds | 3 | 30 | 25 | +10 income per opponent life lost (cap +100) |
| EconomyPower_CashInjection | 5 | 15 | instant | cash += 50 × round (cap $1000) |
| EconomyPower_RubberToGold | 3 | 30 | 15 | +$3 per pop |
| EconomyPower_BudgetBloons | 2 | 30 | 15 | sends cost x0.5, negative eco x0.5 |
| EconomyPower_CopyEco | 2 | 30 | permanent | income := min(opp income, 550), never reduces |
| EconomyPower_ImprovedEcoBoost | 3 | 30 | permanent | income += 5 × round |
| EconomyPower_EcoAmplifier | 3 | 30 | next payout | next income payout x2 |
| EconomyPower_SuperEcoBoost | 3 | 30 | permanent | income += 6 × round |
| EconomyPower_BetterSoil | 3 | 30 | 3 rounds | farms x1.3 |
| EconomyPower_FertileSoil | 3 | 30 | 2 rounds | farms x1.4 |
| EconomyPower_GeneticallyEnhancedCrops | 1 | 30 | instant | farms produce 2 rounds' worth now |
| EconomyPower_DualEcoBoost | 3 | 30 | 3 rounds / perm. | farms x1.25 and income += 3 × round |
| SabotagePower_Slow | 3 | 30 | 8 | opp towers attack x0.85 |
| SabotagePower_LongSlow | 3 | 30 | 12 | x0.85 |
| SabotagePower_ExtraSlow | 3 | 30 | 8 | x0.75 |
| SabotagePower_TowerBlindness | 3 | 30 | 12 | opp range x0.4 |
| SabotagePower_Cripple | 3 | 30 | 8 | opp rate/range/pierce x0.75 |
| SabotagePower_SellFreeze | 3 | 30 | 12 | opp cannot sell |
| SabotagePower_EcoNerf | 2 | 30 | 12 | opp cash x0.5 (all sources) |
| SabotagePower_EcoChoke | 3 | 20 | 5.5 | opp cash x0 except sell/power sources |
| SabotagePower_PriceGouge | 3 | 30 | 15 | opp tower/upgrade cost x1.5 |
| SabotagePower_DeactivatedAbilities | 3 | 30 | 15 | opp cannot use abilities |
| SabotagePower_KnockOut | 3 | 30 | 8 | one chosen opp tower disabled |
| SabotagePower_TeamTowerStun | 2 | 30 | 1.7–1.8 | all opp towers disabled |
| SabotagePower_PowerLock | 3 | 30 | 10 | opp cannot activate powers |
| TrackPower_RedHotSpikes | 3 | 0 | until used | 20-pierce spike pile on path |
| TrackPower_BetterBundles | 3 | 0 | until used | 30 pierce |
| TrackPower_EvenBetterBundles | 3 | 0 | until used | 40 pierce |
| TrackPower_BestBundles | 3 | 0 | until used | 50 pierce |
| TrackPower_SpikeStorm | 2 | 30 | 7.5 | 200 x 3-pierce piles over the whole track |
| TrackPower_MonkeyGlue | 3 | 0 | until used | 40-pierce glue blob (50% slow, DoT) |
| TrackPower_LotsOfGlue | 2 | 0 | until used | 80-pierce glue blob |
| TrackPower_MonkeyAcid | 3 | 0 | until used | 35-pierce acid (fast DoT) |
| TrackPower_GlueStorm | 2 | 20 | 3 (glue 22.86) | glue all non-MOAB on own side |
| TrackPower_ExplodingMegaPineapples | 15 | 0 | 1 s fuse | 2 dmg to 40 bloons, r = 100, anywhere |
| TrackPower_LightningBolts | 3 | 4 | 7 | 14 chain bolts, 4 targets, 2 dmg |
| TrackPower_Juggerlanche | 2 | 8 | ~0.5 | 15 juggernauts sweep the screen |
| TrackPower_Shield | 1 | 30 | until broken | 200-RBE shield at each exit |

## 7. Stacking and interaction rules (summary)

Established from data:
- **One power per category, 3 slots.** No two powers of the same category can be active on one player at the same time. The one-per-category rule is from the wiki.
- **Tower buffs and debuffs only affect towers that exist at activation** (`ModifyNewlySpawnedTowers: false`). Exceptions: farm eco powers and Price Gouge (`true`), and status effects applied to *bloons* (Camo Shred damage, Big Bloon powers, glue), which affect newly spawned bloons (`ApplyOnSpawn: true`).
- **Bloon powers only modify sends made during their window** (`ApplyBloonSpawnModifier`, `Affects: PlayerSent`), optionally limited to N bloons (`Persists`).
- Upgrading a buffed tower keeps the buff (`TerminateOnUserUpgrade: false`).
- Farm buffs: `Stackable: false`.
- Price Gouge: `ReplacesPriorityLevel: true` at priority 8.
- Power Lock blocks activation but not powers that are already running (wiki).

**UNKNOWN** (needs in-game or Sandbox measurement): how the attacker's own boost and the opponent's Slow/Cripple combine on the same tower (both `PriorityLevel: 1`); whether re-activating a power while its own effect is still active refreshes or stacks it; whether `ModifyMovingTowers: false` excludes aircraft (Heli Pilot, Monkey Ace, etc.) from boosts and slows.

## 8. Powers to ignore

| TypeName | Why |
|---|---|
| `BLANK` | Empty-slot placeholder (no category, no weapon, icon `no_powers`). |
| `TowerPower_MegaBoost`, `BloonPower_MegaBoost` | Banned in `Default.mode` `BannedPowers`; only forced in `Modes/MegaBoosts.mode`. Their weapons are visual only; behaviour comes from the mode flags `TowerBoostUpgradePath: -2` / `TowerBoostIgnoreDefaultBehaviour`. |
| `Bounty`, `ChainLightning`, `Juggerlanche` (card), `Kidnap`, `MonkeyChill`, `Purge`, `Tax` | `Category: Card`. Power Cards for Card Battle only (`BattleCardDefinitions/85.json`–`91.json`, cash `Cost` 750–1500, unlocked by 100 Card Battle wins, `CardSet: Power`). Weapons are in `WeaponDefinitions/Power/`. Not available in Assault. |
| `OrbitalStrike`, `CleansingBomb`, `TestPower` | `Category: Card` with no BattleCard definition referencing them. `TestPower` reuses `OrbitalStrike.weapon`. Treat as unused/test. |

(Not powers, but power-adjacent: the COBRA tower's Monkey Stim / Finish Him! reduce power cooldowns. Monkey Village "Energy Beacon" reduces *ability* cooldowns, not power cooldowns; wiki "Nearby ability cooldowns reduced by 30%". The word "energy" there is unrelated to Battle Energy.)

## 9. Detecting opponent powers (screen/audio cues from weapon files)

Every power weapon plays a full-screen banner whose sprite identifies the category:

| Category | Banner sprite | Other visuals |
|---|---|---|
| Tower | `TowerBoostAbility.json` | `tower_boost_effect.json` under each buffed tower (scale 0.675) |
| Bloon | `BloonBoostAbility.json` | `bloon_boost_status.json` particles on sent bloons; `{type}_trail.json` (MOAB Boost / Turbo / Empowered MOABs); `armour_overlay_{type}.json` (Beefy / Empowered MOABs) |
| Eco | `EcoBoostAbility.json` (20 s) | `tower_boost_effect.json` under farms (soil powers) |
| Sabotage | `SabotageBoostAbility.json` | `sabotage_boost_effect.json` under debuffed towers; `sabotage_map_edge_glow.json` on the victim's map edge (UI and eco sabotage) |
| Track | `TrackBoostAbility.json` (Spike Storm, Glue Storm, Juggerlanche, Shield) | the placed objects themselves (`HotTacks.json`, `glue_splat*`, `PineappleCountdown/Armed`, `lightning_rod.json`, `shield.json`) |

Each weapon also names a specific audio cue, e.g. `TOWER_BOOST`, `BLOON_BOOST`, `POWERS_SABOTAGE_POWERLOCK`, `POWERS_TRACK_SHIELD_PLACE`. All eco powers reuse `POWERS_BLOON_BEEFY_MOAB`.
Banners use `PositionLeft`/`PositionRight` and `FlipLeft`/`FlipRight`, so the side a banner appears on probably tells you which player cast it (**UNVERIFIED**).
Whether the opponent's loadout is shown before or during the match is **UNKNOWN**. The bot should track opponent uses and cooldowns from observed activations (`Count` and `MaxCooldown` from the tables).

## 10. Summary
- 65 usable powers (5 categories × 13). Assault + ClassicRules (ClassicRules; not our scope; Boosts Only has 0 energy and 0 global cooldown) uses Default.mode power rules: 3 slots (one per category per wiki), 1 Battle Energy per use (probable), cooldown multiplier 0.5556 (probably applied, unverified), 4 s global cooldown (inferred). Only the two Mega Boosts are banned.
- Uses per match are 1–15 (`Count`). Raw cooldowns are 0–30 s; COBRA can lower Tower/Bloon cooldowns to `MinCooldown`.
- Unlocks cost Powers XP: 500 / 2500 / 5000 / 7500 for tiers 2–5, along fixed chains. There is no cash cost and no consumable inventory.
- Key mechanics for the bot: tower buffs and debuffs ignore towers placed afterwards; bloon powers only touch sends made inside their window; Power Lock denies responses; Bloon Snipe deletes the strongest bloon; Shield eats 200 RBE per exit; Salted Wounds punishes leaks.
- Data/description discrepancies: Big Bloon Slow (x0.25 vs "60% slower"), Jam Packed (12 s vs 10 s), Exploding Mega Pineapples fuse (1 s vs "3 seconds" in the tower description), Team Tower Stun (1.8 vs 1.7 s), Spike Storm MOAB damage (+2 data vs "+3" wiki), Cash Injection $1000 cap (data only), Rubber to Gold $50k cap (description only).

## 11. Open questions (UNKNOWN; resolve in Sandbox/Training before relying on them)
1. Is `PowerCooldownMultiplier` 0.5556 applied in ClassicRules, i.e. is the real Tower Boost cooldown 16.67 s or 30 s? And how does it combine with `MinCooldown` and the COBRA reducers?
2. `PowerGlobalCooldown` 4.0: confirm it is a shared lockout after any activation.
3. `PowerEnergyCost` 1: per activation or per match? What are the Battle Energy cap and regen rate (and the Power Cell x3)? Does running out block power use mid-match?
4. Do powers start a match on cooldown (`HasInitialCooldown` default)? Only Shield sets it, to false.
5. What do `TowerBoostLimit` 3 / `BloonBoostLimit` 3 / `RedHotSpikesLimit` 5 (Assault.mode) actually limit?
6. What does `LimitedAmount` on the track-power tower definitions mean (cap on simultaneous objects)? Is the $1 `BaseCost` charged?
7. Stacking: own boost vs opponent Slow/Cripple on the same tower (multiply or override)? Re-casting a still-active power?
8. Does `ModifyMovingTowers: false` exclude aircraft, Heli Pilot, etc. from boosts and debuffs?
9. Big Bloon Slow: real slow factor (data `SpeedScale` 0.25 vs description 60%).
10. Do Red Hot Spikes/Bundles expire (`RemoveAfterRoundStart: 2`) and do glue blobs expire (70 s with `HasLimitedDuration: false`)?
11. Shield vs a single bloon above 200 RBE: is the bloon damaged by 200 RBE, or destroyed outright?
12. Juggerlanche "Juggernaut" damage type and Spike Storm "MOABMauler" damage type: exact bonus damage.
13. Budget Bloons "negative eco penalty": which sends reduce income?
14. Is the opponent's power loadout visible, and which side do banners appear on for each player?
15. Display names are not in game JSON; they come from the wiki. Confirm the in-game UI strings if the bot uses OCR.
