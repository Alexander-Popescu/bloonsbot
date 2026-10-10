# Rushes — Bloons TD Battles (multiplatform / Steam), Assault, ClassicRules (powers on)

Scope: the original **Bloons TD Battles** (Steam app 444640 / mobile), installed version **6.24**.
Flash Battles and Battles 2 are excluded from the conclusions; where something from them is mentioned it is
explicitly labelled.

Retrieved: 2026-10-09.

## Reliability legend

| Tag | Meaning |
|---|---|
| **[DATA]** | Read directly from the installed 6.24 game files in `game_data/Assets/JSON/` (most reliable for numbers). |
| **[OFFICIAL]** | Ninja Kiwi patch notes (Steam news API / Steam announcements). |
| **[WIKI]** | bloonswiki.com (Blooncyclopedia), multiplatform pages. |
| **[COMMUNITY-n]** | Player posts; *n* = number of independent sources that agree. Usually 2016–2021, so treat as **possibly outdated**. |
| **[DERIVED]** | Our own arithmetic / inference from the above. Verify in-game before relying on it. |

Source keys (full list at the bottom): `S-NEWS` (Steam news), `W-SEND` (wiki "Bloon send"), `T1`…`T14` (Steam threads).

---

## 1. Core numbers every rush calculation needs

| Fact | Value | Source |
|---|---|---|
| Starting cash / income / lives | $650 / $250 per payout / 150 lives | [DATA] `Default.mode` (`Money` 650, `Health` 150), `Assault.mode` (`GiveCashAmount` 250) |
| Income payout interval | every **6.0 s** (Speed mode: 4.2 s) | [DATA] `GiveCashTimer`; Speed.mode |
| Income floor / cap in Assault | floor **$0** (`MinGiveCashAmount` 0), no cap (`MaxGiveCashAmount` -1). Defense mode has a cap (5000 in data). | [DATA] |
| Send queue size | **5** sends queued at once (Flash was 6) | [DATA] `BloonSendQueueSize` 5; [WIKI] W-SEND |
| Send unlock rounds | file `UnlockRound` **+2** (`BloonUnlockRoundOffset` 2). Speed mode sets the offset to 0, which is why "Speed Battle" sends unlock two rounds earlier. | [DATA] Default.mode + Speed.mode; [WIKI] multiplatform page ("Bloon sends unlock two rounds earlier" in Speed); [OFFICIAL] 6.23 notes call the spaced-lead send "Round 10 Leads" (file value 8) and the spaced-zebra send "Round 11 Zebras" (file value 9); 3.9 notes: "Fast cooldown ZOMGs are now available to send on round 24" (file value 22). |
| Regrow modifier | ×**1.8** cost, unlocks round **8** | [DATA] `RegenCostMod` 1.8, `RegenUnlockRound` 8; [WIKI] W-SEND |
| Camo modifier | ×**2.2** cost, unlocks round **12** | [DATA] `CamoCostMod` 2.2, `CamoUnlockRound` 12; [WIKI] W-SEND; [COMMUNITY-2] T3, T7 ("camos unlock on round 12") |
| Modifiers stack | multiplicative (camo+regrow = ×3.96); do **not** apply to MOAB-class sends; cannot be unlocked early with COBRA Offensive Push | [WIKI] W-SEND; [DATA] MOAB/BFB/ZOMG have `Camo` and `Regen` in `StatusImmunity` |
| Sell refund | 80 % | [DATA] `SellPriceModifier` 0.8; [COMMUNITY-1] T6 |
| Bloon Boost uses (Assault) | `BloonBoostLimit` 3, `TowerBoostLimit` 3 | [DATA] Assault.mode |
| Powers | max 3 equipped, max one per category; Tower MegaBoost and Bloon MegaBoost banned in normal lobbies; 4 s global power cooldown | [DATA] `MaximumPowers` 3, `BannedPowers`, `PowerGlobalCooldown` 4.0; [WIKI] Power page |

> **Outdated tutorial text:** the in-game tutorial tip still says "Camouflage Bloons cost three times the normal price"
> ([DATA] `hints.json`). The actual multiplier in 6.24 data is 2.2× (3× was the **Flash** value per W-SEND).

### 1.1 Send table (6.24) — [DATA], arithmetic [DERIVED]

Every non-MOAB eco send pays **+1 income per $25** (except where noted), i.e. it repays its cost after 25 payouts = 150 s.
This matches a 2017 player's claim that "each bloon pays back for itself after exactly 25 income cycles, or 2 minutes and 30 seconds" ([COMMUNITY-1] T10).

| In-game round | Send | Qty | Interval s | Spawn time s | Cost $ | Eco | Total RBE | RBE per $100 | $ per +1 eco | Regrow $ | Camo $ | Camo+Regrow $ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | Spaced Blue | 6 | 0.33 | 1.98 | 25 | +1 | 12 | 48.0 | 25 | 45 | 55 | 99 |
| 2 | Grouped Red | 8 | 0.1 | 0.80 | 25 | +1 | 8 | 32.0 | 25 | 45 | 55 | 99 |
| 4 | Spaced Pink | 3 | 0.5 | 1.50 | 42 | +1.7 | 15 | 35.7 | 24.7 | 76 | 92 | 166 |
| 4 | Grouped Blue | 6 | 0.1 | 0.60 | 42 | +1.7 | 12 | 28.6 | 24.7 | 76 | 92 | 166 |
| 6 | Spaced Black | 3 | 0.6 | 1.80 | 60 | +2.4 | 33 | 55.0 | 25 | 108 | 132 | 238 |
| 6 | Grouped Green | 5 | 0.08 | 0.40 | 60 | +2.4 | 15 | 25.0 | 25 | 108 | 132 | 238 |
| 8 | Grouped Yellow | 5 | 0.06 | 0.30 | 75 | +3 | 20 | 26.7 | 25 | 135 | 165 | 297 |
| 8 | Spaced White | 4 | 0.5 | 2.00 | 90 | +3 | 44 | 48.9 | **30** | 162 | 198 | 356 |
| 10 | Grouped Pink | 3 | 0.05 | 0.15 | 90 | +3.6 | 15 | 16.7 | 25 | 162 | 198 | 356 |
| 10 | Spaced Lead | 2 | 1.35 | 2.70 | 90 | +3.6 | 46 | 51.1 | 25 | 162 | 198 | 356 |
| 11 | Grouped White | 3 | 0.1 | 0.30 | 125 | +5 | 33 | 26.4 | 25 | 225 | 275 | 495 |
| 11 | Spaced Zebra | 3 | 0.54 | 1.62 | 125 | +5 | 69 | 55.2 | 25 | 225 | 275 | 495 |
| 12 | Spaced Rainbow | 1 | 1.0 | 1.00 | 150 | +6 | 47 | 31.3 | 25 | 270 | 330 | 594 |
| 12 | Grouped Black | 3 | 0.1 | 0.30 | 150 | +6 | 33 | 22.0 | 25 | 270 | 330 | 594 |
| 13 | Grouped Zebra | 3 | 0.1 | 0.30 | 220 | +6 | 69 | 31.4 | **36.7** | 396 | 484 | 871 |
| 13 | Grouped Rainbow | 3 | 0.12 | 0.36 | 550 | +3 | 141 | 25.6 | **183** | 990 | 1210 | 2178 |
| 15 | Grouped Lead | 4 | 0.2 | 0.80 | 200 | +6 | 92 | 46.0 | **33.3** | 360 | 440 | 792 |
| 15 | Spaced Ceramic | 1 | 1.0 | 1.00 | 300 | 0 | 104 | 34.7 | – | 540 | 660 | 1188 |
| 18 | Grouped Ceramic | 1 | 0.2 | 0.20 | 450 | **−5** | 104 | 23.1 | – | 810 | 990 | 1782 |
| 18 | Spaced MOAB | 1 | 5.0 | 5.00 | 1500 | **−24** | 616 | 41.1 | – | n/a | n/a | n/a |
| 20 | Grouped MOAB | 1 | 0.5 | 0.50 | 1500 | **−56** | 616 | 41.1 | – | n/a | n/a | n/a |
| 20 | Spaced BFB | 1 | 4.0 | 4.00 | 2500 | **−100** | 3164 | 126.6 | – | n/a | n/a | n/a |
| 22 | Grouped BFB | 1 | 0.6 | 0.60 | 2500 | **−140** | 3164 | 126.6 | – | n/a | n/a | n/a |
| 22 | Spaced ZOMG | 1 | 6.0 | 6.00 | 9000 | **−400** | 16656 | 185.1 | – | n/a | n/a | n/a |
| 24 | Grouped ZOMG | 1 | 1.0 | 1.00 | 10000 | **−450** | 16656 | 166.6 | – | n/a | n/a | n/a |

Notes:
- "Spawn time" = Qty × Interval from the set file. The mode also has `BloonSpawnTimeMul` 0.667 / `BloonSpawnGapMul` 1.0 ([DATA]); whether these scale *sent* sets is unverified — measure in-game.
- The cost-modifier columns assume modifiers apply to the full send price ([WIKI] W-SEND says modifiers "change the cost of all rushes that aren't MOAB-class" and are multiplicative). Verify exact rounding in-game.
- Grouped Zebra, Grouped Rainbow, Grouped Lead, Spaced White and all Ceramic/MOAB-class sends are **worse than 1:25 for eco** → when an opponent buys them it is a strong signal of a rush rather than eco-building [DERIVED].
- An opponent with **COBRA 4-0 Offensive Push** gets "next tier of Bloons … available to send 1 round earlier than normal" ([DATA] tower description; [WIKI] Offensive Push). Subtract 1 from the next locked tier's round when that upgrade is on the field.

### 1.2 Bloon properties — [DATA] `BloonDefinitions/*.bloon`

| Bloon | HP (layers) | RBE | Speed ×(base 70) | Children | Damage immunities | Status immunities (notable) |
|---|---|---|---|---|---|---|
| Red | 1 | 1 | 1.0 | – | – | – |
| Blue | 1 | 2 | 1.4 | Red | – | – |
| Green | 1 | 3 | 1.8 | Blue | – | – |
| Yellow | 1 | 4 | 3.2 | Green | – | – |
| Pink | 1 | 5 | **3.5** (fastest) | Yellow | – | – |
| Black | 1 | 11 | 1.8 | 2 Pink | **Explosive** | – |
| White | 1 | 11 | 2.0 | 2 Pink | **Ice** | Ice, Permafrost, IceShards |
| Zebra | 1 | 23 | 1.8 | Black + White | **Ice, Explosive** | Ice, Permafrost, IceShards |
| Lead | 1 | 23 | 1.2 | 2 Black | **Piercing, Fire** | MoveToPath (cannot be blown back) |
| Rainbow | 1 | 47 | 2.2 | 2 Zebra | – | – |
| Ceramic | **10** | 104 | 2.5 | 2 Rainbow | – (takes extra "Juggernaut" damage) | – |
| MOAB | **200** | 616 | 1.0 | 4 Ceramic | (takes "MOABMauler" damage) | Slow, Ice, Glue, Napalm, Regen, Camo, MoveToPath, TempestTornado, Stun, Permafrost, IceShards, ViralFrost, AbsoluteZero |
| BFB | **700** | 3164 | 0.25 | 4 MOAB | same as MOAB | same as MOAB |
| ZOMG | **4000** | 16656 | 0.18 | 4 BFB | same as MOAB | same as MOAB; since 6.23 cannot be slowed below 50 % of its speed (except Cripple MOAB / Bloon Snipe) [OFFICIAL] |

Every non-MOAB bloon is immune to the `Juggernaut`, `MOABMauler` and `Foam` damage types except where noted:
Ceramic takes Juggernaut damage, Lead takes Foam damage (Engineer Cleansing Foam). These are bonus-damage tags, not
the main way to pop them [DATA].

Late-game ramp: `DifficultyBloonSpeedRound` 31, `DifficultyMOABHealthRound` 31, `DifficultyMOABFullStrengthRound` 30,
`DifficultyBloonSpeedIncreasePerRound` 0.2, `DifficultyMOABHealthIncreasePerRound` 0.4 ([DATA] Default.mode).
The exact formula is unknown. 3.9.1 notes say "Bloon speed ramping increased" / "MOAB health ramping increased" ([WIKI] 3.9 page).
Whether *sent* MOABs have reduced health before round 30 (as in Flash, where they have half health until round 31) is an open question on the wiki (W-SEND research note); the key name `DifficultyMOABFullStrengthRound` suggests something similar exists here [DERIVED, unverified].

### 1.3 Natural rounds (what the defender faces regardless of sends) — [DATA] `Default.rounds`

The round index in the file is the in-game round (the `Hint` field is the old BTD5 round it was derived from).
Community rush timings line up with these indexes (e.g. "round 16 zebra and regrow zebra, round 22 ceramic", [COMMUNITY-1] T6; "Before round 27: Bloonjitsus for MOABs", [COMMUNITY-1] T3).

| Rd | Contents (C = camo, R = regrow) | | Rd | Contents |
|---|---|---|---|---|
| 1 | 20 red | | 23 | 25 rainbow, 200 pink, 8 lead |
| 2 | 20 red, 5 blue | | 24 | 12 ceramic, **70 pink [C]** |
| 3 | 25 blue, 5 red | | 25 | 30 rainbow (10 [R]), 18 ceramic, 20 zebra, 343 green |
| 4 | 25 blue, 5 green, 20 red | | 26 | 20 ceramic, 18 rainbow [R] |
| 5 | 30 green | | 27 | **80 pink [C], 3 MOAB** (first natural MOABs) |
| 6 | 2 yellow, 12 green, 10 blue, 10 red | | 28 | 1 MOAB, 40 ceramic |
| 7 | 100 red, 4 yellow, 23 green | | 29 | 4 MOAB, 40 rainbow |
| 8 | 20 red, 3 pink, 12 green, 5 yellow | | 30 | 50 ceramic, **28 lead [C]** |
| 9 | 22 yellow [R] | | 31 | 150 zebra [R], 5 MOAB |
| 10 | 10 green, 8 yellow (5 [R]), 7 pink | | 32 | 122 ceramic, 75 lead |
| 11 | 26 pink | | 33 | 100 zebra, 70 rainbow, 50 ceramic, 3 MOAB, 2 BFB |
| 12 | **1 green [C]**, 20 green | | 34 | 10 MOAB, 15 ceramic |
| 13 | 31 yellow [R] | | 35 | 60 lead, 70 ceramic [R] |
| 14 | 45 yellow, 45 green, 55 blue, 120 red | | 36 | 10 MOAB, 30 ceramic |
| 15 | 25 yellow, 12 pink [R] | | 37 | 9 MOAB, 2 BFB |
| 16 | 20 zebra (2 [R]) | | 38 | 3 BFB, 28 lead, 4 MOAB |
| 17 | **20 yellow [C]** | | 39 | 14 MOAB, 5 BFB |
| 18 | 25 white, 5 rainbow, 35 pink | | 40 | 500 rainbow [R], 7 BFB |
| 19 | 20 black, 27 white (**7 [C]**), 15 lead, 10 zebra | | 41 | 9 BFB |
| 20 | 10 black, 10 white, 20 lead, 20 zebra, 18 rainbow | | 42 | 150 ceramic, 30 MOAB |
| 21 | 60 black, 60 zebra | | 43 | 1 ZOMG |
| 22 | 10 rainbow, 7 ceramic | | | |

Implication [DERIVED]: the defender needs camo detection by **round 12** (one leak) and real camo DPS by **round 17**
(20 camo yellows) even with zero camo sends; lead popping by **round 19**; MOAB DPS by **round 27**.
Against a COBRA 2-0 (Bloon Adjustment: "Every 5th neutral Bloon on opponent's side is randomly given regen, camo or +1 rank (Max Ceramic)", [DATA]) natural rounds can contain camo/regrow bloons **before** round 12/8 — camo detection must come earlier.

---

## 2. Rush catalogue

Format per rush: **when** (earliest in-game round), **cost**, **eco trade-off**, **why it works**, **standard answers + timing**, **sources/confidence**.

### 2.1 Early grouped spam (reds/blues R2, grouped blues R4, greens R6, yellows R8)
- **When:** R2 (reds/spaced blues), R4 (grouped blues), R6 (grouped greens), R8 (grouped yellows). [DATA]
- **Cost / eco:** these *are* the eco sends: +1 eco per $25 [DATA]. Attacker loses nothing long-term; spending $100–$400 per round on them is standard eco play (see T6/T10). So early spam is "free" pressure.
- **Why it works:** tight spacing (0.06–0.1 s) means single-target towers leak; yellows have speed 3.2 [DATA]. Tutorial: "Bomb towers are great for grouped Bloons" [DATA hints.json].
- **Answers:** cheap pierce/area: Dart 0-2/0-3 (Triple Darts), Tack Shooter, Boomerang 2-0 Glaive, Bomb Tower, Apprentice Fireball (0-1), Spike Factory, Ice 2-0; Red Hot Spikes power as emergency.
  - Placing towers at track crossings/corners ([DATA] game tip "Place towers at track intersections and corners for maximum popping").
  - Community openers: "Dart monkeys with farms = huge profit and cheap and easy defense" ([COMMUNITY-2] T10, T13); Triple Darts by R1–3 and ~4 of them before R10 against aggressive opponents ([COMMUNITY-1] T11, 2018).
- **Timing requirement:** defence must already be placed — grouped sends spawn in < 1 s [DATA].

### 2.2 Spaced pink rush (R4)
- **When:** R4 (Spaced Pink, $42, +1.7 eco) [DATA]; Grouped Pink at R10 ($90, 0.05 s spacing — the densest send in the game) [DATA].
- **Why:** pink is the fastest bloon (×3.5) [DATA]. Players asked NK to nerf the R4 spaced pink because it beats under-built defences ([COMMUNITY-1] T12, 2018).
- **Answers (community, T12, 2018):** two Glaive Ricochet boomerangs or two Lightning-bolt apprentices, a bomb, a Ninja 2-1, 1–2 ice towers, a Triple Dart on Strong/Last, or simply a second cheap tower; Red Hot Spikes "save them unless needed and round 4 is where you should use them" ([COMMUNITY-1] T12).
- **Timing:** must be covered from R4 onward; pinks cross most maps very quickly.

### 2.3 Explosive-/ice-immune layers: black (R6), white (R8), zebra (R11/R13)
- **When:** Spaced Black R6, Spaced White R8, Spaced Zebra R11, Grouped Black R12, Grouped Zebra R13 [DATA].
- **Why:** Black and Zebra are immune to Explosive (Bomb, Mortar, Ace pineapples, Cannon Ship, Ballistic Missile, Hydra Rockets); White and Zebra are immune to Ice/freeze [DATA]. The tutorial itself teaches "Black Bloons are resistant to explosions, so send a few to get past their bomb tower" [DATA hints.json].
- **Eco:** spaced black/zebra are 1:25 eco sends with the best RBE per dollar among early sends (55 RBE/$100) [DATA/DERIVED] — strong "free" pressure against bomb/mortar/ice loadouts.
- **Answers:** any non-explosive, non-ice popper with pierce: darts, tacks, boomerangs, apprentices, ninjas, sniper, dartling, super monkey; Bomb 4-0 (Bloon Impact stun) "handles black and zebra" ([COMMUNITY-1] T6 — the stun, not the blast, presumably); Monkey Village 0-3 MIB "Allows all nearby towers to pop all bloon types" [DATA] (lets bombs/ice hit them).

### 2.4 Regrow rushes (R8+)
- **When:** regrow unlocks R8 ×1.8 cost [DATA]. Classic early example: **boosted regrow grouped yellows at R8** ([COMMUNITY-1] T1, 2017).
- **Eco:** the 1.8× premium buys **no extra eco** (eco value is the base send's) [DERIVED from the eco column being per-send]. 2019 guide: "Don't send a regrow bloon first; regrow costs 65%+ more" ([COMMUNITY-1] T6, outdated %).
- **Why:** regrowing layers punish spread-out / low-DPS defences. Official tutorial: "Regen Bloons can be dangerous to players who cluster their defenses in one spot" [DATA hints.json]; game-over tip "Pop Regen Bloons fast to stop them regrowing" [DATA].
- **Answers:** burst DPS + pierce at one choke; **Engineer 3-0 Cleansing Foam** removes regen (and camo) and pops leads [DATA]; Monkey Acid / corrosive glue track powers; ice/glue to hold them in DPS.
- **Power synergy for the attacker:** Camo Regrow Efficiency (−40 % on camo/regrow upgrade cost, 15 s, 3 uses) [DATA; OFFICIAL 6.9 buff 25%→40%].

### 2.5 Lead rushes (spaced R10, grouped R15)
- **When:** Spaced Lead R10 ($90, +3.6, interval 1.35 s since 6.23); Grouped Lead R15 ($200, +6 — slightly worse than 1:25) [DATA, OFFICIAL 6.23].
- **Why:** Lead is immune to Piercing and Fire damage and can't be blown back [DATA]; and it pops into **2 Blacks** (explosive-immune) [DATA] — so a pure-explosive answer needs a follow-up.
- **Typical targets (community):** Engineer 3-0 → grouped lead rush; Dartling 0-2 / Heli 3-2 → "boosted all-out yellow rush or grouped lead rush"; Sniper 2-2 weak vs grouped leads; Boomerang 2-4 → "send one spaced lead, wait out the turbo boost, then send more leads" ([COMMUNITY-1] T2, 2018). "Leads: tap one lead bloon, then spam white or pink bloons" ([COMMUNITY-1] T6, 2019 — i.e. force the expensive lead answer, then flood).
- **Lead poppers [DATA]:** Bomb (Explosive), Mortar (Explosive), Apprentice (base bolt is Plasma), Sniper 1-0 FMJ, Boomerang 0-2 Red Hot Rangs, Spike Factory 2-0 White Hot Spikes, Dart 4-0 Juggernaut, Tack 4-0 Ring of Fire, Ninja 0-3 Flash Bomb, Buccaneer 0-3 Cannon Ship, Dartling 0-2 Depleted Bloontonium / 3-0 Laser Cannon, Heli 3-0 Razor Rotors, Ace 0-1 Pineapple, Sub 0-3 Ballistic Missile, Engineer 3-0 Cleansing Foam, Super Monkey 2-0 Plasma, Bloonchipper 2-0 (sucks lead), Village 0-3 MIB (grants all-type popping), powers Red Hot Spikes / Lightning / Juggerlanche / Mega Pineapples (Plasma/Explosive) [DATA].

### 2.6 Camo rushes (R12+) — camo pinks, camo leads, camo regrow
- **When:** camo unlocks R12 (×2.2) [DATA]. Note: a 2018 post says "Round 10: send camo leads ASAP vs 4-0 Dart" (T2) — inconsistent with the R12 unlock (camo has been R12 in data/wiki); treat as imprecise.
- **Patterns (community, all single-source, 2016–2021):**
  - "If the opponent has no camo detection, send a grouped camo pink rush" at R12 ([COMMUNITY-1] T2).
  - Camo leads vs COBRA users ("usually very vulnerable to camo leads") and vs 4-0 Darts ([COMMUNITY-1] T2).
  - Camo ceramics or regen rainbows beat an Apprentice "unless its a 0-3 or higher" ([COMMUNITY-1] T2).
  - Ninja 0-3 / Buccaneer 0-3: grouped camos ([COMMUNITY-1] T2).
  - Farm-heavy players have "a severe weakness to rushes of camo bloons" ([COMMUNITY-1] T10).
- **Why it works:** many strong towers have **no camo** until a specific upgrade — notably **Super Monkey has no camo detection until 4-0 Temple** [DATA], and Bomb/Mortar/Tack/Sniper/Ice/Glue/Cobra need upgrades or a Village 0-2.
- **Answers + timing:** see `counters.md` §1 (camo row). Cheapest instant camo: Dart 2-0 ($90+$160), Dartling/Ninja/Spike Factory base, Sniper 0-2 ($300), Buccaneer 0-2 ($250), Apprentice 0-2 ($500), Ace 0-2, Heli 0-2 ($300), Chipper 0-1 ($300) [DATA]. Map-wide fixes: Village 0-2 Radar ($1600 + base $1250), Mortar 0-3 Signal Flare (de-camos), Engineer 3-0 Foam (de-camos), Sub 3-0/4-0 (reveal/remove camo) [DATA]. Power: **Camo Shred** (tower power; towers see and deal more damage to camo for 20 s, 3 uses) [DATA].
  - The game's own hints: "Camo-lead Bloons are vicious! Try Cannon Ship Buccaneers or Flash Bomb Ninjas"; "Add a Radar Scanner Village to Bomb Towers"; "Monkey Sense Apprentices or White Hot Spike Factories" [DATA hints.json — written for BTD5 but the towers exist here].

### 2.7 The "round 13 rush" (grouped zebras / grouped rainbows, usually regrow + Bloon Boost)
- **When:** R13 — Grouped Zebra ($220) and Grouped Rainbow ($550) both unlock [DATA]. This is the most frequently cited rush timing ([COMMUNITY-5]: T1, T2, T5, T10, T11).
- **Cost:** "Round 11 and 12 save up a lot of money (3.5k) and at round 13 boost bloons and send regen zebras or rainbows" ([COMMUNITY-1] T1, 2017). A 2018 guide sizes defence against "$4,000" and "$11K" rainbow pushes ([COMMUNITY-1] T11). Five queued regrow grouped rainbows = 5 × $990 = **$4,950** for 705 RBE (regrowing) [DERIVED].
- **Eco trade-off:** Grouped Rainbow gives only +3 eco per $550 (1:183) and Grouped Zebra +6 per $220 [DATA] → the attacker gives up most of the eco a normal $3.5k–5k spend would buy (≈ +140–200 eco) [DERIVED]. Farm players often **sell farms** to fund it ("Sell Banana Farms (and save up money beforehand) and rush Rainbows or Zebras", [COMMUNITY-2] T10, T11). If the rush fails "sell 1 or 2 farms and rush again with no boost" (T1).
- **Why:** rainbows (speed 2.2) split into 2 zebras (explosive+ice immune) → 4 black + 4 white; 47 RBE per bloon [DATA].
- **Answers (community):** Monkey Ace 2/3 "can stop round 13 rushes, even the camo ones" ([COMMUNITY-1] T5, 2016); dart monkeys "can defend R13 rush" ([COMMUNITY-1] T5); Bloonchipper "helps vs round 13 because bloons inside it don't move" ([COMMUNITY-1] T5); three 2-2 Apprentices for a $4k push, five + a 2-2 Glue for $11k, or a Triple Dart upgraded to 2-4 Fan Club with the ability ([COMMUNITY-1] T11, 2018). Mortar 0-3 is beaten by a R13 regen rainbow rush ([COMMUNITY-1] T2).
- **Timing requirement [DERIVED]:** have the counter *placed* by the start of R13 if the opponent banked ≥ ~$3k during R11–12 (bank size is visible indirectly only through their sends/towers — see `mechanics_tips.md` on scouting).

### 2.8 Ceramic rushes (spaced R15, grouped R18; regrow/camo ceramics)
- **When:** Spaced Ceramic R15 ($300, 0 eco), Grouped Ceramic R18 ($450, **−5** eco) [DATA].
- **Eco:** zero/negative — a pure attack spend [DATA].
- **Why:** 10 HP shell + 104 RBE + speed 2.5 [DATA]; camo+regrow ceramic costs $1,188 (spaced) each [DERIVED]. A player reported an AI (Professor Evil) "Round 14 he sent a million ceramic camo regens" ([COMMUNITY-1] T7 — scripted AI, not PvP).
- **Answers:** ceramic-bonus damage (Dart 4-0 Juggernaut, Spike Factory 3-0 Spiked Ball, Juggerlanche power) [DATA]; Sniper 3-0 Deadly Precision "erases 30 layers … enough to destroy a ceramic" [DATA]; Mortar 3-0/4-0 multi-layer [DATA]; Sub 0-3 Ballistic Missile "extra damage to Ceramic and MOAB class" [DATA]; Bloonchipper 2-0 sucks ceramics [DATA]; slow them: "Slow Ceramic Bloons with Ice or Glue so other towers strip their layers" [DATA hints.json]; Cleansing Foam strips regrow/camo [DATA]. Community: Super Monkey 2-x/3-x "before round 32 (packed ceramics)" ([COMMUNITY-1] T3, Defense mode).

### 2.9 MOAB-class rushes (MOAB R18/R20, BFB R20/R22, ZOMG R22/R24)
- **When / cost / eco [DATA]:** Spaced MOAB R18 $1,500 −24; Grouped MOAB R20 $1,500 −56; Spaced BFB R20 $2,500 −100; Grouped BFB R22 $2,500 −140; Spaced ZOMG R22 $9,000 −400; Grouped ZOMG R24 $10,000 −450.
- **Eco trade-off:** the only sends that *lower* income; but income can't drop below $0 [DATA `MinGiveCashAmount` 0]. Farms keep paying, so farm players can MOAB-spam without losing their farm income: "Farms also allow you to send MOABs since you will still get money from farms while your income drops to 0" ([COMMUNITY-2] T10). **Budget Bloons** (eco power) halves send cost *and* the negative eco penalty for 15 s, 2 uses [DATA].
- **RBE efficiency:** BFB 126 RBE/$100, ZOMG 166–185 RBE/$100 vs ≤ 55 for anything else [DATA/DERIVED] — late game, MOAB-class sends are the most damage per dollar.
- **Boosting powers for the attacker [DATA]:** MOAB Boost (+50 % speed 15 s), Beefy MOABs (+50 % HP 20 s), Turbo MOABs (next 2 MOAB-class +75 % speed 20 s; carried to children since 6.2 fix), Empowered MOABs (+35 % HP and speed 15 s). Budget Bloons for volume.
- **Answers [DATA unless noted]:**
  - Bomb 0-3 MOAB Mauler ($900, ×10 vs MOAB-class), 0-4 MOAB Assassin ability (1,000 dmg since 4.9 [OFFICIAL]).
  - Sniper 4-0 Cripple MOAB (immobilises; damage 45 since 6.17), 3-0 Deadly Precision.
  - Bloonchipper 3-0 Super Wide Funnel (MOAB & BFB), 4-0 Omni-Shredder (ZOMG); Supa-Vac does not affect ZOMGs (4.1).
  - Spike Factory 0-3 MOAB-SHREDR, 0-4 Spike Storm; Glue 3-0/0-3 glue MOABs (40 % slow, 6.6/6.12 [OFFICIAL]); Ninja 4-0 Bloonjitsu (T3: "Before round 27: Add Bloonjitsus for MOABs"); Ninja 0-4 Sabotage Supply Lines (−40 % speed since 6.23).
  - Super Monkey ("the best tower in game is Super Monkey", [COMMUNITY-2] T3, T5 — 2016; also "useless for the first 20 rounds", T5), Sun God/Robo/Tech Terror.
  - Sub 0-4 First Strike ("Destroys up to a ZOMG in one go"); Buccaneer 0-4 Monkey Pirates; Mortar 0-4 Artillery Battery (stuns everything incl. MOABs, +36 MOAB damage on activation since 6.20); Ace 0-4 Ground Zero (destroys all bloons and damages MOAB class); Dart 0-4 Fan Club ("can be overwhelmed by BFBs and ZOMGs", T5).
  - Powers: **Bloon Snipe** (5 uses: instantly destroys the strongest bloon on your side — 1e9 Plasma damage, [WIKI]); Big Bloon Beatdown (×2 MOAB damage 22 s, 4 uses), Big Bloon Buster (×3, 18 s), Big Bloon Slow (−60 % speed 15 s); Spike Storm; Exploding Mega Pineapples (15 uses); Shield (one use, blocks 200 RBE at every exit since 6.12). Saving Red Hot Spikes for a MOAB "can save 100+ lives" ([COMMUNITY-1] T12).
  - **Do not send MOABs into COBRA 0-4 Misdirection** — it "Moves highest Bloon in range to your opponent … (Max BFB)" [DATA]; "Don't send moabs at a cobra user" ([COMMUNITY-1] T2).

### 2.10 Power-boosted rushes (any round) — attacker's tools [DATA PowerDefinitions]
| Power | Effect | Uses | Notes |
|---|---|---|---|
| Bloon Boost | sent bloons +20 % speed 12 s | 3 | default |
| Improved Bloon Boost | +40 % 12 s | 3 | |
| Long Boost | +25 % 20 s | 3 | |
| Super Bloon Boost | +50 % 10 s | 3 | was +60 % before 6.7 |
| Quick Shot | next 8 non-MOAB sent bloons +100 % speed | 3 | |
| Crowded Bloons | spawn rate +50 % 15 s | 3 | |
| Jam Packed | +15 % speed, 2× spawn rate 10 s | 2 | uses cut 3→2 in 6.6 |
| Upgrade Bloons | next 15 spawned bloons +1 rank (max Rainbow) | 3 | stacking exploit ("round 4 rainbows") fixed in 6.1 [OFFICIAL] |
| Camo Regrow Efficiency | camo/regrow upgrades −40 % for 15 s | 3 | 25→40 % in 6.9 |
| MOAB Boost / Beefy / Turbo / Empowered MOABs | see §2.9 | 3 | |
| Budget Bloons (Eco) | sends −50 % cost and −50 % negative eco 15 s | 2 | 3→2 uses in 6.6 |

Sabotage powers used to open a rush window [DATA]: Slow / Long Slow / Extra Slow (−15/−15/−25 % attack speed), Tower Blindness (−60 % range 12 s), Cripple (−25 % pierce/speed/range 8 s), Knock Out (one tower off 8 s; also disables Village buffs since 6.5 [OFFICIAL]), Team Tower Stun (all towers 1.8 s, 2 uses), Deactivated Abilities (15 s), Power Lock (10 s), Sell Freeze (no selling 12 s — blocks sell-to-defend), Eco Nerf / Eco Choke / Price Gouge (+50 % tower cost 15 s).
Community (2019): "Combining a hard-to-counter send with a sabo power … You can't defend against it at all"; "It is literally who presses the button first" ([COMMUNITY-3] T8 — opinion; several sabotage powers were nerfed afterwards, see `patch_history.md`).

### 2.11 COBRA pressure (natural-wave rush)
- COBRA 2-0 Bloon Adjustment (every 5th natural bloon gains regen/camo/+1 rank up to ceramic), 0-2 Attrition (steal 2 lives every 15 s in Assault), 0-4 Misdirection [DATA].
- "with 2-0 COBRAs, you will be getting a spam of natural regen camo rainbows, ceramics and zebras at round 20"; "Put pressure on COBRA users early in the game … Spaced bloons get shredded because cobras remove two layers per shot" ([COMMUNITY-1] T2, 2018). "Earn about 1k–2k eco, then spam 2/0 cobras until the regen ceramics overwhelm the opponent … a 4/2 mortar setup" stops it ([COMMUNITY-1] T4, 2016).

---

## 3. Round-by-round "must already defend" checklist [DERIVED from §1–2; verify in-game]

| By start of round | Threat that becomes possible | Minimum answer that must already be on the field / in hand |
|---|---|---|
| 2 | grouped reds, spaced blues | 1–2 pierce towers at a choke |
| 4 | **spaced pinks** (fast), grouped blues | 2nd tower or pierce upgrade; keep Red Hot Spikes for this window if weak (T12) |
| 6 | **spaced blacks** (explosive-immune), grouped greens | non-explosive pierce if loadout is bomb/mortar-heavy |
| 8 | grouped yellows, **spaced whites** (freeze-immune), **regrow** modifier | burst DPS; non-ice popper |
| 10 | **spaced leads**, grouped pinks | at least one lead popper covering the path |
| 11 | spaced zebras, grouped whites | non-explosive + non-ice coverage |
| 12 | **camo** modifier; grouped blacks; spaced rainbows; natural camo green | camo detection on the path (natural R12 has a camo) |
| 13 | **grouped zebras / grouped rainbows** (the classic boosted regrow rush) | counter sized to the opponent's bank (~$3.5k+ per T1/T11) |
| 15 | grouped leads, spaced ceramics | lead DPS with pierce; ceramic damage |
| 17 | natural 20 camo yellows | real camo DPS |
| 18 | **spaced MOAB**, grouped ceramics | MOAB DPS ≥ 200 HP before exit, or Bloon Snipe/spikes in hand |
| 20 | grouped MOAB, **spaced BFB** | BFB answer (700 HP shell) |
| 22 | grouped BFB, **spaced ZOMG** | ZOMG answer (4000 HP) — or a Snipe charge |
| 24 | grouped ZOMG | multiple ZOMG answers |
| 27+ | natural MOABs every round; ramping MOAB HP/speed from ~R30 | scale DPS, not just cover |

Subtract one round from the *next* tier when the opponent has COBRA 4-0 Offensive Push on the field [DATA].

---

## 4. Contradictions / outdated points
- **Camo price:** tutorial text says 3×, data/wiki say 2.2× (3× is Flash). Use 2.2×.
- **Camo at R10?** T2 (2018) mentions camo leads on R10; data, wiki, T3 and T7 put camo at R12. Use R12 (and earlier only via COBRA 2-0 on natural bloons).
- **Grouped ZOMG eco:** −1500 → −600 (4.1) → −900 (4.3) → −450 (6.14). Current −450 [DATA, OFFICIAL]. Any guide quoting large ZOMG penalties is outdated.
- **Supa-Vac / Super Wide Funnel vs ZOMG**: no longer affect ZOMG since 4.1; Omni-Shredder (since 6.20) does.
- **Glue vs MOAB:** pre-6.6 guides say glue is useless vs MOABs; since 6.6 Glue 3-x/x-3 can glue MOABs.
- Community sources are 2016–2021; none found for 2023–2026 PvP meta (see Gaps).

## 5. Sources
- [DATA] installed game files, `game_data/Assets/JSON/` (v6.24): `GameModeDefinitions/Default/Default.mode`, `Default.rounds`, `Modes/Assault.mode`, `Modes/Speed.mode`, `BloonSetDefinitions/*.bloonset`, `BloonDefinitions/*.bloon`, `PowerDefinitions/*.power`, `TowerDefinitions/*.tower`, `UpgradeDefinitions/*.upgrades`, `WeaponDefinitions/*/*.weapon`, `hints.json`.
- `S-NEWS` Steam news API for app 444640 (full official patch notes 2016-04-20 → 2026-06-03): https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=444640 (retrieved 2026-10-09); announcements page https://steamcommunity.com/app/444640/announcements/
- `W-SEND` https://www.bloonswiki.com/Bloon_send (retrieved 2026-10-09)
- Wiki update pages: https://www.bloonswiki.com/Update_history:Bloons_TD_Battles_(multiplatform)/Version_4.1 , …/Version_3.9 , …/Version_6.23 etc.
- Wiki Bloon Snipe: https://www.bloonswiki.com/Bloon_Snipe ; Offensive Push: https://www.bloonswiki.com/Offensive_Push ; multiplatform overview: https://www.bloonswiki.com/Bloons_TD_Battles_(multiplatform)
- T1 Ragey, "How to get tier 4 everything in 1 day", 2017-01-20: https://steamcommunity.com/app/444640/discussions/0/143388132201407468
- T2 "Remove/nerf agent monkeys" (fluff's counter list), 2018-11-08: https://steamcommunity.com/app/444640/discussions/0/1750106661703079692
- T3 "Defence mode", 2016-06-05 (Defense mode, partly applicable): https://steamcommunity.com/app/444640/discussions/0/357287935555657830
- T4 "Any good Combos?", 2016-06-13: https://steamcommunity.com/app/444640/discussions/0/357288572126937602
- T5 "The best Towers?", 2016-04-23/24: https://steamcommunity.com/app/444640/discussions/0/364039785158894061
- T6 mrstream2guy guide, 2019-08-10: https://steamcommunity.com/app/444640/discussions/0/1640919103680811598
- T7 "Why does Professor Evil have 99k HP?", 2021-06: https://steamcommunity.com/app/444640/discussions/0/3078754800917190945
- T8 "Powers have ruined the game", 2019-07/2020-01: https://steamcommunity.com/app/444640/discussions/0/1642043096902767445
- T10 "Why do people use the banana farm so much?", 2017-01/02: https://steamcommunity.com/app/444640/discussions/0/143388344303948020
- T11 Gleba, "How to defend Rainbow Rushes. Pro Guide", 2018-05-10 (a reply called it "terrible" — low confidence): https://steamcommunity.com/app/444640/discussions/0/2828702372992372550
- T12 "Nerf Spaced Pink Bloons send", 2018-02: https://steamcommunity.com/app/444640/discussions/0/1700542332316448284
