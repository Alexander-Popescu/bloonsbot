# 02 Base behavior (from top-level play)

The baseline is a **farm-economy bot with a meta loadout**:
- it builds eco through sends early;
- it transitions into Banana Farms;
- it reaches each defense milestone before the round that demands it;
- it holds its three boosts for rush defense and its one big push.

Every item below is a starting point. The training harness (`08`) is allowed to change any number in it.

Sources:
- `research/strategy/meta_loadouts.md`, `build_orders.md`, `rushes.md`, `counters.md`, `powers_meta.md`;
- the game rules in `research/economy_and_rules.md` and `research/bloon_sends.md`.

## Loadout priority (3 towers)

Use the ranking from current (2025–26) top play, then filter by map type (`03`).

| Rank | Loadout | Why | Notes |
|---|---|---|---|
| 1 | Bloonchipper – Banana Farm – Monkey Apprentice ("Wizard") | Chipper is the dominant defensive core after v6.20–6.23 buffs; Wizard covers camo and fire | Most-cited 2025–26 |
| 2 | Bloonchipper – Banana Farm – Monkey Ace | Ace covers the whole map, a good second line | |
| 3 | Boomerang – Banana Farm – Bloonchipper | Cheap early pops | |
| 4 | Super Monkey – Banana Farm – Wizard/Dart | Late-game Temple power | Super has no camo until Temple; needs a camo source |
| 5 | Heli Pilot – Banana Farm – Ice/Village | Strong on short maps | Heli nerfed in 6.21–6.22, still played |

Banana Farm is in nearly every top loadout (2016–2026), so the economy model assumes a farm.

A loadout must pass a **coverage check** before it's chosen. Across its 21-combo upgrade trees, it must answer:
- camo by round 12, with real camo damage by round 17;
- lead by round 19;
- MOAB-class damage by round 27;
- every faster rush in the calendar below.

These deadlines are from natural rounds alone (`research/strategy/rushes.md`). Tower immunities are in `research/strategy/counters.md`.

## Economy plan (baseline)

1. **Rounds 1–~3: eco from the first second.**
   - Each eco send adds income the moment it's bought.
   - Most sends return +1 income per $25, so they pay back in about 150 s.
   - Keep the 5-slot send queue busy with the best eco/$ send currently unlocked.
   - Build only the minimum defense that holds the natural rounds.
2. **Grouped pinks** once unlocked (round 4 on the HUD), as top players recommend.
3. **Farms come in when send-eco has diminishing value** (to be found by simulation). Historical progression:
   - first farms upgraded to 2/0;
   - about 5 farms by round 13;
   - sell 4 of them to fund a 4/0 around rounds 18–20;
   - then 4/2.
4. **Bank path (x/3, x/4)** is an alternative. A Monkey Bank deposits $675/round, earns ×1.1 per round up to $5000, and adds +30 income at each round end (`research/towers/banana_farm.md`). Whether bank or bananas wins per map/round is a training question.
5. **Stop eco** before your own push, and whenever the threat analyzer demands reserve cash.

## Rush calendar to respect

The widely agreed calendar in `research/strategy/rushes.md` covers rounds 4, 8, 10, 12, 13, 15, 18, 20 and 22.

| Round (HUD) | Why |
|---|---|
| 4 | Pinks unlock |
| 8 | Regrow unlocks |
| 10 | Leads unlock |
| 12 | Camo unlocks |
| 13 | The classic all-out: regrow grouped zebras/rainbows with Bloon Boost, funded by ~$3.5k banked over rounds 11–12 or by selling farms |
| 15 | Ceramics unlock |
| 18 | MOAB unlocks |
| 20 | BFB unlocks |
| 22 | ZOMG unlocks |

The baseline treats these as **checkpoints**. Before each one, the threat analyzer (`04`) must report the field as held, under the opponent's maximum affordable rush.

## Boost usage (baseline)

| Boost | Baseline use |
|---|---|
| Tower Boost (×1.8 attack rate, 12 s, 3 uses) | Reactive only: fire when a rush arrives that the board can't hold unboosted. Never spend all three before the last dangerous checkpoint. |
| Bloon Boost (+20% speed, 12 s, 3 uses) | On our own all-out push, timed so the boosted bloons are inside the window when they reach the opponent's weakest segment |
| Red Hot Spikes (20 pierce pile, 3 uses) | Placed near our exit as insurance during a farm-first opening, and as a last-ditch leak stopper. Never wasted on bloons the towers would pop anyway. |

**Power baiting** (single-source, keep as a tactic to test): force the opponent's Tower Boost with a round-11 rush, then hit round 13 with a Bloon Boost while their Tower Boost is on cooldown.

## Defense build skeleton

1. **Natural-round floor:** the cheapest placement/upgrade sequence that holds natural rounds only. Computed per map and loadout in the playbook (`03`).
2. **Rush insurance:** the extra defense or reserve cash the threat analyzer requires at the current round.
3. **Kill readiness:** money held for a knockout found by the opportunity analyzer (`05`), only when insurance is satisfied.
