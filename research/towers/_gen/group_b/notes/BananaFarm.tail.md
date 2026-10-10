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
