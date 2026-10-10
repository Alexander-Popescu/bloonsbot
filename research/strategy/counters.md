# Counter matrix — Bloons TD Battles (multiplatform / Steam) v6.24, Assault, ClassicRules

Retrieved 2026-10-09. Reliability tags as in `rushes.md`: **[DATA]** = installed 6.24 game files
(`game_data/Assets/JSON/`), **[OFFICIAL]** = NK patch notes, **[WIKI]** = bloonswiki, **[COMMUNITY-n]** = n agreeing
player sources (mostly 2016–2021, possibly outdated), **[DERIVED]** = our inference.

How the [DATA] columns were built: `TowerDefinitions/*.tower` (`BaseCost`, `CanTargetCamo`, `UpgradePrices`,
`UpgradeDescriptions`), `UpgradeDefinitions/*.upgrades` (`"CanTargetCamo": true`, weapon swaps) and
`WeaponDefinitions/*/*.weapon` (`DamageType`, status flags), cross-checked against `BloonDefinitions/*.bloon`
immunities. Upgrades that change damage type through in-place adjustments (e.g. Red Hot Rangs) were taken from the
in-game upgrade description, not the weapon scan. Prices are 6.24 values ("x-y" = path1-path2 tier).

---

## 0. Damage types vs bloon immunities [DATA]

| Damage type | Cannot damage | Typical sources |
|---|---|---|
| Piercing (sharp) | **Lead** | darts, tacks, boomerangs, shurikens, sniper base, sub/ace/dartling darts, Blade Maelstrom |
| Explosive | **Black, Zebra** | Bomb, Mortar, Ace 0-1 Pineapple, Buccaneer 0-3 Cannon Ship, Sub 0-3 Ballistic, Dartling 0-3 Hydra Rockets, Heli 4-0 rockets, Mega Pineapples |
| Fire | **Lead** | Ice 0-3 Ice Shards uses this tag |
| Ice (freeze) | **White, Zebra** (also status-immune to freeze/Permafrost/Ice Shards); all MOAB-class status-immune | Ice Tower |
| Plasma | nothing | Apprentice bolts/Dragon's Breath, Super Monkey 2-0+, Dartling 3-0/4-0, Heli 3-0, Tack 4-0, Ninja 0-3 Flash Bomb, Spike 3-0/4-0, Road/Red Hot Spikes, Bloon Snipe |
| Juggernaut (bonus) | everything except **Ceramic** | Dart 4-0, Spike 3-0 Spiked Ball, Juggerlanche power |
| MOABMauler (bonus) | everything except **MOAB/BFB/ZOMG** | Bomb 0-3, Spike 0-3/0-4, Mortar 0-4 ability, Temple, Spike Storm power |
| Foam | everything except **Lead** | Engineer 3-0 Cleansing Foam (its main job is stripping camo/regrow) |

Status immunities of MOAB/BFB/ZOMG [DATA]: Slow, Ice, Glue, Napalm, Regen, Camo, MoveToPath (no blowback),
TempestTornado, Stun, Permafrost, IceShards, ViralFrost, AbsoluteZero. Exceptions come from MOAB-specific statuses
(`MOABSlow`, `CrippleMOAB`) and `IgnoreImmunity` weapons (Mortar 0-4 Artillery Battery). Since 6.23 ZOMGs cannot be
slowed below 50 % of their speed except by Cripple MOAB / Bloon Snipe; 6.23.1 restored full Artillery Battery stun on
ZOMGs [OFFICIAL/WIKI].

Lead additionally has `MoveToPath` immunity → whirlwinds/downdraft can't blow it back (Tempest Tornado got a Plasma
damage type in 6.13.3 "no longer requires MIB to blow back Lead Bloons" [WIKI]).

Frozen bloons: several upgrade descriptions say they let a tower "pop frozen" bloons (Boomerang 0-1 Sonic Boom,
Sniper 1-0 FMJ, Dartling 3-0 Laser Cannon, Heli 3-0 Razor Rotors, Engineer 0-1 9-inch nails) [DATA] → ordinary sharp
projectiles presumably can't pop frozen bloons, so your own Ice Tower can block your sharp towers [DERIVED].

---

## 1. Property × answer matrix

### 1.1 Camo (modifier from R12, ×2.2; natural camo on R12, 17, 19, 24, 27, 30)

| Answer | Cost to get camo | Notes |
|---|---|---|
| Ninja Monkey | base $500 | camo innate [DATA] |
| Dartling Gun | base $750 | camo innate; manual-aim targeting (`ManualPassive`) [DATA] |
| Spike Factory | base $500 | spikes on track hit camo [DATA]; game hint: "Dartling Guns and Spike Factories pop camos even without upgrades" |
| Dart Monkey 2-0 Enhanced Eyesight | $200 + $90 + $160 | cheapest real camo [DATA] |
| Buccaneer 0-2 Crows Nest | $450 + $600 + $250 | water only [DATA] |
| Sniper 0-2 Night Vision Goggles | $350 + $350 + $300 | [DATA] |
| Heli Pilot 0-2 Enhanced IFR | $1200 + $250 + $300 | [DATA]; camo price halved in 4.1 [WIKI] |
| Monkey Ace 0-2 Spy Plane | $850 + $200 + $350 | [DATA] |
| Apprentice 0-2 Monkey Sense | $500 + $250 + $500 | also pops lead (Plasma) — camo-lead answer (T1: "If the enemy sends camo leads, add a 2-2 wizard") [DATA, COMMUNITY-1] |
| Bloonchipper 0-1 Long Range Suck | $600 + $300 | camo since 6.14 [OFFICIAL] |
| Village 0-2 Radar Scanner | $1250 + $600 + $1600 | all towers in radius see camo [DATA]. **Single point of failure:** Knock Out disables Village buffs (6.5 fix) [OFFICIAL] |
| Mortar 0-3 Signal Flare | $750 + $250 + $750 + $550 | permanently removes camo from bloons it pops [DATA] |
| Engineer 3-0 Cleansing Foam | $450 + $500 + $350 + $550 | removes camo **and regrow**, pops leads [DATA] |
| Sub 3-0 Submerge and Support / 4-0 Reactor | $400 + $300 + $300 + $500 (+$3000) | reveal / remove camo in radius when submerged [DATA] |
| Ice 4-0 Viral Frost | $7000 tier | camo since 6.9; removes camo from virally-frozen camo since 6.13 [OFFICIAL/WIKI] |
| Boomerang 4-0 Glaive Lord / 0-4 Turbo Charge (while active) | $4000 tier / $3000 tier | Turbo camo since 4.1 [WIKI] |
| Super Monkey 4-0 Temple | $100,000 tier | **Super Monkey has no camo before Temple** [DATA] |
| Tack Shooter | **none** | no camo upgrade on either path [DATA] — needs a Village |
| Powers | Camo Shred (towers see + extra camo damage 20 s, 3 uses); track powers (spikes, glue, pineapples) hit camo | [DATA] |

### 1.2 Lead (spaced R10, grouped R15; natural R19+)

| Answer | Notes |
|---|---|
| Bomb Tower (any), Mortar (any) | Explosive pops lead; **children are 2 Blacks (explosive-immune)** → pair with a sharp/plasma tower [DATA] |
| Apprentice (base) | Plasma bolts [DATA]; community: "Wizard for lead-popping" ([COMMUNITY-3] T6, T11, T1) |
| Sniper 1-0 Full Metal Jacket ($300) | "Can pop lead and frozen" [DATA]; "Sniper 1-2 handles leads around round 10" ([COMMUNITY-1] T6) |
| Boomerang 0-2 Red Hot Rangs ($150) | [DATA] |
| Spike Factory 2-0 White Hot Spikes | [DATA] |
| Ninja 0-3 Flash Bomb ($2200) | Plasma + stun [DATA]; game hint for camo-lead |
| Buccaneer 0-3 Cannon Ship ($1200) | Explosive [DATA]; game hint for camo-lead |
| Dartling 0-2 Depleted Bloontonium ($800) / 3-0 Laser Cannon | "hurt any bloon type" [DATA] |
| Heli 3-0 Razor Rotors | [DATA]; attack speed buffed 4.3 "more reliable when it comes to stopping lead" [WIKI] |
| Dart 4-0 Juggernaut ($1900), Tack 4-0 Ring of Fire | [DATA] |
| Super Monkey 2-0 Plasma Blasts | [DATA] |
| Engineer 3-0 Cleansing Foam | pops leads [DATA] |
| Bloonchipper 2-0 Heavy Duty Suction | sucks lead and ceramic [DATA] |
| Village 0-3 MIB ($2000) | "all nearby towers pop all bloon types" [DATA] |
| Ace 0-1 Pineapple Present, Sub 0-3 Ballistic Missile | Explosive [DATA] |
| Powers | Red Hot Spikes / bundles (Plasma), Lightning Bolts, Juggerlanche, Exploding Mega Pineapples, Spike Storm, Damage Boost [DATA] |

### 1.3 Regrow (from R8, ×1.8)

| Answer | Notes |
|---|---|
| Engineer 3-0 Cleansing Foam | only tower effect that **removes** regrow [DATA] |
| Concentrated burst DPS / high pierce at one choke | official tutorial: regrow is dangerous "to players who cluster their defenses in one spot"; hint "Pop Regen Bloons fast" [DATA hints.json] — i.e. kill fast, don't let layers regrow between spread-out towers |
| Glue (corrosive/dissolver), Ice slows | keep them inside DPS; [DATA] hint "Slow Ceramic Bloons with Ice or Glue" |
| Powers | tower boosts (Boost/Improved/Intense/Empowered), Damage Boost (+1 damage), Pop Boost (2× pierce), Glue Storm / Lots of Glue / Monkey Acid (corrosive) [DATA] |
| MOAB-class | cannot be regrow (immune) [DATA] |

### 1.4 Ceramic (spaced R15, grouped R18; natural R22+)

| Answer | Notes |
|---|---|
| Dart 4-0 Juggernaut, Spike 3-0 Spiked Ball Factory, Juggerlanche power | Juggernaut bonus damage only works on ceramics [DATA] |
| Sniper 3-0 Deadly Precision ($1800) | "Erases 30 layers … enough to destroy a ceramic" [DATA]; Sniper 2-3 "handles rainbow and ceramic" ([COMMUNITY-1] T6) |
| Mortar 3-0 Bloon Buster / 4-0 The Big One | 2 / 5 layers per hit [DATA] |
| Sub 0-3 Ballistic Missile | "extra damage to Ceramic and MOAB class" [DATA] |
| Bloonchipper 2-0 | sucks ceramics [DATA]; 2/0 "handles leads and ceramics" ([COMMUNITY-1] T5) |
| Ninja 0-2 Distraction | "Distraction for Ceramics" ([COMMUNITY-1] T3, Defense mode) |
| Glue / Ice | slow them [DATA hint] |
| Super Monkey 2-x/3-x | "before round 32 (when packed ceramics come)" ([COMMUNITY-1] T3) |
| Powers | Damage Boost, Pop Boost, Juggerlanche, Glue Storm [DATA] |

### 1.5 MOAB-class (MOAB R18/20, BFB R20/22, ZOMG R22/24; natural MOAB R27+)

| Answer | Handles | Notes |
|---|---|---|
| Bomb 0-3 MOAB Mauler ($900) | MOAB, BFB | ×10 damage to MOAB class [DATA]; game hint "MOAB Mauler Bomb Towers do big damage" |
| Bomb 0-4 MOAB Assassin ($3200) | one MOAB-class per cast | ability, 1000 damage since 4.9 [WIKI] |
| Sniper 4-0 Cripple MOAB ($5000) | all | immobilises; 45 damage since 6.17 [OFFICIAL]; not limited by ZOMG 50 % floor |
| Bloonchipper 3-0 Super Wide Funnel ($4000) / 4-0 Omni-Shredder ($6000) | MOAB+BFB / +ZOMG | shredded MOABs can be hit by other towers since 6.20 [WIKI]; Supa-Vac does not take ZOMGs (4.1) |
| Spike Factory 0-3 MOAB-SHREDR, 0-4 Spike Storm | all | MOABMauler damage [DATA] |
| Glue 3-0 Bloon Dissolver / 0-3 Glue Hose | MOAB/BFB/ZOMG slow | can glue MOABs since 6.6, 40 % slow since 6.12 [OFFICIAL/WIKI] |
| Ninja 4-0 Bloonjitsu; 0-4 Sabotage Supply Lines | MOAB | "Strong against moabs (4-0). … Cannot handle BFB or ZOMG" ([COMMUNITY-1] T6); SSL −40 % speed since 6.23 |
| Super Monkey (3-x Sun God, x-3 Robo, x-4 Tech Terror) | all | late-game staple ([COMMUNITY-3] T3, T5, T14) |
| Sub 0-4 First Strike ($20,000) | up to ZOMG | one-shot ability [DATA] |
| Buccaneer 0-4 Monkey Pirates | MOAB | grapple ability [DATA] |
| Mortar 0-4 Artillery Battery ($8000) | all (stun) | IgnoreImmunity stun; +36 MOAB damage on activation since 6.20 [OFFICIAL] |
| Ace 0-4 Ground Zero | MOAB (damages) | "clear the field except for BFBs and ZOMGs" ([COMMUNITY-1] T5, 2016) |
| Apprentice 0-3/0-4 (Dragon's Breath / Phoenix) | MOAB, BFB | "0-3 can finish moabs and BFB" ([COMMUNITY-1] T6) |
| COBRA 0-4 Misdirection ($3500) | up to BFB | sends the highest bloon in range back to the opponent [DATA] |
| Dart 0-4 Fan Club | MOAB | "can be overwhelmed by BFBs and ZOMGs" ([COMMUNITY-1] T5) |
| Powers | | **Bloon Snipe** (5 uses, destroys strongest bloon on your side) [DATA/WIKI]; Big Bloon Beatdown ×2 / Buster ×3 MOAB damage; Big Bloon Slow −60 % 15 s; Spike Storm; Exploding Mega Pineapples (15 uses); Shield (blocks 200 RBE at each exit, 1 use) [DATA] |
| Do NOT rely on | Ice, Glue base, Tack base, stun towers (MOAB-class status-immune) [DATA] | |

### 1.6 Black / White / Zebra / Rainbow

| Property | Fails | Answer |
|---|---|---|
| Black (explosive-immune), R6 spaced / R12 grouped | Bomb, Mortar, explosive-only Ace/Sub/Bucc builds | any sharp/plasma tower; Bomb 4-0 Bloon Impact "handles black and zebra" ([COMMUNITY-1] T6); Village 0-3 MIB [DATA] |
| White (freeze-immune), R8/R11 | Ice Tower's freeze & shards | any non-ice popper; Ice 2-0 Snap Freeze damage still needs a freeze → no [DERIVED] |
| Zebra (both), R11/R13 | Bomb + Ice loadouts doubly | sharp/plasma; MIB [DATA]; game tip "White Bloons incoming. Immune to freezination" [DATA hints.json] |
| Rainbow (→ 2 zebras), R12/R13 | anything weak to zebras; low pierce | Apprentice 2-2 lines ([COMMUNITY-1] T11), Ace 2/3 ([COMMUNITY-1] T5). Explosive-only answers stall at the zebra/black children [DATA] |

### 1.7 "Frozen-immune" and stall-immune
- White/Zebra: immune to Ice, Permafrost, Ice Shards [DATA].
- Lead: immune to blowback (MoveToPath) [DATA].
- MOAB-class: immune to all slows/stuns/blowback except MOAB-specific effects (see §0) [DATA].
- ZOMG: 50 % minimum speed vs slows since 6.23 (Cripple MOAB and Bloon Snipe excepted) [OFFICIAL].
- Blowback (Downdraft, Whirlwind/Tempest, Super Monkey 4-x whirlwind, Ninja Distraction-type) was heavily nerfed in 6.22 (range 10–40 % of track instead of 30–95 %) [OFFICIAL/WIKI] → stalling with blowback is weaker than in older guides.

---

## 2. Tower & loadout weaknesses (what an attacker will send at you)

| Tower / setup | Weakness | Source |
|---|---|---|
| Super Monkey (any non-Temple) | **no camo** until 4-0; expensive early ("useless for the first 20 rounds") | [DATA]; [COMMUNITY-1] T5 (2016, before several price cuts) |
| Tack Shooter | no camo at all; weak vs leads and MOABs; poor long games | [DATA]; [COMMUNITY-1] T6 |
| Bomb / Mortar | Black, Zebra (explosive), camo (Mortar until 0-3); Mortar 0-3 beaten by R13 regen rainbows | [DATA]; [COMMUNITY-1] T2 |
| Ice Tower | White, Zebra, MOAB-class; Ice Shards nerfed (3 layers, no pierce buffs) | [DATA]; [OFFICIAL] 6.15, 6.18 |
| Dart Monkey | leads (until 4-0); huge BFB rush; Fan Club overwhelmed by BFB/ZOMG; 4-0 Dart vs camo leads | [COMMUNITY-3] T5, T6, T2 |
| Apprentice 0-2 | camo ceramics, regen rainbows "unless its a 0-3 or higher"; black/zebra need Village 2-3 per one guide | [COMMUNITY-2] T2, T6 |
| Ninja 0-3 / Buccaneer 0-3 | grouped camos; Ninja can't handle BFB/ZOMG | [COMMUNITY-2] T2, T6 |
| Sniper 2-2 / 2-3 | grouped leads / regen rainbows or MOAB; weak vs BFB | [COMMUNITY-2] T2, T6 |
| Boomerang 2-4 | send one spaced lead to bait Turbo Charge, wait it out, then leads; weak vs ceramic/MOAB | [COMMUNITY-2] T2, T6 |
| Spike Factory 2-0 | clear the spikes with cheap grouped sends, then main rush | [COMMUNITY-1] T2 |
| Dartling 0-2 / Heli 3-2 | boosted all-out yellow rush or grouped lead rush (poor vs grouped bloons) | [COMMUNITY-1] T2 |
| Engineer 3-0 | grouped lead rush | [COMMUNITY-1] T2 |
| Monkey Village 0-2 support | weak income; Knock Out on the Village removes its buffs (camo!) | [COMMUNITY-1] T2; [OFFICIAL] 6.5 |
| Bloonchipper | no camo without 0-1; tight blimp packs | [COMMUNITY-1] T5 (pre-6.14 camo change) |
| Monkey Sub | struggles ~R20; BFBs paired with MOABs | [COMMUNITY-1] T5 |
| COBRA | pressure early with grouped rushes; camo leads; don't send MOAB-class into 0-4 | [COMMUNITY-1] T2 |
| Banana-Farm-heavy (any) | rushed right after a big farm investment; camo rushes; Eco Choke/Eco Nerf/Sell Freeze reduce the "sell farms to defend" fallback | [COMMUNITY-3] T10 (×3 posts); [DATA] power descriptions |
| Dart-Farm(-Village) | "they can layer and bait you way too hard" at high level | [COMMUNITY-1] T13 (2017) |
| Ability-reliant defences (Fan Club, Turbo Charge, Glue Striker, Absolute Zero, MOAB Assassin, Snipe…) | Deactivated Abilities (15 s), Power Lock (10 s, blocks Snipe/Big Bloon powers) | [DATA] |
| Any defence | Tower Blindness (−60 % range), Cripple (−25 % pierce/speed/range), Team Tower Stun (1.8 s), Knock Out (one tower 8 s), Price Gouge (+50 % cost 15 s — blocks emergency buys) | [DATA] |

### 2.1 Coverage rules for loadout choice [DERIVED from §1–2]
A loadout (3 towers + optional random 4th, powers) is "rush-complete" only if, by the listed round, it covers:
camo (R12), lead (R10), black/zebra non-explosive (R6/R11), white/zebra non-ice (R8/R11), regrow burst (R8),
ceramic (R15), MOAB (R18), BFB (R20), ZOMG (R22). Single-tower coverage that disappears to one Knock Out (Village
radar/MIB) should be backed by a second source or a power (Camo Shred, Snipe).

## 3. Sources
- [DATA] `game_data/Assets/JSON/` v6.24 (TowerDefinitions, UpgradeDefinitions, WeaponDefinitions, BloonDefinitions, PowerDefinitions, hints.json).
- Official patch notes via Steam news API: https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=444640 (retrieved 2026-10-09).
- Wiki update history pages: https://www.bloonswiki.com/Update_history:Bloons_TD_Battles_(multiplatform)/Version_4.1 (and /Version_4.3, 4.9, 6.6, 6.9, 6.12, 6.13, 6.14, 6.15, 6.17, 6.18, 6.19, 6.20, 6.21, 6.22, 6.23).
- Wiki Bloon Snipe: https://www.bloonswiki.com/Bloon_Snipe
- T1 https://steamcommunity.com/app/444640/discussions/0/143388132201407468 (2017-01-20)
- T2 https://steamcommunity.com/app/444640/discussions/0/1750106661703079692 (2018-11-08)
- T3 https://steamcommunity.com/app/444640/discussions/0/357287935555657830 (2016-06-05, Defense mode)
- T5 https://steamcommunity.com/app/444640/discussions/0/364039785158894061 (2016-04-23)
- T6 https://steamcommunity.com/app/444640/discussions/0/1640919103680811598 (2019-08-10)
- T10 https://steamcommunity.com/app/444640/discussions/0/143388344303948020 (2017-01/02)
- T11 https://steamcommunity.com/app/444640/discussions/0/2828702372992372550 (2018-05-10)
- T13 https://steamcommunity.com/app/444640/discussions/0/2906376154315252101 (2017-12-15)
- T14 https://steamcommunity.com/app/444640/discussions/0/1741094390476156373 (2018-09 / 2019-08)
