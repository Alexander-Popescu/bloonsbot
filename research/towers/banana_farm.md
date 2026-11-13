# Banana Farm (`BananaFarm`) — incl. Monkey Farmer & Robo Farmer

Sources: `TowerDefinitions/BananaFarm.tower`, `UpgradeDefinitions/BananaFarm.upgrades`, `WeaponDefinitions/BananaFarm/*.weapon`, `TowerSpriteUpgradeDefinitions/BananaFarm.json`, `GameModeDefinitions/Default/Default.mode`. Schema, units and glossary: `_schema_group_b.md`. Wiki cross-check: bloonswiki "Banana Farm (Battles)", "Monkey Bank (Battles)", "Valuable Bananas (Battles)", "Long Life Bananas (Battles)", "Banana Research Facility (Battles)" (multiplatform values).

## Summary for the economy model
- **Cost** $1100 to place. Land only, off-path. 39.9×39.9 rectangular footprint (`UseRadiusPlacement` false). Unlocks at rank 16. Never attacks.
- **Banana production (slot 0 `BananaFarm.weapon`):**
  - Fires `MaxShots` pickups per round. Firing is allowed only from round start (`AllowFiringOnlyOnRoundStart`), one per `CooldownTime` = 1 s, each with an extra random delay `WaitTimeRange` [0, 2] s.
  - Each pickup appears at a random point within 120 units (`RandomFire Range 120`, not limited to the path), then drifts outward at 250 units/s with `SpeedDecay` 0.95, clamped on screen.
  - Value per pickup = `MoneyRange` × `MoneyMultiplier` × the mode's `CollectableIncomeMul` (1.0 in Default.mode, 2.0 in `Modes/Bananza.mode`).
  - The pickup **must be collected** (tap/hover; `CollectionRadius` 50 is presumably the pointer catch radius) before `Duration` (15 s, or 25 s with Long Life Bananas). Otherwise it disappears and the cash is lost (description and wiki: bananas "spoil").
- **Per-round banana income** (base values; ×1.5 with Valuable Bananas):

  | Tiers | Pickups/round | $ each | $/round |
  |---|---|---|---|
  | 0 | 2 | 60 | 120 |
  | More Bananas | 3 | 60 | 180 |
  | Banana Plantation | 7 | 60 | 420 |
  | Banana Republic | 15 | 60 | 900 |
  | Banana Research Facility | 6 boxes | 600 | 3600 |

  - Valuable Bananas sets `MoneyMultiplier` to 1.5: $90 per bunch, $900 per box. The wiki agrees ($60→$90, $600→$900).
  - The game allows at most 2 tiers in the other path when one path has 3+, so only x/0–x/2 farms can have Valuable Bananas with Republic/BRF.
- **Monkey Bank (path 2 tier 3) replaces the banana weapon entirely**: slot 0 becomes "", slot 1 `MonkeyBank.weapon`, slot 2 `MonkeyBankIncome.weapon`.
  - Per round: `MaxShots` 45 deposits of $15 (`Bank:true`) = **$675 into the bank balance**, not your wallet.
  - Crosspath: More Bananas +4 → 49 (= $735); Banana Plantation +14 more → 63 (= $945). The wiki confirms 45/49/63.
  - Interest: balance × `InterestMultiplier` (1.1) per round; capacity `MaxMoney` 5000. The wiki says it stops producing at the cap and the balance is withdrawn any time with a "Collect Balance" button.
  - Valuable Bananas does **not** affect the bank: it only targets slot 0, and the wiki's $675 for 0/3 already includes Valuable Bananas.
  - `MonkeyBankIncome.weapon` fires at round end (`FiresOnRoundEnd`) with `IncomeChange` +30. This **raises the player's income** (the eco paid every 6 s, `GiveCashTimer` 6.0) by 30 each round. The wiki confirms "increases the player's income at the end of each round by 30". Whether this is permanent and cumulative per round, like income from bloon sends: INFERRED yes, **UNKNOWN** for sure.
- **Banana Investments Advisory (0/4, 1/4, 2/4):**
  - Deposits +55 → 100/104/118 per round ($1500/$1560/$1770).
  - Capacity +15000 → 20000. Interest +0.1 → ×1.2 per round.
  - IncomeChange replaced with **+80** per round end.
- **Selling:** 80 % of total spent (`SellPriceModifier` 0.8). An unwithdrawn bank balance is **paid on the sale** (sell value + balance; measured on the pro replays 2026-11-12, `docs/simulator/engine_semantics.md` §6.4).
- **Collection helpers:**
  - Monkey Farmer: consumable, `BaseCost` 1. Auto-collects pickups within 100 units, flying at 300 units/s after a 0.5 s delay.
  - Robo Farmer: same, but range 100000 (whole screen) and speed 900.
  - Both: one per game (`CanBePlacedMultipleTimes` false); the description says a Banana Farm is required.
  - Bank deposits are `Bank:true` pickups and go straight into the bank (INFERRED), so farmers are irrelevant for banks.
  - The Bloonchipper has an unused `CollectCollectables` slot (inactive).

## Base stats — `BananaFarm` (TowerDefinitions/BananaFarm.tower)

| Field | Value |
|---|---|
| TypeName | "BananaFarm" |
| Description | "Grows bananas that you can tap to collect for cash." |
| BaseCost | 1100 |
| RankToUnlock | 16 |
| DefaultWeapons | ["BananaFarm.weapon"] |
| TargetingMode | "None" |
| TargetsManually | false |
| TargetIsWeaponOrigin | false |
| CanSpotForTowers | false |
| AircraftList | [] |
| CanTargetCamo | false |
| RotatesToTarget | false |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| UseRadiusPlacement | false |
| PlacementRadius | 20.0 |
| PlacementW | 39.9 |
| PlacementH | 39.9 |

## Weapon files (WeaponDefinitions/BananaFarm/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=2, AllowFiringOnlyOnRoundStart=true<br>RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=15, CollectionRadius=50]}
- `MonkeyBank.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=45, AllowFiringOnlyOnRoundStart=true, MaxMoney=5000, InterestMultiplier=1.1<br>Collectable[$=[15, 15], mult=1, Bank=true]
- `MonkeyBankIncome.weapon` — range 120, interval 1s (cd 1 + delay 0); FiresOnRoundEnd=true<br>IncomeChange[$=[30, 30]]

## Upgrades (UpgradeDefinitions/BananaFarm.upgrades; prices & gateways from TowerDefinitions/BananaFarm.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | More Bananas | 400 | 400 | 75 | 10 | Grows 3 big bunches of bananas. |
| 1 | 2 | Banana Plantation | 1500 | 1900 | 0 | 0 | Grows 7 big bunches each round. |
| 1 | 3 | Banana Republic | 3200 | 5100 | 200 | 40 | Generates 15 big bunches of bananas every round. |
| 1 | 4 | Banana Research Facility | 12500 | 17600 | 500 | 70 | Produces 6 boxes of bananas every round. |
| 2 | 1 | Long Life Bananas | 250 | 250 | 0 | 0 | Bananas last 25 seconds instead of the usual 15. |
| 2 | 2 | Valuable Bananas | 3500 | 3750 | 0 | 0 | Each bunch or box of bananas is worth 50% more cash. |
| 2 | 3 | Monkey Bank | 2800 | 6550 | 0 | 0 | Generates stored cash that earns 10% each round and holds up to $5000. |
| 2 | 4 | Banana Investments Advisory | 5700 | 12250 | 0 | 0 | 20% interest each round instead of 10% and storage for $20,000. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **More Bananas**: `{"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"MaxShots":1}},{"SlotIndex":1,"Adjust":{"MaxShots":4}}]}`
- **Banana Plantation**: `{"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"MaxShots":4}},{"SlotIndex":1,"Adjust":{"MaxShots":14}}]}`
- **Banana Republic**: `{"WeaponUpgrade":{"SlotIndex":0,"Adjust":{"MaxShots":8}}}`
- **Banana Research Facility**: `{"WeaponUpgrade":{"SlotIndex":0,"Replace":{"MaxShots":6},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Collectable"},{"Operation":"Replace","MoneyRange":[600,600],"GraphicName":"banana_box"}]}}`
- **Long Life Bananas**: `{"WeaponUpgrade":{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByType","Type":"Collectable"},{"Operation":"Adjust","Duration":10}]}}`
- **Valuable Bananas**: `{"WeaponUpgrade":{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByType","Type":"Collectable"},{"Operation":"Replace","MoneyMultiplier":1.5}]}}`
- **Monkey Bank**: `{"TowerUpgrade":{"Weapons":{"0":"","1":"MonkeyBank.weapon","2":"MonkeyBankIncome.weapon"}}}`
- **Banana Investments Advisory**: `{"WeaponUpgrades":[{"SlotIndex":1,"Adjust":{"MaxShots":55,"MaxMoney":15000,"InterestMultiplier":0.1}},{"SlotIndex":2,"TaskUpgrade":[{"Operation":"SelectByType","Type":"IncomeChange"},{"Operation":"Replace","MoneyRange":[80,80]}]}]}`

## Income per upgrade combination (generated)

Formulas: banana $/round = MaxShots × MoneyRange × MoneyMultiplier (slot 0 `BananaFarm.weapon`). Bank deposit/round = MaxShots × 15 (slot 1 `MonkeyBank.weapon`, `Bank:true` collectables go into the bank balance, not your cash). "Payback" = total tower cost ÷ cash generated per round (bananas, or bank deposit for x/3+ ignoring interest and the IncomeChange). Bank "rounds to cap" simulates: balance += deposit during the round, then balance ×= InterestMultiplier at round end, capped at MaxMoney, starting from 0 on the round the bank is bought (ORDER ASSUMED, see open questions).

| Combo | Total cost | Bananas or deposits /round | $ each | $/round generated | Banana lifetime (s) | Bank cap | Interest ×/round | IncomeChange at round end | Payback (rounds) | Bank rounds to cap |
|---|---|---|---|---|---|---|---|---|---|---|
| 0/0 | 1100 | 2 bunches/boxes | 60 | **120** | 15 | – | – | – | 9.1667 | – |
| 0/1 | 1350 | 2 bunches/boxes | 60 | **120** | 25 | – | – | – | 11.25 | – |
| 0/2 | 4850 | 2 bunches/boxes | 90 | **180** | 25 | – | – | – | 26.9444 | – |
| 0/3 | 7650 | 45 deposits | 15 | **675** into bank (+interest) | – | 5000 | 1.1 | +30 income | 11.3333 | 6 |
| 0/4 | 13350 | 100 deposits | 15 | **1500** into bank (+interest) | – | 20000 | 1.2 | +80 income | 8.9 | 7 |
| 1/0 | 1500 | 3 bunches/boxes | 60 | **180** | 15 | – | – | – | 8.3333 | – |
| 1/1 | 1750 | 3 bunches/boxes | 60 | **180** | 25 | – | – | – | 9.7222 | – |
| 1/2 | 5250 | 3 bunches/boxes | 90 | **270** | 25 | – | – | – | 19.4444 | – |
| 1/3 | 8050 | 49 deposits | 15 | **735** into bank (+interest) | – | 5000 | 1.1 | +30 income | 10.9524 | 6 |
| 1/4 | 13750 | 104 deposits | 15 | **1560** into bank (+interest) | – | 20000 | 1.2 | +80 income | 8.8141 | 7 |
| 2/0 | 3000 | 7 bunches/boxes | 60 | **420** | 15 | – | – | – | 7.1429 | – |
| 2/1 | 3250 | 7 bunches/boxes | 60 | **420** | 25 | – | – | – | 7.7381 | – |
| 2/2 | 6750 | 7 bunches/boxes | 90 | **630** | 25 | – | – | – | 10.7143 | – |
| 2/3 | 9550 | 63 deposits | 15 | **945** into bank (+interest) | – | 5000 | 1.1 | +30 income | 10.1058 | 5 |
| 2/4 | 15250 | 118 deposits | 15 | **1770** into bank (+interest) | – | 20000 | 1.2 | +80 income | 8.6158 | 6 |
| 3/0 | 6200 | 15 bunches/boxes | 60 | **900** | 15 | – | – | – | 6.8889 | – |
| 3/1 | 6450 | 15 bunches/boxes | 60 | **900** | 25 | – | – | – | 7.1667 | – |
| 3/2 | 9950 | 15 bunches/boxes | 90 | **1350** | 25 | – | – | – | 7.3704 | – |
| 4/0 | 18700 | 6 bunches/boxes | 600 | **3600** | 15 | – | – | – | 5.1944 | – |
| 4/1 | 18950 | 6 bunches/boxes | 600 | **3600** | 25 | – | – | – | 5.2639 | – |
| 4/2 | 22450 | 6 bunches/boxes | 900 | **5400** | 25 | – | – | – | 4.1574 | – |

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/BananaFarm.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 1100 | 880 | 0: `BananaFarm.weapon` (unchanged from file) |  |
| 0/1 | 1350 | 1080 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=2, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=25, CollectionRadius=50]} |  |
| 0/2 | 4850 | 3880 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=2, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1.5, Duration=25, CollectionRadius=50]} |  |
| 0/3 | 7650 | 6120 | 1: `MonkeyBank.weapon` (unchanged from file)<br>2: `MonkeyBankIncome.weapon` (unchanged from file) |  |
| 0/4 | 13350 | 10680 | 1: `MonkeyBank.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=100, AllowFiringOnlyOnRoundStart=true, MaxMoney=20000, InterestMultiplier=1.2; Collectable[$=[15, 15], mult=1, Bank=true]<br>2: `MonkeyBankIncome.weapon` — range 120, interval 1s (cd 1 + delay 0); FiresOnRoundEnd=true; IncomeChange[$=[80, 80]] |  |
| 1/0 | 1500 | 1200 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=3, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=15, CollectionRadius=50]} |  |
| 1/1 | 1750 | 1400 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=3, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=25, CollectionRadius=50]} |  |
| 1/2 | 5250 | 4200 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=3, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1.5, Duration=25, CollectionRadius=50]} |  |
| 1/3 | 8050 | 6440 | 1: `MonkeyBank.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=49, AllowFiringOnlyOnRoundStart=true, MaxMoney=5000, InterestMultiplier=1.1; Collectable[$=[15, 15], mult=1, Bank=true]<br>2: `MonkeyBankIncome.weapon` (unchanged from file) |  |
| 1/4 | 13750 | 11000 | 1: `MonkeyBank.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=104, AllowFiringOnlyOnRoundStart=true, MaxMoney=20000, InterestMultiplier=1.2; Collectable[$=[15, 15], mult=1, Bank=true]<br>2: `MonkeyBankIncome.weapon` — range 120, interval 1s (cd 1 + delay 0); FiresOnRoundEnd=true; IncomeChange[$=[80, 80]] |  |
| 2/0 | 3000 | 2400 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=7, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=15, CollectionRadius=50]} |  |
| 2/1 | 3250 | 2600 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=7, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=25, CollectionRadius=50]} |  |
| 2/2 | 6750 | 5400 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=7, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1.5, Duration=25, CollectionRadius=50]} |  |
| 2/3 | 9550 | 7640 | 1: `MonkeyBank.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=63, AllowFiringOnlyOnRoundStart=true, MaxMoney=5000, InterestMultiplier=1.1; Collectable[$=[15, 15], mult=1, Bank=true]<br>2: `MonkeyBankIncome.weapon` (unchanged from file) |  |
| 2/4 | 15250 | 12200 | 1: `MonkeyBank.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=118, AllowFiringOnlyOnRoundStart=true, MaxMoney=20000, InterestMultiplier=1.2; Collectable[$=[15, 15], mult=1, Bank=true]<br>2: `MonkeyBankIncome.weapon` — range 120, interval 1s (cd 1 + delay 0); FiresOnRoundEnd=true; IncomeChange[$=[80, 80]] |  |
| 3/0 | 6200 | 4960 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=15, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=15, CollectionRadius=50]} |  |
| 3/1 | 6450 | 5160 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=15, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1, Duration=25, CollectionRadius=50]} |  |
| 3/2 | 9950 | 7960 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=15, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[60, 60], mult=1.5, Duration=25, CollectionRadius=50]} |  |
| 4/0 | 18700 | 14960 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=6, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[600, 600], mult=1, Duration=15, CollectionRadius=50]} |  |
| 4/1 | 18950 | 15160 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=6, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[600, 600], mult=1, Duration=25, CollectionRadius=50]} |  |
| 4/2 | 22450 | 17960 | 0: `BananaFarm.weapon` — range 120, interval 1s (cd 1 + delay 0); MaxShots=6, AllowFiringOnlyOnRoundStart=true; RandomFire[r=120, wait=[0.0, 2.0]] → {Collectable[$=[600, 600], mult=1.5, Duration=25, CollectionRadius=50]} |  |

---
# Sub-tower `MonkeyFarmer`

Consumable helper. It cannot be upgraded (`CanUpgradeInMenu` false; empty upgrade lists) and only one can be placed (`CanBePlacedMultipleTimes` false). Slot 0 auto-collects pickups within **100** units (`CollectCollectables Range`; weapon `TargetRange` 160) at speed 300, with a 0.5 s delay. Lobby rule `ShouldAllowMonkeyFarmer` true in Default.mode. The medallion price (wiki: 200) is not in these files.

## Base stats — `MonkeyFarmer` (TowerDefinitions/MonkeyFarmer.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 1 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["MonkeyFarmer.weapon", "MonkeyFarmer.weapon"] |
| ActiveWeaponSlots | [true, false] |
| Description | "Farmer will auto-gather all Bananas in his radius so you don't have to! You must have a Banana Farm to use him." |
| FireWeaponAndDestroy | false |
| PlacementH | 0.0 |
| PlacementRadius | 10.0 |
| PlacementW | 0.0 |
| RankToUnlock | 1 |
| RotatesToTarget | false |
| TargetIsWeaponOrigin | false |
| TargetingMode | "None" |
| TargetsManually | false |
| TypeName | "MonkeyFarmer" |
| UseRadiusPlacement | true |
| CanBePlacedMultipleTimes | false |
| AnimationWeaponSlotIndex | 1 |
| CanUpgradeInMenu | false |

## Weapon files (WeaponDefinitions/MonkeyFarmer/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `MonkeyFarmer.weapon` — range 160, interval 0s (cd 0 + delay 0)<br>CollectCollectables[Range=100, Speed=300, CollectionDelay=0.5]

---
# Sub-tower `RoboFarmer`

Premium consumable helper. Same as Monkey Farmer, but collection range **100000** (whole map) and speed **900** (wiki: "thrice as fast" ✔).

## Base stats — `RoboFarmer` (TowerDefinitions/RoboFarmer.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 1 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["RoboFarmer.weapon", "RoboFarmer.weapon"] |
| ActiveWeaponSlots | [true, false] |
| Description | "Robo Farmer will auto-gather all Bananas on screen so you don't have to! You must have a Banana Farm to use him." |
| FireWeaponAndDestroy | false |
| PlacementH | 0.0 |
| PlacementRadius | 10.0 |
| PlacementW | 0.0 |
| RankToUnlock | 1 |
| RotatesToTarget | false |
| TargetIsWeaponOrigin | false |
| TargetingMode | "None" |
| TargetsManually | false |
| TypeName | "RoboFarmer" |
| UseRadiusPlacement | true |
| CanBePlacedMultipleTimes | false |
| AnimationWeaponSlotIndex | 1 |
| CanUpgradeInMenu | false |
| UseDefaultRangeCircle | true |

## Weapon files (WeaponDefinitions/RoboFarmer/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `RoboFarmer.weapon` — range 100000, interval 0s (cd 0 + delay 0)<br>CollectCollectables[Range=100000, Speed=900, CollectionDelay=0.5]

## Interpretation notes / derived economics
- **Payback** (table above) ignores collection losses and Village discounts. For banks it ignores interest and the IncomeChange, so the true payback is shorter.
- **IncomeChange value:** +30 income per round end, at 1 payout per 6 s (`GiveCashTimer`). Each +30 is worth 30 × (round length in s / 6) per later round. Example: a 30 s round → +$150 per round for every IncomeChange already received (if cumulative). Round lengths are in the rounds data (other agents).
- **Bank interest timing:**
  - The data has no explicit interest trigger. The wiki says "increases its balance by 10% at the end of each round".
  - The simulation assumes: deposits during the round → ×interest at round end → cap.
  - Rounds-to-cap with that order: 0/3 ≈ 6, 0/4 ≈ 7 (generated table).
- **Collection timing:** bananas appear ~1–3 s apart from round start. With Republic (15 pickups) the last one appears ≥14 s into the round. Each lives 15 s (25 with Long Life).

## Raw-field glossary (Banana Farm specific)
| Field | Meaning | How determined |
|---|---|---|
| `MaxShots` | Pickups (or bank deposits) per round | Matches the descriptions: 3 / 7 / 15 bunches, 6 boxes; bank 45 × 15 = 675 (wiki) |
| `MoneyRange` [min,max] | $ per pickup (min = max here) | Wiki $60 / $600 / $15 |
| `MoneyMultiplier` | Value multiplier (Valuable Bananas 1.5) | Description + wiki |
| `Duration` (Collectable) | Seconds before an uncollected pickup vanishes | Long Life description "25 seconds instead of 15" |
| `CollectionRadius` | Catch radius for collecting | INFERRED |
| `WaitTimeRange` | Random extra spawn delay, s | INFERRED |
| `Bank` | Pickup goes into the tower's bank balance | INFERRED + wiki |
| `MaxMoney`, `InterestMultiplier` | Bank cap; per-round growth factor | Description "10% / holds up to $5000", "20% / $20,000" |
| `IncomeChange.MoneyRange` | Increase of player income (eco) | Wiki (+30) |

## Open questions (Banana Farm)
1. Is the IncomeChange (+30 / +80) cumulative and permanent each round (like eco from sends), or does it apply once? (INFERRED cumulative.)
2. Bank interest: is it applied at round end or round start, before or after deposits, and capped before or after interest? Does the bank pay out its balance when sold?
3. `UpgradeGateway` Rank/XP for path-1 tiers 1/3/4 (75/10, 200/40, 500/70): what XP is, and is it relevant for a maxed account?
4. Does the Village `Cost` discount apply to Banana Farm and its upgrades? (Generic modifier — presumably yes.)
5. Farmers: the cost in medallions (wiki: 200 per farmer) is not in these files. Is the farmer limit per game exactly one?
