# BTD Battles (multiplatform / Steam): openings, eco and build orders (Assault)

Compiled 2026-10-09. Same conventions as `meta_loadouts.md`: **(a)** widely agreed, **(b)** single source, **(c)** outdated (pre-v6.19, or contradicted by later patches). Source keys are resolved in `sources.md`.

> **Biggest gap.** No public, current (2024–2026), round-by-round build order from a top player was found in text form. The detailed round-by-round orders below come from 2016–2018 guides and the community fandom wiki (flagged {{Outdated}} by the wiki itself). Current top players (lokeshFPS, ZigZagPower, Asian Sensation) publish video only. lokeshFPS's "detailed eco numbers" sit behind a paid Discord [Y-OmuA]. Use the old orders as **priors to be re-tuned by simulation**, not as ground truth.

---

## 1. Economy mechanics (factual, not opinion)

| Mechanic | Value | Source |
|---|---|---|
| Starting income | $250 every 6 s ($500 in Bananza) | [S-ECOFARM] (2017), [S-SAFE] (2016), [F-STRAT] |
| Income payout interval | every 6 seconds | [F-STRAT] "Compounding your Income" (2014 chart, Dire Storm) |
| Send break-even | most eco sends repay their cost in ~150 s ("2m30s") | [F-STRAT] (2014). Confirmed by current send data: eco/cost = 0.04 for every red–rainbow send, so cost / eco × 6 s = 150 s [W-SENDMOD] |
| Send queue limit | 5 queued sends (mobile/multiplatform; 6 in Flash) | [W-SEND] |
| Modifiers | Regrow ×1.8 cost (from round 8); Camo ×2.2 (from round 12) | [W-SEND] |
| Farms | pay per round, not per time. Popping natural bloons faster ("anti-stall") ends rounds sooner, which helps farm users and hurts per-6s eco users | [F-STRAT] "Defending yourself against the Aggressor" (old, (c), but the mechanic is still referenced: 2026 videos discuss "anti-stalling" [Y-utGK], [Y-xRC8], [Y-q4xP]) |
| Eco powers | Eco Boost: +4 × round; Improved: +5 × round; Super: +6 × round (all nerfed by −1 × round in v6.20, 2024-03-11). Copy Eco capped at $550 | [W-620], [W-ECOBOOST] |
| Farm base-price history | $1100, then $1200 (v6.6) [F-VER], then back to $1100 (v6.23, 2025-10-06) [W-623]. Guides written between those versions quote $1200 | [F-VER], [W-623] |

### 1.1 Send table (multiplatform), from bloonswiki `Module:BTDB bloon sends` (`main_m`)

Payback = cost / eco × 6 s. "Data round" is the module/game-data `UnlockRound` field.

| Send | Qty | Data round | Cost | Eco | Spacing (s) | Payback (s) |
|---|---|---|---|---|---|---|
| Grouped Red | 8 | 1 | 25 | +1 | 0.1 | 150 |
| Spaced Blue | 6 | 1 | 25 | +1 | 0.33 | 150 |
| Spaced Pink | 3 | 2 | 42 | +1.7 | 0.5 | 148 |
| Grouped Blue | 6 | 2 | 42 | +1.7 | 0.1 | 148 |
| Spaced Black | 3 | 4 | 60 | +2.4 | 0.6 | 150 |
| Grouped Green | 5 | 4 | 60 | +2.4 | 0.08 | 150 |
| Spaced White | 4 | 6 | 90 | +3 | 0.5 | 180 |
| Grouped Yellow | 5 | 6 | 75 | +3 | 0.06 | 150 |
| Spaced Lead | 2 | 8 | 90 | +3.6 | 1.35 | 150 |
| Grouped Pink | 3 | 8 | 90 | +3.6 | 0.05 | 150 |
| Spaced Zebra | 3 | 9 | 125 | +5 | 0.54 | 150 |
| Grouped White | 3 | 9 | 125 | +5 | 0.1 | 150 |
| Spaced Rainbow | 1 | 10 | 150 | +6 | 1.0 | 150 |
| Grouped Black | 3 | 10 | 150 | +6 | 0.1 | 150 |
| Grouped Zebra | 3 | 11 | 220 | +6 | 0.1 | 220 |
| Grouped Rainbow | 3 | 11 | 550 | +3 | 0.12 | 1100 |
| Spaced Ceramic | 1 | 13 | 300 | 0 | 1.0 | n/a |
| Grouped Lead | 4 | 13 | 200 | +6 | 0.2 | 200 |
| Spaced MOAB | 1 | 16 | 1500 | −24 | 5.0 | drains |
| Grouped (FC) Ceramic | 1 | 16 | 450 | −5 | 0.2 | drains |
| Spaced BFB | 1 | 18 | 2500 | −100 | 4.0 | drains |
| Grouped (FC) MOAB | 1 | 18 | 1500 | −56 | 0.5 | drains |
| Spaced ZOMG | 1 | 20 | 9000 | −400 | 6.0 | drains |
| Grouped (FC) BFB | 1 | 20 | 2500 | −140 | 0.6 | drains |
| Grouped (FC) ZOMG | 1 | 22 | 10000 | −450 | 1.0 | drains |

**Round-numbering warning.** Community sources consistently give yellows/regrow at round 8, grouped pinks/leads at 10, camo at 12, rainbows/zebras at 13, ceramics at 15, MOAB at 18, BFB at 20 and ZOMG at 22 [F-STRAT], [S-ECOFARM]. The data `UnlockRound` is consistently **2 lower** (local `BloonSetDefinitions/YellowGroup1.bloonset` has `"UnlockRound": 6`). This is confirmed by the sibling `rushes.md`: the game mode sets `BloonUnlockRoundOffset` = 2 (0 in Speed mode), so displayed unlock round = file value + 2. All round numbers in this document use the **community/displayed** numbering.

**Derived observations (arithmetic on cited data, not community claims):**

- Every early send has the same eco/cost (0.04), so an eco player's eco rate is bounded by **send throughput**: queue limit [W-SEND] × spacing × quantity. It is not bounded by which bloon type is chosen.
- Grouped pinks (3 × 0.05 s) deliver +3.6 eco in about 0.15 s of queue time. That explains the community claim "Grouped pinks are the best bloons for eco" [S-ECOFARM] (2017) and the "spam pinks" advice [S-SAFE] (2016), [F-STRAT].
- A 2019 commenter disputed the claim on eco/cost alone [S-ECOFARM comment, Dex, 2019-01-10]. The data shows eco/cost is equal, so throughput is the real differentiator.
- Grouped Zebra/Lead are less eco-efficient. Grouped Rainbow and anything ceramic or above are **attack-only** sends.

---

## 2. Two economic archetypes

### 2.1 Farm economy: (a) agreed as the dominant archetype

- Farm appears in the large majority of named top loadouts, 2016–2026 (see `meta_loadouts.md` §3).
- Farm strengths:
  - Farms can be **sold for emergency defense** [F-STRAT] tip 41, [S-DFA] (2016/2023)
  - Farm income is not hurt by the eco-choking sabotage that targets income (inference from power text, see `powers_meta.md`)
  - Anti-stall accelerates farm income [F-STRAT]
- Farm weaknesses:
  - Needs map space [S-ECOFARM] (2017), [S-DFA]
  - Weak early cash leaves you open to early rushes [F-STRAT]
  - Pre-6.x guides: "With farms, you never want to go late game … sell later" [S-ECOFARM] (2017) vs "Banana Farms are arguably better than bloon income, even late game" [S-DFA] (2016/2023). **Conflict; both (c).** In 2026, lokeshFPS refers to "recent farm nerfs" [Y-taPR] (auto-summary, 2026-01-27), but v6.23 (Oct 2025) actually **cut** farm prices [W-623]. The nerf may be in an unindexed 6.23.x hotfix; unresolved (see open questions).

### 2.2 Bloon-send eco ("eco"): (a) agreed viable, especially as a hybrid

- Compounding: each send raises your income, so you send more, and so on. "By Round 20 … your original income may have quadrupled" [F-STRAT] (old, (c)).
- Weaknesses:
  - Low cash early
  - Nothing to sell in an emergency [S-ECOFARM] (2017)
  - Hurt by anti-stall [F-STRAT]
  - Hurt by Copy Eco from opponents ("Meet the Strategy that completely WRECKS eco users", ZigZagPower 2026-06-15, Ninja/Super/Farm + Copy Eco) [Y-PWg5]
- Current eco-centric strategies in 2026 videos:
  - Glue–Mortar–Super eco [Y-taPR]
  - Glue+Super [Y-nyBp], [Y-03_l]
  - Chipper–Glue–Ace ("prioritizing high-income eco production over traditional farming") [Y-T3ps]
- **Hybrid (agreed):** farm players still send early eco and pressure sends. For example: "Before 30 seconds passes, send 2 sets of reds" in a Boomer–Farm–Heli opening [F-STRAT] Strategy 32 (c). Eco players add a farm when space allows [S-DFA comments], [F-STRAT].

---

## 3. Eco-income targets by round (send-eco players)

All of these are **(c) outdated** (2016–2018), but they converge:

| Checkpoint | Target income ($ per 6 s) | Source |
|---|---|---|
| Round 8 | ~$550 ("$550 by Round 8" video title) | TravisGaming (~2016) [Y--0YL] |
| Round 10 | "at least 500 eco" | [S-ECOFARM] (2017) |
| First "pit stop" | 500 eco, then build defense, then send pinks | [S-SAFE] (2016) |
| Rounds 9–13 | 500–620 (550 for newer players) | [S-LATE] (2016/2017) |
| Rounds 14–16 | "grace period to maximise eco" | [S-LATE] |
| Rounds 17–20 | 850–1,200 | [S-LATE] |
| Round 18 (Snowy Castle, Boat–Ice–Village) | 1,000–1,100 | [F-STRAT] ("March 2018") |
| "Decent" income for a rush-oriented player | $1,000–2,500 | [F-STRAT] Tips #4 |
| Late game | 2,500+ then keep sending pinks while building defense | [S-SAFE] |

**Caveat:** eco powers were nerfed in v6.20 [W-620]. Late-game send/MOAB economics changed with blimp ramping and the v6.23 ZOMG slow floor [W-623]. Re-derive with simulation.

---

## 4. Farm build progression (farm players)

**Consensus of old sources, (a) agreed but (c) dated:**

1. **Round 1:** farm first, before (or immediately after) a single cheap tower.
   - "do NOT buy a tower. Instead, save up $1100, then buy a banana farm … then … a dart monkey and upgrade it to 0/1" [F-STRAT] "New Tournament Strategy (Dart, Farm, Bomb)"
   - "Start with a 0/0 Banana Farm, then a 0/0 Dart Monkey" [S-DFA]
   - Farm 1/0, then 2 sets of grouped reds before 0:30, then a Heli at 0:42 [F-STRAT] Strategy 32 (Boomer–Farm–Heli)
   - Current price: farm base cost is $1100 since v6.23 [W-623]
2. **Rounds 2–7:** buy the minimum defense needed to hold sends; add 1/0 farms and upgrade them to 2/0 (Banana Plantation). Keep ~$1000 in reserve before round 8 for a yellow rush [F-STRAT].
3. **By round 13:** "3–4 2/0 farms" [S-DFA]; "around 4 2/0 banana farms" by R10–12 [F-STRAT]; "around 5" [F-STRAT] DFA variant. Do **not** buy tier-3 farm upgrades yet.
4. **Rounds 15–20 (transition to 4/x):** at ~5 plantations, upgrade one to 3/0. Save ~$4,500 [S-DFA], or $5,000 (ideally $6–7k as a buffer) [F-STRAT]. Then sell four 2/0 farms and buy 4/0 (Banana Research Facility). Get 4/2 "as soon as possible, usually around rounds 18–20" [S-DFA]. "Always keep one plantation to sell for emergencies" [F-STRAT] Strategy 31. The 4/x cost is now $12,500 [W-623]; old guides predate this.
5. **Round 22+:** add more 4/2 farms; "four 4/2 farms let you send infinite ZOMGs if you're not behind in farms" [S-DFA].
6. **Alternative path (Bank/BIA):** "Bank: buy 5 plantations and 1 more bananas. Upgrade more bananas to Valuable Bananas. Sell 4 plantations and buy the bank" [F-STRAT] Strategy 31 (c). Current top players use BIA (`x/4`): Asian Sensation's 2026 videos show "Securing the BIA farm" / "BIA establishment" chapters [Y-lBio], [Y-GIG2]. A 2026 pro series banned "right-side farm upgrades" [Y-YGE], (b).

## 5. Rush calendar: what to defend and what to send

**(a) Agreed.** The same rounds recur across fandom, Steam guides and videos:

| Round | Threat / opportunity | Sources |
|---|---|---|
| 2 | Grouped reds ("GRoD") spam: low-pop towers leak; also eco | [F-STRAT] |
| 4 | Spaced pinks ("PRoD"); mix grouped blues + spaced pinks vs single-target towers | [F-STRAT], [S-DFA] (two 0/3 darts by R4) |
| 6 | Spaced blacks ("BRoD") vs bomb-heavy defense | [F-STRAT] |
| 8 | Regrow yellows/blacks/whites; grouped yellows. "save at least $1000" before R8 | [F-STRAT], [S-ECOFARM] |
| 10 | Regrow leads / grouped pinks. Need lead popping (e.g. Juggernaut "by round 10 or you will easily die to a RLoD") | [F-STRAT] Strategy 19/21 |
| 11 | "Power/energy baiting": spam whites then pinks to force the opponent's Tower Boost, so it is on cooldown at R13 | [F-STRAT] (two strategies), (b)/(c) |
| 12 | Camo leads ("CLoD"): full camo-lead detection needed | [F-STRAT], [S-SAFE] |
| 13 | **Regrow rainbow / regrow zebra all-out** ("RRoD"/"RZoD"); bloon-boosted. On mobile zebras are preferred because rainbow sends got pricier and give little eco (matches send table) | [F-STRAT], [Y-RAn_] (2021), [Y-7mAZ] (Boltrix, 2020), [S-ECOFARM] ("sell all on round 13 … regen zebra rush") |
| 15 | Regrow leads, (camo) regrow ceramics; layered mixes | [F-STRAT] |
| 18 | First MOAB; FC ceramics | [F-STRAT], [S-LATE] |
| 20 | BFB; FC MOABs; "BFB then all-out FC MOABs" | [F-STRAT] (Snowy Castle 2018 note) |
| 22 | ZOMG, FC BFB; classic "round 22 all-out" | [F-STRAT], [S-LATE], [Y-8eWf] (2016), [Y-v2LQ] (2016) |
| 24 | FC ZOMG (mobile) | [F-STRAT] |
| 30–32 | Blimp health/speed ramping begins: "+20% speed and +40% health starting round 32" [F-STRAT]; another mirror says after round 30 [M-MECHA]. **Community conflict.** Game data (`DifficultyBloonSpeedRound` 31, `DifficultyMOABHealthRound` 31, `DifficultyMOABFullStrengthRound` 30; exact formula unknown) is summarised in `rushes.md` | |

**Do-not-rush indicators** (single fandom source, (c)): Big One, Reactor, Dart Storm Ace, Glaive Lord / Bionic Boomer, Laser Cannon, Bloon Impact (send camo instead), Tack/Blade Maelstrom (send camo instead), juggernauts / fan club [F-STRAT].

## 6. When to stop eco / switch from eco to aggression

- **Stop eco before a kill rush.** Because sends take about 150 s to repay, "don't worry about more economy if you are getting ready to send a rush intended to kill" [F-STRAT] (2014; (a) consistent with the current data [W-SENDMOD]).
- **MOAB-class sends drain income** (−24 to −450 per send) [W-SENDMOD]. "MOAB-Class Bloons will practically stop you from earning money … (unless you use farms…)" [F-STRAT]. So blimp rushes are usually funded by **selling farms** at a chosen round ("Sell farms on a good round, say 22 or 13, and rush") [S-ECOFARM] (2017), or by farm income.
- **Late game:** the late-game eco guide keeps ecoing through R20, then builds Sabotage Supply Lines ninjas at ~1,200 eco / R20 [S-LATE] (2016–17, (c)). Pinks remain the eco send at 2,500+ [S-SAFE].
- **Never all-out unless the opponent's defense will fail.** "If you rush all-out but it does not kill your opponent, you will more likely lose" [F-STRAT] Tips #7; also Steam guide comment [S-BEGIN] (2023: "upgrade only when the opponent goes aggressive … expand early … then save and rush at a good moment").
- **Read the opponent.** "If an opponent builds a lot of defense relative to their invasion level, expand; if aggressive, build just enough and counterattack" [S-BEGIN] (2023-10-07, single forum user, (b)).

## 7. Example full build orders (verbatim-summarised; all **(c)**, use as priors)

1. **Dart–Farm–Ace** [S-DFA] (2016, updated 2023):
   - Farm 0/0, then dart 0/0 (farm 1/0 optional)
   - Two 0/3 darts by R4, three by R6, 4–5 (or a catapult) by R8
   - 3–4 2/0 farms by R13
   - 5 plantations, then one to 3/0, save ~$4.5k, sell 4, then 4/0, then 4/2 by R18–20
   - Ace for R13 (Operation Dart Storm) and Ground Zero for ZOMG layers
2. **Dart–Farm–Ace "Tournament Strategy"** [F-STRAT]:
   - Juggernaut (4/x dart, Strong targeting) for R10 leads; 2/3 darts for camo by R12
   - Bait boost at R11; R13 sell 2 farms and bloon-boost regrow zebras
   - Fan Club (2/4) for MOAB/BFB
   - "Once you have 6 of them [4/2 farms], send nonstop ZOMGs"
3. **Boat–Farm–Engineer, round-by-round** [F-STRAT] "JL's Strategy" (map unspecified, mobile, (c)):

   | Round | Action |
   |---|---|
   | R1 | Boat |
   | R2 | Farm 1/0; 6 FC reds + 4 LC blues |
   | R4 | 8 FC blues + 10–15 LC pinks |
   | R5 | Farm 2/0 |
   | R7 | Black sends (≈$300 eco) |
   | R9 | Hidden Engineer 3/0 |
   | R13 | Engineer 4/0; regen lead + FC zebra sends, bloon boost |
   | R15 | ≈$500 eco |
   | R16–17 | Farms 3/0 |
   | R20 | 4/0 farm |
   | R25 | FC ZOMG |

4. **Boat–Ice–Village eco (Snowy Castle, "March 2018")** [F-STRAT]:
   - Tack at the start to speed round 2 (anti-stall vs farmers)
   - Send reds/blues/greens to 500–600 eco while holding with boats
   - 0/2 village ASAP; 2/0 ice for R10 leads; 2/3 ice + village + 2× 1/1 boats by R13
   - ~1,000–1,100 eco by R18; 0/4 boat ability vs BFB; 0/4 ice ability vs FC MOAB follow-up
5. **Wizard–Tack–Farm** [F-STRAT] Strategy 31:
   - 1/0 farm, 0/3 tack, then 2/3 tack by R4; 3× 2/0 farms by R10
   - Wizard (Strong) R10, 2/3 wizard R12
   - R13: Blade Maelstrom vs regrow, Phoenix or a second 2/3 wizard + boost vs camo
   - Bank or Factory path

## 8. What the bot should take from this

These are inferences for planning, not sourced claims.

- Treat **"round 13 all-out"**, **"round 18/20 blimp"** and **"round 22 ZOMG / all-out"** as hard checkpoints. Simulate whether the opponent can be killed, and keep a sell-farms-for-defense reserve.
- Eco sends are break-even at ~150 s, which makes "how many seconds until I want to spend this?" the stop-eco criterion.
- Farm-first openings are the historical default. Verify the round-1 cash budget against current prices (farm $1100 [W-623]).
