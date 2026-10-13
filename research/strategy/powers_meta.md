# BTD Battles (multiplatform / Steam): Battle Powers meta (Assault)

Compiled 2026-10-09. Conventions as in `meta_loadouts.md`: **(a)** agreed, **(b)** single source, **(c)** outdated. **(d)** marks a *derived* note: a mechanical implication read directly from the power's in-game text, not a community claim. Source keys are in `sources.md`.

## 0. Why the powers meta is thin, and what that means for the bot

- **Powers system:** 5 categories (Track, Tower, Bloon, Sabotage, Eco). Each has 1 default power plus 12 unlockable ones (3 paths × 4 tiers). A player brings **3 powers, at most 1 per category**. Uses are limited (1–20) and most have cooldowns [W-POWER].
- **The three top arenas run Boosts Only** (non-club MOAB Pit / BFB Colosseum / ZOMG Superdome) [W-MOABPIT], [W-BFB], [W-ZOMG]. Only Tower Boost, Bloon Boost and Red Hot Spikes are allowed there, 3 uses each, free [G-BOOSTSONLY]. Pro tournaments also commonly use "boost-only mode" [Y-douZ] (2023).
  - Consequence: almost all current top-level footage uses only those three powers. The full-power meta is mostly documented by mid-tier creators, older videos and forum complaints.
- **Boosts Only** (the bot's ruleset) forces Tower Boost, Bloon Boost and Red Hot Spikes, with no energy cost and no global cooldown.
- (ClassicRules; not our scope) ClassicRules enables all powers but charges **Battle Energy** per use, and adds map skips and the random 4th tower roll [G-CLASSIC]. No source discusses energy-budgeting strategy for it; irrelevant to us.

---

## 1. Power reference (current values, bloonswiki infoboxes, retrieved 2026-10-09)

Cooldown (CD) is in seconds. P = path, T = tier.

### Track
| Power | P/T | CD | Uses | Effect |
|---|---|---|---|---|
| Red Hot Spikes | 0/1 | 0 | 3 | 20-pierce spike pile; pops lead and camo; does not expire on its own |
| Better / Even Better / Best Bundles | 1/2–4 | 0 | 3 | 30 / 40 / 50 spikes |
| Spike Storm | 1/5 | 30 | 2 | Covers the whole track in spikes |
| Monkey Glue / Lots of Glue / Monkey Acid | 2/2–4 | 0 | 3 / 2 / 3 | Glue blobs on the track (Acid = Bloon Dissolver glue) |
| Glue Storm | 2/5 | 20 | 2 | Glues every bloon on screen for 3 s |
| Exploding Mega Pineapples | 3/2 | 0 | 15 | Explosive pineapple; does not pop black/zebra [F-POW] |
| Lightning Bolts | 3/3 | 4 | 3 | Lightning tower |
| Juggerlanche | 3/4 | 8 | 2 | Avalanche of juggernauts down the screen |
| Shield | 3/5 | 30 | 1 | Blocks each exit for 200 RBE |

### Tower
| Power | P/T | CD | Uses | Effect |
|---|---|---|---|---|
| Tower Boost | 0/1 | 30 | 3 | +80% attack speed, 12 s (only towers already placed) [W-TB] |
| Range Boost | 1/2 | 30 | 3 | +60% range, +50% attack speed, 20 s |
| Camo Shred | 1/3 | 30 | 3 | Attack speed boost + camo detection + extra camo damage, 20 s |
| Pop Boost | 1/4 | 30 | 3 | Slight speed boost + double pierce, 20 s |
| Damage Boost | 1/5 | 30 | 3 | +1 damage, +20% attack speed, 13 s |
| Improved Towers Boost | 2/2 | 30 | 3 | +100% attack speed, 10 s |
| Long Tower Boost | 2/3 | 30 | 3 | +60% attack speed, 20 s |
| Intense Tower Boost | 2/4 | 30 | 3 | +110% attack speed, 9 s |
| Empowered Towers | 2/5 | 30 | 3 | +85% attack speed, +20% range, 16 s |
| Big Bloon Beatdown | 3/2 | 30 | 4 | ×2 damage to MOAB-class, 22 s |
| Big Bloon Buster | 3/3 | 30 | 3 | ×3 damage to MOAB-class, 18 s |
| Big Bloon Slow | 3/4 | 30 | 3 | MOAB-class 60% slower, 15 s |
| Bloon Snipe | 3/5 | 10 | 5 | Instantly destroys the largest bloon on screen |

### Bloon (offense)
| Power | P/T | CD | Uses | Effect |
|---|---|---|---|---|
| Bloon Boost | 0/1 | 30 | 3 | Sent bloons +20% speed, 12 s (only bloons sent after activation) [W-BB] |
| Crowded Bloons | 1/2 | 20 | 3 | +50% spawn rate, 15 s |
| Jam Packed | 1/3 | 20 | 2 | +15% speed, ×2 spawn rate, 10 s |
| Upgrade Bloons | 1/4 | 20 | 3 | Next 15 bloons +1 rank (max rainbow) |
| Camo Regrow Efficiency | 1/5 | 20 | 3 | Camo/regrow modifier cost −40%, 15 s |
| Improved Bloon Boost | 2/2 | 30 | 3 | +40% speed, 12 s |
| Quick Shot | 2/3 | 30 | 3 | Next 8 non-MOAB sends +100% speed |
| Long Bloon Boost | 2/4 | 30 | 3 | +25% speed, 20 s |
| Super Bloon Boost | 2/5 | 30 | 3 | +50% speed, 10 s |
| MOAB Boost | 3/2 | 30 | 3 | MOAB-class +50% speed, 15 s |
| Beefy MOABs | 3/3 | 30 | 3 | MOAB-class +50% health, 20 s |
| Turbo MOABs | 3/4 | 30 | 3 | Next 2 MOAB-class +75% speed, 20 s |
| Empowered MOABs | 3/5 | 30 | 3 | MOAB-class +35% health and speed, 15 s |

### Sabotage
| Power | P/T | CD | Uses | Effect |
|---|---|---|---|---|
| Slow | 0/1 | 30 | 3 | Opponent towers −15% attack speed, 8 s |
| Long Slow | 1/2 | 30 | 3 | −15%, 12 s |
| Extra Slow | 1/3 | 30 | 3 | −25%, 8 s |
| Tower Blindness | 1/4 | 30 | 3 | Opponent range −60%, 12 s (buffed from −55% in v6.20) [W-620] |
| Cripple | 1/5 | 30 | 3 | Opponent pierce, attack speed and range −25%, 8 s |
| Sell Freeze | 2/2 | 30 | 3 | Opponent cannot sell, 12 s |
| Eco Nerf | 2/3 | 30 | 2 | Opponent gets 50% of income from all sources incl. selling, 12 s |
| Eco Choke | 2/4 | 20 | 3 | Opponent gets no income except selling and powers, 5.5 s (v6.20: uses 4→3, duration 4→5.5 s, CD 30→20 s) [W-620] |
| Price Gouge | 2/5 | 30 | 3 | Opponent towers and upgrades cost +50%, 15 s |
| Deactivated Abilities | 3/2 | 30 | 3 | Opponent cannot use activated abilities, 15 s |
| Knock Out | 3/3 | 30 | 3 | Disable one opponent tower, 8 s |
| Team Tower Stun | 3/4 | 30 | 2 | Stun all opponent towers, 1.7 s |
| Power Lock | 3/5 | 30 | 3 | Opponent cannot use Battle Powers, 10 s |

### Eco
| Power | P/T | CD | Uses | Effect |
|---|---|---|---|---|
| Eco Boost | 0/1 | 30 | 3 | Income +4 × round (was 5×; nerfed v6.20) [W-620] |
| Salted Wounds | 1/2 | 30 | 3 | +$10 income per life the opponent loses, 25 s, max +$100 |
| Cash Injection | 1/3 | 15 | 5 | Instant $50 × round (fandom: capped at $1000) [F-POW] |
| Rubber to Gold | 1/4 | 30 | 3 | $3 per pop, 15 s, max $50k per use |
| Budget Bloons | 1/5 | 30 | 2 | Sends −50% cost and −50% negative-eco penalty, 15 s |
| Copy Eco | 2/2 | 30 | 2 | Set your income to the opponent's (max $550; only if theirs is higher) (cap 600→550 in v6.20) [W-COPY], [W-620] |
| Improved Eco Boost | 2/3 | 30 | 3 | +5 × round |
| Eco Amplifier | 2/4 | 30 | 3 | Next income payout doubled (does not raise income) |
| Super Eco Boost | 2/5 | 30 | 3 | +6 × round |
| Better Soil | 3/2 | 30 | 3 | Farms +30% for 3 rounds (does not stack) [F-POW] |
| Fertile Soil | 3/3 | 30 | 3 | Farms +40% for 2 rounds |
| Genetically Enhanced Crops | 3/4 | 30 | 1 | Farms instantly generate 2 rounds of income |
| Dual Eco Boost | 3/5 | 30 | 3 | Farms +25% for 3 rounds, and income +3 × round |

Sources: individual bloonswiki power pages (e.g. https://www.bloonswiki.com/Eco_Boost), index [W-POWNAV]; [F-POW] for extra notes.

---

## 2. Boost usage in top-level (Boosts Only) play

All points below are **(a) agreed**; they recur across several sources and eras.

- **Bloon Boost the big all-out.** Typical cases are the round 13 regrow zebra/rainbow rush and blimp rushes. "Sell 2 banana farms and bloon boost a massive amount of regrow zebras" [F-STRAT]; "Use Bloon Boost and send 15 sets of FC Zebras" [F-STRAT] JL's strategy; "Make sure to use your Bloon boosts" [F-STRAT] #34; "The MOMENT round 32 begins, hit the bloon boost and send all-out ZOMGs" [F-STRAT] (c).
  - Bloon Boost only affects bloons sent **after** activation [W-BB], so activate it first and then send (d).
- **Tower Boost to absorb a rush, and "power baiting".** Force the opponent to spend Tower Boost (12 s effect, 30 s cooldown [W-TB]) with a mid-sized rush, e.g. "On round 11 … send about 6 groups of whites and follow up with as many pinks as you can until your opponent boosts. This is called 'energy baiting'/'power baiting'." Then send the bloon-boosted R13 rush while their boost is on cooldown [F-STRAT] (two strategies; Ninja–Glue–Ice variant: "If your opponent uses their battle energy, it will wear out right at the beginning of Round 13"). Old fandom, (b)/(c), but repeated in three separate build orders. Mirror advice: "Do NOT use your battle energy against these [R10–12 sends], as this will leave you open for round 13" [F-STRAT].
  - Tower Boost only affects towers placed **before** activation [W-TB]. Place emergency towers first, then boost (d).
- **Red Hot Spikes at the exit, early.**
  - "Place all of your Tracks at the end of the course" (#34) [F-STRAT]
  - "Place down your 3 free hot road spikes on a good area" (Battle Arena Classic) [F-STRAT]
  - "Use a set of spikes at the back if you need" (Boomer–Farm–Heli) [F-STRAT]
  - "Place all your spikes to stop natural bloons, then place a banana farm" (Anti-COBRA) [F-STRAT]
  - Spikes never expire on their own [W-RHS]. The point is to protect a greedy farm-first opening (inference from the cited openings).

## 3. Full-power usage reported by players (ClassicRules / free-powerup arenas; not our scope)

Each item is **(b) single creator or forum source** unless stated otherwise. Dates are video or post dates.

### Eco category
- **Copy Eco vs eco players.** ZigZagPower has a series about it: "meet COPY ECO – The most HATED power" (2022-08-24) [Y-XgiO]; "You think you're gonna win? SIKE! I got Copy Eco..." (2024-07-15) [Y-6Pal]; "So I used this Copy Eco strategy that grinders hate" (~2025) [Y-K8S7]. In 2026, Copy Eco is paired with Ninja–Super–Farm "to wreck eco users" [Y-PWg5].
  - Counter videos exist: "This Trick Beats The Copy Eco Enjoyers" (ZigZagPower ~2025) [Y-wDRa]; king boo btd (~2023) [Y-MfGS]; Rushmebot (~2024) [Y-Z2Ru]. Their content was not retrieved.
  - (d) The current cap of $550 [W-COPY] means Copy Eco is only worth taking when you expect to be well below $550 income while the opponent is above it. That describes a **farm player** facing an **eco player**. Super Eco Boost's own wiki strategy note says the same: "Copy Eco for Farm loadouts versus eco loadouts" [W-SEB].
- **Eco Boost family.** On its wiki page, Super Eco Boost is "strictly better than Eco Boost and Improved Eco Boost" [W-SEB]. All three were nerfed by −1 × round in v6.20 (2024-03) [W-620].
- **Eco Amplifier.** "BEATING THE BEST POWER IN THE GAME! Eco Amplifier OP" (MonkeyLord ~2019) [Y-LYz7]. **(c) outdated:** its multiplier was later cut from 3× to 2× [F-POW].
- **Farm powers** (Better Soil → Dual Eco Boost) appear in an old farm loadout: "Track [RHS→Best Bundles], Eco [Better Soil→Dual Eco Boost], Bloon [MOAB Boost→Empowered MOABs]" (ilikewaffles, Apprentice–Super–Farm) [F-STRAT] (c). A 2019 Steam thread asked for "farm soil boosts" to be removed alongside sabotage [S-CHOKE] (2019).
- **Rubber to Gold + Big Bloon Slow** ("the money trick") is used in ZigZagPower's 2026 video snippet [Y-zUEq].
- **Salted Wounds:** "The Most Beautifully Timed Salted Wounds..." (ZigZagPower ~2024) [Y-RsnT].

### Sabotage category
- **Power Lock**, and **Power Lock + Quick Shot**: three independent creators plus one forum post, so **(a)-ish**, but none are top-3 creators.
  - "How to *DOMINATE* the top arenas using Quick Shot Power Lock" (king boo btd ~2022) [Y-y8gS]; "Bloons TD battles quick shot power lock. Grinding guide" (~2021) [Y-vPpT]
  - "Power Lock and Quick Shot combination is the most intense and the most difficult power combination to defend. Especially for eco [players]" (Mandem, 2020-12-20) [Y-oPa8]
  - "Why Power Lock is a *MUST* to have on Short Maps" (Candyskill, 2023-11-18) [Y-eD3x]
  - Steam: "completely broken and OP in card battles … rush around round 14 and use Power Lock to stop defensive powers" (skunk3, 2021-03-20) [S-PLOCK]. This is about Card Battles; treat with care.
  - (d) Power Lock lasts 10 s, while Tower Boost lasts 12 s and has a 30 s cooldown. Locking just before the defender boosts denies the boost for the critical window.
- **Tower Blindness (+ COBRA):** "Cobra + Blindness OP" (KirbyBTD ~2024) [Y-VWj6]; "Can I CLAP this TOWER BLINDNESS Cobra" (NoMunnies ~2021) [Y--78k]. Buffed to −60% in v6.20 [W-620].
- **Team Tower Stun:** "BEATING THE BEST SABOTAGE POWER IN THE GAME! Team Tower Stun OP!" (MonkeyLord, update 6.3, ~2019) [Y-rnTs], (c). It currently has 2 uses and a 1.7 s stun [W-POWNAV].
- **Sell Freeze:** "Sell Freeze SABOTAGE Power Is AMAZING! BEST Tier 1 Sabotage Power!" (Boltrix ~2019) [Y-yQMl], (c). (d) It directly counters the "sell farms to defend" response that farm loadouts rely on (see `build_orders.md` §2.1).
- **Eco Choke:** Steam calls to remove it (2019) [S-CHOKE]. (d) Since v6.20 it lasts 5.5 s with a 20 s cooldown [W-620]. It blocks an income payout only if a 6-second tick falls inside the window, so timing it on the tick matters. **Unverified;** depends on engine tick alignment.
- **Deactivated Abilities + Big Bloon Buster** with a late-game Dartling setup (ZigZagPower 2026-07-29, auto-summary) [Y-Rihv]. (d) Deactivated Abilities blocks every ability-based defense: Super Monkey Fan Club, Turbo Charge, Blade Maelstrom, Ground Zero, Absolute Zero, Supply Lines, Supa-Vac.

### Tower category
- **Bloon Snipe:** "meet the power that can literally one-shot ZOMGS" (MonkeyLord, update 6.11, ~2021) [Y-FlGj]; "HOW DOES HE HAVE SO MANY SNIPES?!" (SJB ~2019: "Bloon Snipe was used to obliterate my BFB Rush") [Y-4MUq]. Current stats: 5 uses, 10 s cooldown [W-POWNAV]. (d) This makes single-ZOMG and BFB sends much weaker against a Bloon Snipe user, so mass FC sends are the counter.
- **Big Bloon Slow** is used as a stall in ZigZagPower's 2026 "money trick" [Y-zUEq].

### Bloon category
- **Quick Shot** (with Power Lock): see above.
- Old Mega Boosts-ruleset meta (2016): Farm–Super–Wizard; different ruleset, (c) [S-COMBOS].
- **Upgrade Bloons** used to stack before v6.1, allowing "rainbows as early as Round 6 or even Round 4". This exploit was **patched** [F-POW], (c).

## 4. Common power combos found in sources

| Combo | Purpose | Source | Class |
|---|---|---|---|
| Bait Tower Boost (R11), then Bloon Boost all-out (R13) | Win the R13 rush | [F-STRAT] | (b)/(c) |
| Power Lock + Quick Shot (+ any eco) | Unanswerable fast rush | [Y-oPa8], [Y-y8gS], [Y-vPpT] | (b) |
| Copy Eco + farm loadout (Ninja–Super–Farm) | Punish eco users | [Y-PWg5], [W-SEB] | (b) |
| Tower Blindness + COBRA | Range-deny plus COBRA attrition | [Y-VWj6], [Y--78k] | (b) |
| Rubber to Gold + Big Bloon Slow | Cash from pops while stalling blimps | [Y-zUEq] | (b) |
| Deactivated Abilities + Big Bloon Buster | Deny ability defense; shred blimps | [Y-Rihv] | (b) |
| RHS→Best Bundles + Better Soil→Dual Eco Boost + MOAB Boost→Empowered MOABs | Greedy farm into blimp rush | [F-STRAT] | (c) |
| Super Bloon Boost + Power Lock vs Eco Choke + Super Eco Boost | (matchup) | Felix Goyena (~2020) [Y-GV9t] | (b)/(c) |

## 5. Counters (sourced, or derived where marked)

- **Vs Power Lock:** pre-place spikes or glue before the rush; "timing a click a millisecond before the opponent"; or Power Lock them first [S-PLOCK] (2021, Card Battles, (b)). (d) Keep spare tower-only defense that does not depend on powers.
- **Vs Copy Eco:** dedicated counter videos exist [Y-wDRa], [Y-MfGS], [Y-Z2Ru], but their content was not retrieved. (d) Copy Eco does nothing if your income is at or below theirs, and it is capped at $550. A farm-based economy is immune to it as a target.
- **Vs Bloon Snipe:** (d) spread value across many FC MOAB/BFB sends rather than one ZOMG.
- **Vs Sell Freeze / Eco Nerf / Price Gouge:** (d) these punish "sell farms to defend". Hold a cash buffer rather than relying only on selling.
- **Vs Deactivated Abilities:** (d) do not rely solely on ability-based defense (SMFC, Turbo Charge, Ground Zero).

## 6. Open questions specific to powers

1. What do top players pick when *all* powers are allowed? No 2024–2026 top-3-creator source with a full 3-power loadout was found. Candidates seen in titles: Copy Eco, Power Lock, Quick Shot, Bloon Snipe, Tower Blindness, Rubber to Gold, Big Bloon Slow.
2. (ClassicRules; not our scope) Battle Energy economy in ClassicRules: cost per power use, regeneration, and caps were not researched here. Check local game data.
3. Whether Eco Choke or Eco Nerf interact with the 6-second payout tick as hypothesised.
