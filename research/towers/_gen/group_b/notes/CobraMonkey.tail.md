## Derived
- **Wired Funds payback:** a $825 COBRA (1/0) earns $70 + r per round, so ~10 rounds to repay from round ~5.
- **Attrition:** up to 6 opponent lives per round (3 × 2), plus up to 6 own lives and up to $150.
- **Gun DPS:**
  - Base 2/1.2346 = 1.62 layers/s.
  - Two guns at 0.5556 s = 7.2/s if both fire independently. If "in sequence" means they alternate as one stream, 3.6/s. UNKNOWN.

## Open questions (COBRA)
1. `FiresWeaponsInSequence` / `FiringSequence [[0,1],…]`: do the two guns fire alternately or together?
2. Attrition: conditions for the $50 and lives pickups; does stealing require the opponent to have > 2 lives?
3. Bloon Adjustment, Offensive Push and the BoostReducers are hard-coded effects; exact rules (e.g. "every 5th neutral bloon") come from descriptions only.
4. Misdirection: does the bloon go to the opponent's natural lane? (Wiki research note.) Ceramic cooldown 15 (data) vs 10 (wiki).
5. Does Monkey Stim / Finish Him! stack across several COBRAs (wiki implies per COBRA), and are they reapplied on sell/rebuy?
6. Meaning of `UpgradeGateway` XP 5000 on Wired Funds.
