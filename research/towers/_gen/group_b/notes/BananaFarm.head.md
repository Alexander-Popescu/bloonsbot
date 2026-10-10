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
- **Selling:** 80 % of total spent (`SellPriceModifier` 0.8). What happens to an unwithdrawn bank balance on sale: **UNKNOWN**.
- **Collection helpers:**
  - Monkey Farmer: consumable, `BaseCost` 1. Auto-collects pickups within 100 units, flying at 300 units/s after a 0.5 s delay.
  - Robo Farmer: same, but range 100000 (whole screen) and speed 900.
  - Both: one per game (`CanBePlacedMultipleTimes` false); the description says a Banana Farm is required.
  - Bank deposits are `Bank:true` pickups and go straight into the bank (INFERRED), so farmers are irrelevant for banks.
  - The Bloonchipper has an unused `CollectCollectables` slot (inactive).
