# BTD Battles (multiplatform) player terminology

Compiled 2026-10-09. Each definition cites where the usage was observed (keys in `sources.md`). Where no source defines a term, the entry says so.

## Economy
| Term | Definition | Seen in |
|---|---|---|
| **Eco / income** | Cash paid to you every 6 seconds. Starts at $250 ($500 in Bananza). Raised by sending bloons and lowered by MOAB-class sends. "Going eco" means growing income through sends instead of farms | [S-ECOFARM], [S-SAFE], [F-STRAT] |
| **Eco send / eco-ing** | Sending cheap bloons mainly for the income change, not to damage | [S-ECOFARM], [F-STRAT] |
| **Farm / farming** | Banana Farm income; a "farm player" relies on farms rather than sends | [S-DFA], [S-ECOFARM] |
| **Plantation (2/0)**, **Republic (3/0)**, **Factory / BRF (4/0, Banana Research Facility)**, **Bank (x/3, Monkey Bank)**, **BIA (x/4, Banana Investments Advisory)** | Farm upgrade tiers referred to by name | [F-STRAT], [S-DFA], [Y-lBio]; local `BananaFarm.upgrades` |
| **Grouped / spaced** (top row / bottom row) | Two send variants. Grouped = many bloons tightly packed; spaced = fewer bloons with gaps. The two rows of the send menu | [W-SEND], [S-ECOFARM] |
| **Break-even / payback** | Time for a send's income gain to repay its cost; ~2m30s for most sends | [F-STRAT] |
| **Compounding** | The send → more income → more sends cycle | [F-STRAT] "Compounding your Income" |
| **Greed / greedy** | Investing in eco or farms at the expense of defense | [Y-q4xP], [Y-8wvo] (auto-summaries), [Y-xRC8] |
| **Eco glitch** | An exploit to gain eco, discussed 2024–2026 ("The Illegal Eco Glitch Is Back In 2026", ZigZagPower). **Excluded** from bot strategy | ZigZagPower titles (xWtCNwbiVFg, uAfO_dG2p0A) |
| **Supply drop** | Sniper `x/4` ability that drops cash crates ($1,750 each since v6.21); makes Sniper "a farm" | [W-621], [Y-ivfQ], [S-SNIPER] |
| **Drain / eco drain** | Pressuring the opponent so they spend on defense instead of eco (the 2025 "drain-based approach") | [Y-d1Ra] |

## Attacking
| Term | Definition | Seen in |
|---|---|---|
| **Rush** | A burst of sends meant to leak lives or force spending | [F-STRAT], [S-ECOFARM] |
| **All-out** | Spending everything, often after selling farms, on one rush intended to kill. Risky: "If you rush all-out but it does not kill your opponent, you will more likely lose" | [F-STRAT], [Y-RAn_] |
| **…RoD / …oD ("of Doom")** | Rush shorthand: GRoD (grouped reds), PRoD (pinks), BRoD (blacks), RYoD (regrow yellows), RBoD/RWoD (regrow blacks/whites), RPoD/RLoD (regrow pinks/leads), CLoD (camo leads), **RRoD** (regrow rainbows), RZoD/RZRoD (regrow zebras), CoD (ceramics), MoD (MOABs), FCMOABoD, ZOMGSRoD... | [F-STRAT] |
| **R13 rush / round 13 rush** | The canonical regrow rainbow/zebra all-out on round 13, the first round those sends unlock | [F-STRAT], [Y-RAn_], [Y-7mAZ] |
| **Regen / regrow** | The regrow bloon modifier (×1.8 cost, round 8+) | [W-SEND], [F-STRAT] |
| **Camo**, **camo lead**, **camgrow** | Camo modifier (×2.2, round 12+); camo+lead; camo+regrow | [W-SEND], [F-STRAT] |
| **FC (fast cooldown)** / **LC** | FC = tightly-sent version of ceramic and MOAB-class sends (the grouped row). LC appears in one build order and is not defined (probably the spaced/long-cooldown variant) | [F-STRAT], [S-ECOFARM] table |
| **MOAB rush / blimp rush** | Rushing with MOAB-class sends (MOAB at R18, BFB at R20, ZOMG at R22); funded by farms or by selling farms, since these sends drain eco | [F-STRAT], [W-SENDMOD] |
| **Ceramic rush (CoD)** | Spaced, regrow or camo ceramics from round 15; FC ceramics from round 18 | [F-STRAT] |
| **Layering** | Sending slow bloons first, then faster ones, so they stack on top of each other and overwhelm low-pierce towers | [F-STRAT] |
| **Re-rush** | A second rush timed after the opponent's boost has worn off | [F-STRAT] |
| **Power baiting / energy baiting** | Sending a medium rush (e.g. R11 whites + pinks) to make the opponent waste a power (Tower Boost), then rushing while it is on cooldown | [F-STRAT] |
| **Aggressor** | Player style that rushes early and often rather than going late | [F-STRAT] |
| **Counter-rush** | Rushing back right after defending, while the opponent has spent their money | [F-STRAT], [S-DFA] |

## Defending
| Term | Definition | Seen in |
|---|---|---|
| **Stall** | Delaying bloons (slows, blowback, chipper holds, stuns) so damage can catch up. **Ice stalling** = old exploit of freezing natural bloons to lengthen rounds (patched) | [F-STRAT], [Y-T3ps], [Y--keI] |
| **Anti-stall** | Popping natural bloons fast (e.g. a tack at the entrance) so rounds end sooner. Helps farms (paid per round) and hurts eco players (paid per 6 s) | [F-STRAT], [Y-utGK], [Y-xRC8] |
| **Micro** | Precise manual play, especially **sell-and-rebuy** of ability towers to reuse abilities (SMFC, Turbo Charge, Ground Zero, Supa-Vac, Absolute Zero) | [F-STRAT], [Y-kGGW] |
| **Boost** | Using Tower Boost (defense) or Bloon Boost (offense) | [F-STRAT], [W-TB], [W-BB] |
| **Leak** | Bloons reaching the exit and costing lives | [F-STRAT] |
| **Natural bloons** | The round's scripted bloons, as opposed to sent ones | [F-STRAT] |
| **Late game / LG** | Rounds 30+ (blimp ramping) and beyond; "going late" means out-scaling instead of killing early | [F-STRAT], [S-LATE], [S-COMBOS] |
| **Hard defense** | **Not found** as a defined term in any retrieved BTDB1 source. Avoid assuming a community meaning | — |
| **Max temple / sacrifice** | Building a Super Monkey Temple by sacrificing nearby towers for maximum power | [Y-c4Qi], [Y-OmuA] |
| **SMFC / "fan club"** | Super Monkey Fan Club (`x/4` dart ability; 7 darts since v6.23) | [W-623], [S-DFA] |
| **Jugg** | Juggernaut (`4/x` dart) | [F-STRAT], [S-LATE] |
| **SSL** | Sabotage Supply Lines (`x/4` ninja ability) | [S-LATE] |
| **"On strong"** | Setting targeting to Strong (e.g. chipper, sniper, airburst vs blimps) | [S-LATE], [S-DFA] |

## Loadouts, modes and meta-talk
| Term | Definition | Seen in |
|---|---|---|
| **Loadout / "strat" names** | Towers listed as X–Y–Z, e.g. **DFA** (Dart–Farm–Ace), **HIV** (Heli–Ice–Village), **HFI** (Heli–Farm–Ice), "Wiz Farm Chipper", "Boomer Farm Chipper" | [S-DFH], [Y-yGM0], [Y--Ezs] |
| **Wizard / Wiz** | Monkey Apprentice (in-game name) | [Y-xRC8] and update notes [W-622] |
| **Boat / Sub / Spac / Chipper / Engi / Heli** | Monkey Buccaneer / Monkey Sub / Spike Factory / Bloonchipper / Monkey Engineer / Heli Pilot | various |
| **x/y notation** (`2/3`, `2-3`) | Upgrade tiers on path 1 / path 2 | all |
| **Random / bonus / 4th tower / random roll** | The extra random (lottery) tower slot; disabled in top arenas | [F-STRAT], [G-CLASSIC], [W-MOABPIT] |
| **Map skip** | Rerolling the map before the match | [G-CLASSIC] |
| **Battle Energy** | Currency spent to use powers in ClassicRules / quick play (ClassicRules; not our scope: Boosts Only has no energy cost) | [G-CLASSIC], [F-STRAT] |
| **Boosts Only** | Ruleset allowing only Tower Boost, Bloon Boost and Red Hot Spikes (free, 3 each); default in MOAB Pit / BFB Colosseum / ZOMG Superdome | [G-BOOSTSONLY], [W-MOABPIT] |
| **Free Powerups** | Powers cost no energy | [W-BTDBM] (bloonswiki multiplatform rules table) |
| **Bananza / Speed / Play With Fire / Mega Boosts / Old School / Random Trio / R3** | Club or arena rule modifiers: ×2 cash; faster game; sends hit both players for ×2 income; boosts give free upgrades; no powers and no 4th slot; same random loadout; R3 variants | bloonswiki multiplatform rules table; arena names in videos |
| **MOAB Pit / BFB Colosseum / ZOMG Superdome ("Superdome") / Ceramic Crucible** | High-stakes medallion arenas (10k / 25k / 35k entry) | [W-MOABPIT], [W-BFB], [W-ZOMG] |
| **Grinder** | Player who grinds high arenas for medallions/rank; often used for strong, consistent opponents | ZigZagPower titles ("This TOP grinder thought I was a noob") |
| **Mirror (match)** | Both players using the same loadout | [S-COMBOS], [Y-gOzH] |
| **KOTH / MKOTH** | (Mobile) King of the Hill, an older competitive ladder/tournament format | [F-STRAT] ("Mobile competitive gameplay (MKOTH)"); Challonge "OLD MKOTH style" listing |
| **Meta** | The currently dominant loadouts/strategies | all creators |
