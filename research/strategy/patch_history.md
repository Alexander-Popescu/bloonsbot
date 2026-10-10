# Patch history — Bloons TD Battles (multiplatform / Steam, app 444640)

Retrieved 2026-10-09. Focus: changes that affect **sends, eco, powers, towers** in Assault. Flash Battles and
Battles 2 are excluded.

## 0. Current version

- **Installed: 6.24. As of 2026-10-09 this is the latest version found.**
  - Steam announcement "BTD Battles Update 6.24 Live Now", **2026-06-03** (Steam news API). Contents: new map **Lily Pads**,
    "NK20 Anniversary Arena" (launch-era maps), and the bug fix "Fixed issue where it was possible to place towers at the same
    time as sending Bloons (Desktop Only)". **No balance changes listed.** [OFFICIAL]
  - APKMirror lists the 6.24 Android upload on 2026-05-29 with the same Lily Pads text [third-party].
  - bloonswiki's multiplatform page lists "latest update = Version 6.24", but its 6.24 changelog page doesn't exist yet [WIKI].
- **So the balance state of 6.24 = 6.23 + 6.23.1 fixes.** The installed data files agree with this: Spaced Lead interval 1.35 s,
  Spaced Zebra 0.54 s, Glue Gunner base $325, Banana Farm base $1100 and 0-2 $3500 and 4-0 $12,500, Super Monkey base $1700,
  1-0 $2200, 0-4 $20,000, Dart 0-4 "up to 7 … for 15 seconds" [DATA cross-check].
- Undocumented difference found: Defense-mode income cap is 5000 in the data. The last documented value was 4000 (6.11).
  This doesn't matter for Assault, but it shows that not every change is in the patch notes [DATA vs OFFICIAL].

**Rule for the bot:** take any number from the installed data files over guides. Treat any advice older than the change
that affects it (table below) as outdated.

## 1. Changes that matter most for rush and defence advice (newest first)

| Version (date) | Change | Effect on strategy | Source |
|---|---|---|---|
| **6.24** (2026-06-03) | Lily Pads map; desktop fix: you can no longer place towers at the same instant as sending bloons | Input timing: don't interleave tower placement and send clicks in the same frame | [OFFICIAL] |
| 6.23.1 (2025-10-13) | Glue x-3/x-4 can target BFBs again (bug fix); Artillery Battery fully stuns ZOMGs again | | [WIKI] |
| **6.23** (2025-10-06) | **Sends:** Spaced Lead ("Round 10 Leads") interval 1.5→1.35 s; Spaced Zebra ("Round 11 Zebras") 0.6→0.54 s; **ZOMG can't be slowed below 50 %** (except Cripple MOAB / Bloon Snipe). Dart x-4 Fan Club 10→7 monkeys; Ninja x-4 SSL slow 50 %→40 %; Apprentice 3-x $2100→$2000, x-3 pierce 4→5; **Glue base $225→$325**, x-4 cooldown 45→55 s; **Farm base $1200→$1100**, x-2 $4000→$3500, 4-x $14,000→$12,500; **Super Monkey attack speed −20 %**, base $1800→$1700, 1-x $2500→$2200, x-4 $22,000→$20,000; Chipper x-2 shred 0.5→0.4 s | Tighter lead/zebra sends; ZOMG slow-stalls weaker; farms cheaper; glue opener dearer | [OFFICIAL] Steam 2025-10-06; [WIKI] |
| 6.22 (2025-05-15) | **Blowback nerfed for all towers** (Downdraft, Whirlwind, Tempest, Super Monkey whirlwind, Ninja); Dart x-2 pierce 2→3, 3-x Spike-o-pult 40→50, x-4 duration 11→15 s; Glaive Ricochet bounce range 150→180; Spike 4-x $10k→$9k, x-4 $6.7k→$6k; Dragon's Breath pierce 3→4; Ace 3-x 8→10 darts, x-2 pineapple 3→2.5 s | Blowback stalling (pre-2025 guides) is much weaker now | [OFFICIAL]; [WIKI] |
| 6.21 (2024-11-21) | Sniper/Heli x-4 crates fixed at $1750; Super x-4 $20k→$22k (reverted 6.23); Dartling x-4 ability 6 waves; Heli Downdraft slower, 4-x $15k→$16k; **Chipper 3-x BFB dmg 50→65, $4600→$4000**; Sub 2-x $500→$300, 4-x $2800→$3000; **COBRA Wired Funds +$1/round each round; Attrition $30→$50/tick when the opponent has ≤2 lives; x-2 $600→$400** | | [WIKI] |
| 6.20 (2024-03-11) | Tack 3-x/4-x faster; Boomerang 2-x $250→$200; Spike base $600→$500; **Mortar x-4 ability instant 4 dmg + 36 MOAB dmg**; Village x-3 MIB $3000→$2000; **Chipper rework: Super Wide Funnel moved to 3-x ($4600), new 4-x Omni-Shredder (ZOMG); shredded MOABs can be hit by other towers**. Powers: Monkey Acid pierce 30→35; **Eco Boost 5×→4×, Improved 6×→5×, Super 7×→6× round number; Copy Eco cap 600→550; Eco Choke 4→3 uses, 4→5.5 s, cooldown 30→20 s; Tower Blindness −55→−60 % range** | Eco powers weaker; MIB (all-type popping) cheap | [WIKI] |
| 6.19 (2023-11-17) | **Bomb base $650→$550**, x-1 $400→$300, 4-x pierce 40→60, radius up; Ninja x-4 flash dmg 2→1, pierce 100→150; Apprentice x-2 (Monkey Sense) $250→$500; Glue 2-x DoT slower, 3-x $2900→$2500; **Ice x-4 ability slow 50→45 %**; Spike x-4 piles 200→180, MOAB dmg 2→3; Sun God $15k→$17k; Dartling 2-x $1100→$1000; Heli 4-x machine gun now passes through layers; Off Piste: natural and sent paths swapped | Apprentice camo got pricier | [WIKI] |
| 6.18 (2023-04-05) | Tack 3-x $600→$500; Glaive Lord $4500→$4000; Ice Shards can't take Village pierce buffs; Ace changes; Super base $2000→$1800; Dartling BADS buffs; Heli Apache changes; Chipper 3-x dmg 2→3; COBRA x-4 initial cooldown 20→15 s | | [OFFICIAL] |
| **6.17** (2022-12-15) | **Sends: Spaced BFB eco −140→−100; Spaced ZOMG −450→−400**. Ninja x-4 flash changes; Sniper 3-x $2000→$1800, 4-x Cripple MOAB $5.5k→$5k, dmg 30→45; Ice 4-x $6k→$7k; Super base $2.5k→$2k, Sun God $13.5k→$15k, Robo $9k→$11k; Dartling base $850→$750; Chipper price cuts; COBRA x-4 BFB cooldown 90→60 s | Cheaper MOAB-class eco cost; cheaper Super Monkey | [OFFICIAL] |
| 6.15 (2022-06-02) | Glue base pierce 1→2 (then 2→1 for x-2+ in 6.15.1); Ice Shards limited to 3 layers; **Chipper base $700→$600, 4-x $5000→$4000**; **Bomb 4-x can no longer stun MOAB-class permanently**. Powers: **Copy Eco never lowers your eco; Cripple 2→3 uses; Power Lock 2→3; Eco Choke 3→4; Lots of Glue 3→2; Damage Boost 15→13 s** | | [OFFICIAL] |
| **6.14** (2022-03-21) | **Sends: Spaced ZOMG eco −600→−450; Grouped ZOMG −900→−450**. **Chipper x-1 gets camo**; Tack 4-x pierce 60→80; Bomb projectile speed up; Ninja x-4 flash dmg 2→3; Apprentice base pierce +1, x-4 duration 20→23 s; MIB $3500→$3000; Overclock $6000→$5200 | ZOMG spam got much cheaper in eco | [OFFICIAL] |
| 6.13 (2021-12-06) | **Sniper: damage no longer soaks through MOAB layers**, 3-x $3200→$2000, dmg 18→30; Ice 4-x de-camos virally frozen bloons; Tempest Tornado damage type changes (6.13.3: Plasma, so it blows back leads); COBRA Wired Funds $80→$70. Powers: Tower Blindness −66→−55 %; **Cash Injection cooldown 30→15 s**; Price Gouge fix | | [WIKI] |
| 6.12 (2021-07-22) | Glue x-3 MOAB slow 33→40 %, x-4 ability glues new spawns for 3 s; **Ice pierce no longer infinite** (150/450/750); Ace base $925→$850; **Farm x-3/x-4 auto-collect when sold**; Heli and Sub changes; Boomerang "Switch Hands". Powers: **Glue Storm 4→3 s; Shield spawns at every exit**; Improved Bloon Boost now activates correctly; **Turbo MOABs +60→+75 %**; Team Tower Stun 2→1.8 s; **Cash Injection 3→5 uses**; Rubber to Gold capped $50k/use | Ice "infinite stall" gone; Shield protects every exit | [OFFICIAL]/[WIKI] |
| 6.11 (2021-05-17) | Super base $3000→$2500 etc.; Bucc 4-x strafe; MIB $4000→$3500; Energy Beacon −50→−30 % cooldown; Sub base $350→$400, +1 pierce; Engineer base $400→$450, Bloon Trap manual bonus 30→10 %, Foam $650→$550; Chipper price cuts. Powers: **Damage Boost speed +30→+20 %; Lots of Glue 5→3 uses but now corrosive; Empowered MOABs 30→35 %; Eco Boost 6×→5×, Improved 7×→6×, Super 8×→7×, Dual Eco Boost 5×→3×** | | [OFFICIAL] |
| 6.10 (2021-03-08) | MOAB Pit and higher arenas no longer use the random 4th tower; **live replays hide a player's tower and power loadout until first use** (anti-sniping) | Loadout info hidden in spectating | [OFFICIAL] |
| 6.9 (2020-12-11) | Sniper x-4 rate/cooldown/crate buffs; Spike 4-x mines; **Ice 4-x gets camo**; Super x-4 $25k→$20k; Engineer x-2 $475→$200, sentries can overlap towers; Chipper x-3 capacity 12→36. Powers: Better/Even Better/Best Bundles pierce 30/40/50; **Glue Storm 3→2 uses; Shield 150→200 RBE**; Damage Boost 18→15 s; **Camo Regrow Efficiency 25→40 %**; **Quick Shot 40→20 s**; Eco Choke 7→4 s, 2→3 uses; **Team Tower Stun no longer hits towers placed after it**; Improved Eco Boost 8×→7×; Super Eco Boost 10×→8× | | [WIKI] |
| 6.7 (2020-06-30) | Powers: **Super Bloon Boost +60→+50 %; Copy Eco 3→2 uses, cap $700→$600; Super Eco Boost 2→3 uses; Tower Blindness 15→12 s; Eco Nerf 15→12 s; Eco Choke 3→2 uses; Price Gouge 20→15 s; Team Tower Stun: stunned towers can be sold; Power Lock 3→2 uses**. Engineer trap cash cut; Glue MOAB slow fixed to 33 % | | [OFFICIAL] |
| 6.6 (2020-04-23) | **Glue 3-x/4-x/x-3/x-4 can glue MOAB-class**; Ice x-3 $2000→$2800; Farm base $1100→$1200 (reverted 2025); Heli base +$100. Powers: **Cripple pierce −50→−25 %; Budget Bloons 3→2 uses; Jam Packed 3→2 uses** | | [WIKI] |
| 6.5 (2019-10-28) | Power balance changes (full list only in-game; not recovered); **Knock Out now disables Monkey Village buffs** | | [OFFICIAL] |
| 6.4 (2019-08-22) | Balance changes (list not recovered); Eco Boost first-3-rounds display fix | | [OFFICIAL] |
| 6.3 (2019-07-03) | **Sabotage powers added**; Boosts-only ruleset added | Start of the sabotage meta | [OFFICIAL] |
| 6.2 (2019-03-12) | **Eco powers added**; Turbo MOABs speed −20 %, 25→20 s; Empowered MOABs 35→30 %, 20→18 s; Damage Boost dmg 2→1; Spike Storm pile pierce 4→3; Turbo MOABs now carried to MOAB children (fix) | | [OFFICIAL] |
| 6.1 (2018-12-20) | **Bloon send powers can no longer be stacked ("No more round 4 rainbows!")**; power hotkeys 5/6/7; Empowered Towers range fix | | [OFFICIAL] |
| **6.0** (2018-10-29) | **Powers introduced** (Bloon Boost → Beefy MOABs, Red Hot Spikes → Exploding Pineapples, etc.) "shakes up the meta quite a bit" | **Everything before Oct 2018 predates powers** | [OFFICIAL] |
| 5.0 (2018) | Heli "tower stacking" patched (per a 2018 player post) | | [COMMUNITY-1] T14 |
| 4.9 (2018-02-08) | Bomb x-4 ability 700→1000 dmg; Glue base $300→$225; Chipper 4-x $7000→$5500; MOAB-pierce duplicate-explosion fixes | | [WIKI] |
| 4.6 (2017-08-29) | Balance changes incl. COBRA (slower attack, Misdirection initial cooldown doubled); Banana Republic 13→15 bunches | | [WIKI] |
| 4.5 (2017-07-18) | **Click-and-hold to stream non-MOAB sends** | Continuous eco sending | [OFFICIAL] |
| 4.3 (2017-04-28) | **Grouped ZOMG eco −600→−900** (dev note: bloon eco was beating farm strategies); Mortar 4-x price up | | [WIKI] |
| **4.1** (2017-02-10) | Big overhaul. **Lead bloon speed +20 %. Sends: Grouped Zebra $200→$220; Grouped Rainbow $675→$550, spacing 0.1→0.12 s; Spaced MOAB eco −60→−24; Spaced BFB −350→−140; Grouped MOAB −140→−56; Spaced ZOMG −1500→−600; Grouped BFB −1500→−600; Grouped ZOMG −1500→−600.** Supa-Vac / Super Wide Funnel no longer affect ZOMGs; Boomerang x-4 Turbo Charge gets camo while active; Heli camo price halved | The modern eco structure of MOAB-class sends | [WIKI] |
| 3.9 / 3.9.1 (2016-08-31 / 09-15) | **Grouped ZOMG send added (round 24)**; "Bloon speed ramping increased", "MOAB health ramping increased"; dev note: aimed at games between skilled players "always run[ning] to late game" | | [OFFICIAL]/[WIKI] |
| 3.6 (2016-06-16) | Card Battles; Banana Farm x-3/x-4 increased player income +30/+80 per round (later behaviour of these tiers differs — current descriptions are Monkey Bank / BIA) | Outdated | [WIKI] |
| 3.5 (2016-04-20/29) | Steam release | | [OFFICIAL] |

## 2. What this means for the community sources
- **Pre-6.0 (before Oct 2018):** no powers at all. Rush timings and costs mostly still apply (sends barely changed after
  4.1), but defence answers ignore Snipe, Big Bloon powers, sabotage and so on. Sources T1, T3, T4, T5, T10, T12 and T13 fall here.
- **2018-10 to 2020:** powers exist but are stronger than now (stacking, Jam Packed/Budget Bloons 3 uses, stronger
  Cripple, Eco Choke and Copy Eco). Sources T2, T6 and T8 fall here.
- **ZOMG/BFB eco values** changed in 4.1, 4.3, 6.14 and 6.17. Only use the numbers in `rushes.md` §1.1.
- **Stall tactics:** Ice pierce was capped in 6.12, blowback was nerfed in 6.22 and ZOMG slows were floored in 6.23. Older "infinite stall"
  advice is outdated.
- **Chipper:** the 2016–2019 notes on "4/0 Supa-Vac" refer to the old path layout. 6.20 restructured it.

## 3. Sources
- Steam news API, full official patch-note text for every Steam announcement 2016-04-20 → 2026-06-03:
  https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=444640&count=60&maxlength=0 (retrieved 2026-10-09).
  Announcements page: https://steamcommunity.com/app/444640/announcements/
- 6.23 Steam post: https://store.steampowered.com/news/app/444640/view/537740128432424749 (2025-10-06)
- bloonswiki update pages (retrieved 2026-10-09): https://www.bloonswiki.com/Update_history:Bloons_TD_Battles_(multiplatform)/Version_6.23
  and the same pattern for 6.22, 6.21, 6.20, 6.19, 6.18, 6.17, 6.16, 6.15, 6.14, 6.13, 6.12, 6.11, 6.9, 6.8, 6.7, 6.6, 4.9, 4.6, 4.3, 4.1, 3.9, 3.7, 3.6.
  Wiki pages for 3.4, 3.5, 3.8, 3.10, 3.11, 4.0, 4.2, 4.4, 4.5, 4.7, 4.8, 5.0, 6.0–6.5, 6.10 and 6.24 don't exist. For those I used
  Steam notes where available.
- bloonswiki multiplatform overview (latest update = 6.24): https://www.bloonswiki.com/Bloons_TD_Battles_(multiplatform)
- APKMirror 6.24: https://www.apkmirror.com/apk/ninja-kiwi/bloons-td-battles/bloons-td-battles-6-24-release/
- Installed data: `game_data/Assets/JSON/` (v6.24).
