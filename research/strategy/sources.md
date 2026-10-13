# Annotated bibliography: strategy research (meta_loadouts / build_orders / powers_meta / terminology)

All sources were retrieved 2026-10-09. Keys match the inline citations in the sibling files.

**Reliability scale.**
- ★★★ Primary data or official patch notes.
- ★★ Top-player content (lokeshFPS, ZigZagPower, Asian Sensation) or a well-maintained wiki.
- ★ Single forum post, old community guide, or minor creator.

**Version scope.** Everything is BTD Battles 1, multiplatform (mobile/Steam), unless flagged. Flash and Battles 2 sources are listed at the end and were excluded from conclusions.

**Note on YouTube evidence (Y-*)**
- YouTube blocks transcripts and watch pages for unauthenticated clients ("Sign in to confirm you're not a bot"). For each video I could only collect the **title**, **upload date**, **description**, **YouTube auto-generated chapters** and **YouTube's AI-generated summary**. These were fetched via the public `youtubei/v1/next` and search endpoints.
- AI summaries and auto-chapters are machine-generated and sometimes mangle names: "Wisp form super" = Wizard Farm Super; "Mob Pit" / "MOA Pit" = MOAB Pit; "Dreadlung/Dreadbloom Cave" = Dreadbloon. **None of the videos were watched.** A Y-source therefore supports "creator X played/promoted loadout Y around date Z", not detailed play.
- Dates marked "~" are approximate, derived from YouTube's relative "N years/months ago" labels.

---

## 1. Primary data / official (★★★)

| Key | Source | Date | Notes |
|---|---|---|---|
| G-CLASSIC | Local game data `game_data/Assets/JSON/GameModeDefinitions/RuleSets/ClassicRules.ruleset` | v6.24 install | ClassicRules = energy-cost powers, map skips, random rolls (4th tower). (ClassicRules; not our scope: the bot's target is Boosts Only) |
| G-BOOSTSONLY | Local `.../RuleSets/FreePowerups_BoostsOnly.ruleset` | v6.24 install | Boosts Only = free 3× Tower Boost, 3× Bloon Boost, 3× Red Hot Spikes |
| (local) | `game_data/Assets/JSON/BloonSetDefinitions/YellowGroup1.bloonset`; `UpgradeDefinitions/BananaFarm.upgrades` | v6.24 install | Used for the UnlockRound offset (data 6 = community round 8) and farm upgrade names |
| A-624 | APKMirror, "What's new in Bloons TD Battles 6.24", https://www.apkmirror.com/apk/ninja-kiwi/bloons-td-battles/bloons-td-battles-6-24-release/ | 2026-05-29 | New map Lily Pads only. `patch_history.md` (another agent) found the Steam announcement dated 2026-06-03 with no balance changes |
| W-619 | bloonswiki, Update history: BTD Battles (multiplatform) 6.19, https://www.bloonswiki.com/Bloons_TD_Battles_(multiplatform)_v6.19 | patch 2023-11-17 | Bomb buffs, Ice x/4 slow nerf, Super 3/x cost up, ZOMG Superdome added |
| W-620 | bloonswiki, v6.20, https://www.bloonswiki.com/Update_history:Bloons_TD_Battles_(multiplatform)/Version_6.20 | 2024-03-11 | Chipper rework (3/x Super Wide Funnel, 4/x Omni-Shredder); **Eco Boost family −1×round; Copy Eco cap 550; Eco Choke rework; Tower Blindness −60%** |
| W-621 | bloonswiki, v6.21, https://www.bloonswiki.com/Bloons_TD_Battles_(multiplatform)_v6.21 | 2024-11-21 | Sniper/Heli x/4 crates fixed at $1,750; Heli Downdraft nerf, 4/x cost up; Chipper 3/x buff; COBRA Wired Funds buff |
| W-622 | bloonswiki, v6.22, https://www.bloonswiki.com/Update_history:Bloons_TD_Battles_(multiplatform)/Version_6.22 | 2025-05-15 | Blowback nerfs (Ninja/Wizard/Super/Heli); Dart and Ace buffs; Dragon's Breath buff |
| W-623 | bloonswiki, v6.23, https://www.bloonswiki.com/Update_history:Bloons_TD_Battles_(multiplatform)/Version_6.23 (links official Steam/Reddit notes) | 2025-10-06 / 6.23.1 2025-10-13 | SMFC 10→7; Farm cheaper ($1100, x/2 $3500, 4/x $12,500); Super cheaper but slower; Chipper shred 0.5→0.4 s; Glue $325; ZOMG slow floor 50% |
| W-SENDMOD | bloonswiki, Module:BTDB bloon sends, https://www.bloonswiki.com/Module:BTDB_bloon_sends | retrieved 2026-10-09 | Send cost / eco / interval / UnlockRound for Flash (`sends_f`) and multiplatform (`main_m`). Multiplatform values match local game data |

## 2. Wikis (★★, but mind the flags)

| Key | Source | Date | Notes |
|---|---|---|---|
| W-BTDBM | bloonswiki "Bloons TD Battles (multiplatform)", https://www.bloonswiki.com/Bloons_TD_Battles_(multiplatform) | current (latest update listed: 6.24) | Rules table (Free Powerups, Boosts Only, Speed, Bananza, Random Trio, Mega Boosts, Play With Fire, 1 Life, Old School); 4 tower hotkeys; map list |
| W-POWER | bloonswiki "Power", https://www.bloonswiki.com/Power | current | 5 categories, 3 powers, max 1 per category |
| W-POWNAV | bloonswiki power navbox and individual power pages, e.g. https://www.bloonswiki.com/Eco_Boost, /Copy_Eco, /Super_Eco_Boost, /Tower_Boost_(Battles), /Bloon_Boost_(Battles), /Red_Hot_Spikes_(Battles), /Power_Lock, /Bloon_Snipe, /Eco_Choke ... | current | All stats in the `powers_meta.md` table. Some pages are bot-generated stubs. Keys W-TB, W-BB, W-RHS, W-COPY, W-SEB, W-ECOBOOST refer to the respective pages |
| W-MOABPIT / W-BFB / W-ZOMG / W-ARENA | bloonswiki MOAB_Pit_(Battles), BFB_Colosseum_(Battles), ZOMG_Superdome_(Battles), Arena_(Battles) | current | **Key fact:** top arenas disable the 4th slot and use Boosts Only (non-club); higher arenas favor short maps |
| W-SEND | bloonswiki "Bloon send", https://www.bloonswiki.com/Bloon_send | current | Queue limit 5 on mobile (6 Flash); Regrow ×1.8 / Camo ×2.2 cost |
| F-STRAT | Bloons Fandom wiki, "Bloons TD Battles/Strategies", https://bloons.fandom.com/wiki/Bloons_TD_Battles/Strategies (wikitext via the fandom API) | multi-year community page; tagged **{{Outdated}}**; internal dates 2014 (income chart), "March 2018" (Snowy Castle) | ★. The most detailed text source for round-by-round play, rush names (GRoD/PRoD/RRoD...), power baiting, farm progression. **Mixed Flash and mobile.** Only the "Mobile strategies (Don't try these on flash!)" section, the tower-usefulness list (mobile notes), the "Aggressor" sections and mobile-flagged strategies were used. Flash "Battle Score" strategies were excluded |
| F-POW | Fandom "Powers (BTDB Mobile)", https://bloons.fandom.com/wiki/Powers_(BTDB_Mobile) | community; partly dated | Extra power mechanics (Cash Injection $1000 cap, Better Soil non-stacking, Upgrade Bloons pre-6.1 exploit, Eco Amplifier 3×→2×) |
| F-VER | Fandom "Version History (Bloons TD Battles Mobile)" and ".../Balance changes" | community | Farm $1100→$1200 in v6.6. Self-declares missing versions |
| M-MECHA | MechaGuides, https://sites.google.com/view/mechaguides/bloons-td-battles | undated | ★. **Essentially a mirror of F-STRAT**; only used for the conflicting "blimp ramp after round 30" note |

## 3. Steam Community (app 444640) (★, mostly 2016–2018 → (c))

Several of these guides now show "removed for violating guidelines / incompatible" banners but their content was still served.

| Key | Source | Date | Notes |
|---|---|---|---|
| S-DFA | "One of the best strategies to help you win." (author 106462910), https://steamcommunity.com/sharedfiles/filedetails/?id=690363504 | posted 2016-05-25, updated 2023-08-21 | Dart–Farm–Ace/Chipper full build order; farm progression to 4/2; map exclusions (Ice Flow, Indoor Pools, Hydro Dam) |
| S-ECOFARM | "Bloon eco vs farms (includes income table)" by PickyPigOink + Maycrom, https://steamcommunity.com/sharedfiles/filedetails/?id=948285403 | 2017-06-17, updated 2021-08-15 | Income table (matches W-SENDMOD for early sends), "≥500 eco by R10", farm plan, "sell on 13 or 22 and rush". Comments: Dex (2019-01-10) disputes the "grouped pinks best" claim |
| S-SAFE | "How to build eco the safe way" by Alphabets, https://steamcommunity.com/sharedfiles/filedetails/?id=705939720 | 2016-06-18 | Eco thresholds 500/800/1800/2500; camo-lead tower list. Comments call it weak vs R13 rushes |
| S-LATE | "How to go late game against rushers! (AKA how2eco against farmers)" by JJ, https://steamcommunity.com/sharedfiles/filedetails/?id=711857276 | 2016-06-29, updated 2017-11-18 | Eco targets by round band; land/water defense recipes by round; author says "fairly outdated" |
| S-WEAK | "Weakness and Strengths of every tower" by Nobi9630, https://steamcommunity.com/sharedfiles/filedetails/?id=780646123 | 2016-10-14 / 2017-06-14 | Per-tower weakness table; abandoned. Background only |
| S-TIER | "Tower Tier List!" by skyrim3mSnowflake, https://steamcommunity.com/sharedfiles/filedetails?id=1153774602 | 2017-10-01 (patch 4.6) | Image-only; no extractable rankings. Not used |
| S-COMBOS | Discussion "Any good Combos?", https://steamcommunity.com/app/444640/discussions/0/357288572126937602 | 2016-06-11..14 | "dart-farm-chipper (or ace)", "dart and farm is the standard"; JezuzLizard's per-ruleset meta (Megaboost: Farm/Super/Wizard; long vs short maps). (c) |
| S-DFH | Discussion "is dart farm heli a good loadout?", https://steamcommunity.com/app/444640/discussions/0/1696043806561416057/ | 2018-04-06..10 | "Dart, farm, ace is 100% better"; "Dart is far from being meta, Heli is cheaper". (c) |
| S-SNIPER | Discussion "NK plz nerf sniper in banza", https://steamcommunity.com/app/444640/discussions/0/2961670721759660361 | 2021-10-04..08 | Bananza sniper farming; "Super, Ninja, Farm obliterates Sniper". Background |
| S-BEGIN | Discussion "Any beginner strats?", https://steamcommunity.com/app/444640/discussions/0/3880471364310956791/ | 2023-10-02..07 | Eco early with reds/blues until ~R10, upgrade only when the opponent goes aggressive, then save and rush. Single user, (b) |
| S-CHOKE | Discussions "Lets all take a vote to get rid of choke power!" (https://steamcommunity.com/app/444640/discussions/0/2449343663462115328/) and "Powers have ruined the game" (https://steamcommunity.com/app/444640/discussions/0/1642043096902767445/?ctp=2) | 2019–2020 | Complaints about sabotage, Eco Choke and soil boosts. Largely **Card Battles** context |
| S-PLOCK | Discussion "Power Lock is awful" by skunk3, https://steamcommunity.com/app/444640/discussions/0/3103516354873112960/ | 2021-03-20 | Power Lock + speed rush around R14; counters. **Card Battles** context |

## 4. YouTube: top BTD Battles 1 creators (★★, title/summary level)

Channels:
- **lokeshFPS**: "Competitive Top Tier BTD Battles Gameplay"; runs the paid "BTD University" Discord with per-map meta lists.
- **ZigZagPower**: plays top arenas daily; hosted a "Pro Bloons TD Battles Tournament" (2023-12-12).
- **Asian Sensation**: pro tourney grand finalist (2023-08-19); links a "Competitive BTD Battles 1 Server".

Base URL for every entry: `https://www.youtube.com/watch?v=<ID>`.

| Key | Video ID | Channel | Date | Title (and summary or chapter facts used) |
|---|---|---|---|---|
| Y-CD60 | CD60_JFpsps | lokeshFPS | 2024-11-12 | "I Joined a Pro Tournament Where META is BANNED..." Description: **"Heli and Engi, the 2 strongest towers are banned for this tournament."** |
| Y-Naoh | NaohxoaYKmU | lokeshFPS | 2024-11-14 | "No Meta Towers Allowed! Pre-Quarter Finals of Pro Tournament!" |
| Y-OmuA | OmuAZWcXhPY | lokeshFPS | 2026-01-16 | "The Top 3 BEST Strategies To Use in 2026...". Chapters: Wizard-Farm-Super, Dart-Farm-Super, Chipper-Farm-Ace. Description advertises temple/farm placements for "all 65 maps" and "full list of meta strats on every map" |
| Y-RhhG | RhhGfjRZXG4 | lokeshFPS | 2026-01-01 | "Dart Farm Ace in 2026..." Summary: enduring dart/farm/ace vs high-level opponents |
| Y-VZYB | VZYBLwSBsX0 | lokeshFPS | 2026-01-06 | "This Super Monkey Strategy DESTROYS The Current Meta!" Chapters: beating Super-Farm-Ace; wizard farm; temple spam |
| Y-D84N | D84N7PmegN0 | lokeshFPS | 2025-02-13 | "SuperMonkey is Officially Becoming The NEW META..." (title only) |
| Y-Hrer | HrerdcnbEqQ | lokeshFPS | 2025-11-01 | "The NEW Strongest Meta Strategy..." Chapters: "Triple farm ace strategy", "Countering helicopter boomer" |
| Y-utGK | utGKES0zpDo | lokeshFPS | 2026-02-10 | "The NEW Meta Sniper Strategy..." Summary: sniper + ace + chipper, anti-stalling |
| Y-taPR | taPRRIndWp0 | lokeshFPS | 2026-01-27 | "The New #1 ECO Strategy..." Summary: Glue–Mortar–Super "bypass recent farm nerfs" |
| Y-nyBp | nyBpb-hQWiY | lokeshFPS | 2026-02-18 | "The BEST Eco Strategy..." Summary: glue + super eco |
| Y-QS0Y | QS0YeOwaJCM | lokeshFPS | 2026-01-04 | "This Meme Strategy is Actually INSANE Now..." Summary: Super–Farm–Mortar, ZOMG Superdome Boosts Only |
| Y-q4xP | q4xPGRb37r4 | lokeshFPS | 2026-01-18 | Boomerang + Spike Factory; "anti-stalling", "farm greed" |
| Y-KBnz | KBnz7MtKvig | lokeshFPS | 2026-06-15 | "This INFINITE Pierce Combo..." Summary: Boomer–Farm–Chipper |
| Y--keI | -keIwM75Lq8 | lokeshFPS | 2026-01-25 | "This NEW Strategy Will BREAK The Meta..." Summary: Boomer–Farm–Chipper; "choke rush tactics" chapter |
| Y-ffFb | ffFbjD3ghKA | lokeshFPS | 2026-09-12 | "Can't Beat Chipper? Just Do This!" |
| Y-FjiO | FjiO248iQEg | lokeshFPS | 2024-03-10 | "Chipper doesn't suck, it's literally META..." |
| Y--Ezs | -Ezs1Ica8KQ | lokeshFPS | 2023-12-12 | "How To Play Heli Farm Ice – Easy Tutorial" |
| Y-eGM3 | eGM3tPEgIEk | lokeshFPS | 2023-12-29 | "Heli Farm Ice on SHORT MAPS is OP..." |
| Y-t7pw | t7pw448tcTg | lokeshFPS | 2025-12-08 | "This Heli Strategy Should Be Illegal!" Summary: Heli–Farm–Village, high arena |
| Y-8wvo | 8wvo5QHQTkU | lokeshFPS | 2026-01-07 | "The BEST Heli Pilot Combination..." Summary: Heli–Farm–Village |
| Y-wHKf | wHKfBBPRv5Y | lokeshFPS | 2025-12-14 | "NOBODY Can Defend These Rushes..." Summary: Cobra/Ninja pressure vs passive farmers, ZOMG Superdome |
| Y-5bWd | 5bWdkvY-F_c | lokeshFPS | 2024-07-03 | "QUARTER FINALS – PRO PLAYER DART TOURNAMENT!" |
| Y-PNBX | PNBXl5tE65M | ZigZagPower | 2026-07-21 | "This Is The META Strategy In 2026..." Summary: Wizard and Ace with Bloonchipper, BFB Colosseum |
| Y-gOzH | gOzHF9cNeX0 | ZigZagPower | 2026-06-05 | "We Both Used The META Strategy..." Chapter: "Wizard chipper strategy"; then Cobra |
| Y-L2oY | L2oY497L-Rw | ZigZagPower | 2025-10-13 | "Every Pro Is Using The Bloon Chipper Now..." (post-6.23) |
| Y-PK6M | PK6M0rDaGeo | ZigZagPower | 2026-08-21 | "This is actually the BEST strategy in the entire game..." Summary: bomb + chipper |
| Y-RWwg | RWwg3XSefoA | ZigZagPower | 2025-10-10 | "The Meta Strategies Have Completely Changed..." Summary: Ice–Farm–Dartling, Boosts Only |
| Y-94Oi | 94OiICb7ADM | ZigZagPower | 2026-06-09 | "Meet The *BEST* Strategy In 2026..." Summary: sniper/ice/super |
| Y-03_l | 03_lqxGAzc4 | ZigZagPower | 2026-03-25 | "Meet the BEST eco lategame strategy..." Summary: Super + Glue |
| Y-PWg5 | PWg52GviH2g | ZigZagPower | 2026-06-15 | "Meet the Strategy that completely WRECKS eco users..." Summary: Super/Ninja/Farm + Copy Eco |
| Y-kGGW | kGGWWkjwghI | ZigZagPower | 2026-07-03 | "This Sniper Strategy Is Still Broken In 2026..." Summary: sniper + buccaneers + mortars |
| Y-ipSS | ipSScCS0vgQ | ZigZagPower | 2026-06-08 | Sniper vs #1-ranked player; sniper + ice |
| Y-ivfQ | ivfQ-RmzOZk | ZigZagPower | 2024-04-01 | "Why the sniper is the *BEST* farm in the game..." |
| Y-qYGP | qYGP43RzeOw | ZigZagPower | 2024-01-16 | "Meet the Strategy that *WINS* 100% of the time..." Summary: Ninja/Farm/Super, Speed Bananza |
| Y-r3EB | r3EB7cv0ylg | ZigZagPower | 2025-11-29 | "How To Win EVERY Game In 2025..." Summary: farm/ninja/super, MOAB Pit Speed Bananza |
| Y-gbhe | gbheeaCClrU | ZigZagPower | 2026-02-15 | Super/Ice/Sniper, Speed with Fire |
| Y-wkp6 | wkp6nS1muYs | ZigZagPower | 2023-09-18 | "Top 3 *BEST* Strategies For NOOBS". Summary: Ninja–Farm–Engineer, Wizard–Farm–Super, Boat–Mortar–Farm |
| Y-RAn_ | RAn_5Nl6z2Q | ZigZagPower | 2021-06-16 | "7 Ways to EASILY Defend Round 13 Regen Rainbows!" Chapters: Dart farm ace; Juggernaut; Turbo charge; Boat mortar; Cobra bomb; Ninja; Tack wizard |
| Y-Rihv | RihvmC0jja4 | ZigZagPower | 2026-07-29 | Summary: late-game dartling + Big Bloon Buster + Deactivated Abilities |
| Y-zUEq | zUEqPiwnf3w | ZigZagPower | ~2026-06 | Search snippet: "the money trick, aka rubber to gold, combined with the forgotten power big bloon slow" |
| Y-oYqA | oYqAg4tyNPY | ZigZagPower | 2025-11-18 | 95%-win-rate pro; boomerang + cobra; Speed Bananza |
| Y-WvbE | WvbEs7nqBEQ | ZigZagPower | ~2026-10 | "The Monkey Engineer Is Better Than You'd Expect..." (title only) |
| Y-XgiO, Y-6Pal, Y-K8S7, Y-wDRa | XgiOfas7VmQ (2022-08-24), 6Palz7t-DU4 (2024-07-15), K8S7m3rzryM (~2025), wDRa8wO1KlI (~2025) | ZigZagPower | as listed | Copy Eco series and the counter-trick video |
| Y-RsnT | RsnTcLxef-w | ZigZagPower | ~2024 | "The Most Beautifully Timed Salted Wounds..." |
| Y-xRC8 | xRC8sYtYPCg | Asian Sensation | 2026-07-11 | "Chipper is still insanely broken lol". Summary: Wizard–Farm–Chipper, anti-stalling |
| Y-YGE | YGE-TAt0-Ac | Asian Sensation | 2026-07-13 | "So I abused the chipper in a Professional Series". Summary: rules "no right-side farm upgrades" |
| Y-RzNP | RzNP8mmGSPk | Asian Sensation | 2026-09-21 | "Meet two of the BEST Strategies". Summary: Wizard–Farm–Chipper vs Chipper–Farm–Ace, ZOMG Superdome |
| Y-xuOo | xuOoz3q14C4 | Asian Sensation | 2026-06-16 | "Meet one of the STRONGEST Combos". Summary: Wizard–Farm–Village |
| Y-T3ps | T3psDMqQu7Y | Asian Sensation | 2026-01-02 | "This Tower Loadout should be ILLEGAL". Summary: Chipper–Glue–Ace, eco over farms |
| Y-d1Ra | d1RaR3HxI-0 | Asian Sensation | 2025-10-27 | "NEW Aggressive Strategy". Summary: Chipper–Boomer–Farm drain/pressure |
| Y-fn0l | fn0lxD_rwNA | Asian Sensation | 2026-01-17 | "This is why I don't use the Heli Pilot *RAGE*". Heli–Farm–Village vs Cobra |
| Y-lBio, Y-GIG2 | lBiodEmGJE4 (2026-02-17), GIG2RIltmNE (2026-01-15) | Asian Sensation | as listed | Chapters mention a "BIA farm" / "BIA establishment" |
| Y-LWcb | LWcbLX8Ph2k | Asian Sensation | 2025-03-26 | Pro tourney; Cobra and Dartling–Farm–Glue |
| Y--ted | -ted_4pHWjM | Asian Sensation | 2025-11-21 | Pro tourney top 16; Dartling, Wizard, Cobra; "before the 6.23 update" |
| Y-douZ | douZp3g-xiQ | Asian Sensation | 2023-08-19 | Pro tourney grand finals vs LoCash, Bo9, "controlled, random tower sets in boost-only mode" |
| Y-X8yG, Y-OfvF | X8yGWduTWDk (~2026-01), OfvFBF_TWGo (~2026-07) | Asian Sensation | approx. | Engineer strategy titles |

## 5. YouTube: other creators (★)

| Key | ID | Channel | Date | Use |
|---|---|---|---|---|
| Y-eD3x | eD3xFFaTL7s | Candyskill | 2023-11-18 | "Why Power Lock is a *MUST* to have on Short Maps". Description: Ninja–Farm–Mortar and Dartling–Farm–Glue favorites; Boosts Only / free powerups |
| Y-oPa8 | oPa8wNeusNk | Mandem official | 2020-12-20 | Power Lock + Quick Shot "most difficult power combination to defend, especially for eco" |
| Y-y8gS, Y-vPpT | y8gSd4Jn0P4 (~2022), vPpTIvrlwHs (~2021) | king boo btd | approx. | Quick Shot + Power Lock |
| Y-MfGS | MfGS4P3kVxc | king boo btd | ~2023 | Countering Copy Eco |
| Y-Z2Ru | Z2RuiBFZZWk | Rushmebot | ~2024 | Countering Copy Eco |
| Y-VWj6 | VWj65f1bCKs | KirbyBTD | ~2024 | "Cobra + Blindness OP" |
| Y--78k | -78kfHm6D4g | NoMunnies | ~2021 | Tower Blindness Cobra |
| Y-rnTs | rnTsOyZPMdE | MonkeyLord | ~2019 (v6.3) | Team Tower Stun "best sabotage". (c) |
| Y-yQMl | yQMljt6v9Xg | Boltrix | ~2019 | Sell Freeze "best tier 1 sabotage". (c) |
| Y-LYz7 | LYz7e2uqgDE | MonkeyLord | ~2019 | Eco Amplifier "best power". (c) |
| Y-FlGj | FlGjGz9AQn4 | MonkeyLord | ~2021 (v6.11) | Bloon Snipe one-shots ZOMGs |
| Y-4MUq | 4MUqXOSIyhk | SJB | ~2019 | Bloon Snipe vs BFB rush |
| Y-GV9t | GV9tzlAJYsg | Felix Goyena | ~2020 | Super Bloon Boost + Power Lock vs Eco Choke + Super Eco Boost |
| Y-yGM0 | yGM0K73E9co | Boltrix | 2018-04-11 | "Eco META? Heli + Ice + Village (HIV)". (c) |
| Y-7mAZ | 7mAZ-XSdcW4 | Boltrix | ~2020 | "How To Win EVERY Game On Round 13" |
| Y-8eWf | 8eWfp-z51IY | Competitive Bloons | ~2016 | "Defend a Round 22 All Out Rush". (c) |
| Y-v2LQ | v2LQqRd_qEQ | King L5 | ~2016 | "KOTH for Dummies #1: r22 Zomg Rush". (c) |
| Y--0YL | -0YLHDpSgnY | TravisGaming | ~2016 | "$550 by Round 8" eco. (c) |
| Y-c4Qi | c4QiSw3XfGo | Milk BTD | ~2021 | "How To Get A MAX TEMPLE In BTD BATTLES!" |

## 6. Searched but excluded or low value

- **Bloons TD Battles 2 (excluded):** bloonswiki "Strategy:Bloons TD Battles 2/Loadouts"; Charlie INTEL BTDB2 guide; ScreenRant BTDB2 loadouts; TouchTapPlay BTDB2 meta; fandom "Bloons TD Battles 2/Strategies/Meta Strategies"; Steam app 1276390 threads; Boltrix "(Bloons TD Battles 2)" videos.
- **Flash BTD Battles (excluded):** F-STRAT Flash sections (Battle Score strategies; Flash-map specifics); Flash send list in W-SENDMOD (`sends_f`).
- **Unclear version (excluded):** HubPages "'Bloons TD Battles' Strategy Guide: Assault" (mentions picking 4 towers on "PC, or flash"); Quizlet flashcards; techhenzy "BTD Battles Comprehensive guide" (not opened).
- **Inaccessible:** reddit.com (blocked for the search agent); YouTube transcripts and watch pages (bot check); Invidious/Piped mirrors (403); Challonge "BTD Battles OLD MKOTH style tournament" (403); Ninja Kiwi forums (no relevant indexed result); Discord servers (BTD University, Competitive BTD Battles 1 Server, ZigZag's World) are not public.
