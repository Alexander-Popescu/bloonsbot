# Advanced mechanics & tips — Bloons TD Battles (multiplatform / Steam) v6.24, Assault, ClassicRules

Retrieved 2026-10-09. Tags: **[DATA]** installed game files, **[OFFICIAL]** NK patch notes, **[WIKI]** bloonswiki,
**[COMMUNITY-n]** n agreeing player sources (2016–2021, may be outdated), **[DERIVED]** our inference to verify in-game.
Source keys T1–T14 and URLs are listed in `rushes.md` §5 and at the bottom of this file.

Overall caveat: I found no detailed write-up of high-level Battles 1 mechanics from 2022 or later. Most "pro" tips
below are single-source posts from 2016–2019. Treat them as hypotheses to measure with the bot, not as facts.

---

## 1. Economy timing

| Mechanic | Detail | Source |
|---|---|---|
| Payout cadence | Cash += income every **6 s** (Speed mode 4.2 s). Popping bloons gives no cash (except powers/towers that say so) | [DATA] `GiveCashTimer`; Battles-wide wiki statement in search results |
| Eco send rate | Most non-MOAB sends give **+1 income per $25**, so they pay back after 25 payouts = 150 s. Exceptions: Spaced White 1:30, Grouped Lead 1:33, Grouped Zebra 1:37, Grouped Rainbow 1:183, Ceramics 0/−5 | [DATA]; matches [COMMUNITY-1] T10 ("25 income cycles, or 2 minutes and 30 seconds") |
| Eco floor | Income can't go below $0 (`MinGiveCashAmount` 0). Farms keep paying when eco is 0, so farm players can MOAB-spam without losing farm income | [DATA]; [COMMUNITY-2] T10 |
| Best "eco per send-slot" | Within a round, the highest unlocked 1:25 send gives the most eco per queue slot and per click. Click-and-hold auto-streams non-MOAB sends (added 4.5) | [DERIVED]; [OFFICIAL] 4.5 |
| Farms vs bloon eco | Farms are cash you can **sell** (80 %) to defend or to fund a rush; bloon eco can't be sold. Farms pay per round, so they're "better the shorter the map"; others say bloon eco is better on short maps or that late game "rounds last so long, that bloon eco is much better" | [COMMUNITY-4] T5, T10, T14 — **contradictory, map-dependent** |
| Mixed eco | "The best way to get money to get the most by round 13+ is mixed eco" | [COMMUNITY-1] T10 |
| Farm x-3/x-4 sold | Auto-collects the bank balance when sold (since 6.12) | [OFFICIAL/WIKI] |
| Monkey Village 3-0 Monkey Town | "All bloon groups sent against your opponent will give 20% more income change" | [DATA] |
| COBRA 1-0 Wired Funds | +$70/round, +$1 per round each round (since 6.21) | [DATA]; [WIKI] 6.21 |
| Eco powers (current values) | Eco Boost +4×round, Improved +5×, Super +6×; Dual Eco Boost (+25 % farms for 3 rounds and +3×round); Cash Injection $50×round, 5 uses, 7.5–15 s cd; Copy Eco (opponent's income, max $550, never lowers yours); Rubber to Gold $3/pop; Salted Wounds +$10 eco per life the opponent loses (max $100/use); Budget Bloons (−50 % send cost and −50 % negative eco, 15 s) | [DATA PowerDefinitions]; see `powers_meta.md` (other agent) |
| Defender's eco denial | Eco Nerf (50 % income incl. selling, 12 s), Eco Choke (no income except selling/powers, 5.5 s, 3 uses, 20 s cd) | [DATA] |
| Round 1 start | Two players report that placing a tower before round 1 starts shortens round 1 ("from 28 seconds to 22 seconds") and "throws off money timing"; advice: wait for round 1 to begin before placing | [COMMUNITY-2] T6, T11 — mechanism unclear; `InitialRoundDelay` 6 in [DATA]. **Measure.** |

## 2. Send-queue mechanics

| Mechanic | Detail | Source |
|---|---|---|
| Queue size | 5 sends in queue at once (Flash 6) | [DATA] `BloonSendQueueSize`; [WIKI] |
| Order | Sends deploy one at a time in order. A send's bloons spawn at its `Interval` | [WIKI] W-SEND; [DATA] |
| Burst size | The densest rush in one queue = 5 of the chosen send. E.g. 5 regrow grouped rainbows = $4,950, 705 RBE regrowing; 5 grouped ZOMGs = $50k | [DERIVED] |
| Spacing as a weapon | Grouped/tight sends (0.05–0.12 s) beat single-target towers. Spaced sends with high RBE/$ (Black, Zebra, Lead, White spaced ≈ 50–55 RBE per $100) are cheap pressure that also builds eco | [DATA]/[DERIVED] |
| Unlock offset | Send unlock round = file value +2 in normal modes (0 in Speed). Modifiers: regrow R8, camo R12 | [DATA]; [OFFICIAL] 6.23/3.9 round names |
| COBRA 4-0 Offensive Push | Next send tier unlocks 1 round early (not the camo/regrow modifiers) | [DATA]; [WIKI] |
| Desktop input | Since 6.24 you can't place a tower at the same moment you send bloons (desktop) → serialise actions | [OFFICIAL] 6.24 |
| Hotkeys (Steam) | 1–4 towers, 5–7 powers, `,` / `.` upgrade path 1/2, Backspace sell, Tab cycle targeting, Shift multi-place, Q boomerang switch hand | [WIKI] multiplatform page |

## 3. Rush timing & mind games (community, all single-source unless marked)
- **Punish greed:** "if somebody is using bloon eco after they buy a big upgrade or use their money to get more eco, you can … do a huge rush" ([COMMUNITY-3] T10 ×3 posts). Detect big opponent spends (new tower, big upgrade, MOAB sends lowering their eco) and rush in the next few payouts [DERIVED].
- **Fake attack:** "spend about a quarter of your funds to make the opponent use a booster, then launch a second attack" ([COMMUNITY-1] T6). Same idea in T2: bait Boomerang Turbo Charge with one spaced lead, wait it out, then send the real leads.
- **Bait the expensive answer:** "Tap one lead bloon, then spam white or pink bloons" ([COMMUNITY-1] T6).
- **Keep a reserve:** "keep about 30% of funds in reserve and bluff spending" ([COMMUNITY-1] T6).
- **Tag along with natural rounds:** time sends to land with hard natural rounds. A 2019 guide lists R16 (zebra + regrow zebra), R22 (ceramic), R32 (ceramic + leads), R42/43 (first ZOMG) as good; R17 (camo yellows) as poor ([COMMUNITY-1] T6). These match the data round list in `rushes.md` §1.3 within ±1.
- **"Panic attack" switches:** R9 yellows → pinks; R12 whites → R13 zebras ([COMMUNITY-1] T6).
- **R13 bank:** save R11–12 (~$3.5k), rush at R13 with boost; if it fails, sell 1–2 farms and rush again without the boost (T1). The opponent will be broke after a failed rush: "They'll be left with 0 eco and that's when the real fun begins" ([COMMUNITY-1] T9).

## 4. Selling, rebuying, stalling
- Sell refund 80 % [DATA]. Selling farms to defend is the classic fallback ([COMMUNITY-3] T10). Blocked by **Sell Freeze** (12 s, 3 uses). **Eco Nerf** halves selling income too. Stunned towers can be sold (Team Tower Stun since 6.7, like Knock Out) [DATA, OFFICIAL].
- Engineer traps: "build several, sell them, and reserve funds for a zebra spam" ([COMMUNITY-1] T6 — Bloon Trap cash was nerfed repeatedly in 6.7, 6.9 and 6.11, so likely outdated).
- Heli 0-4 Support Chinook can pick up and reposition most towers (and drops crates) [DATA]. "Heli stacking" (towers on top of each other) was patched in 5.0 ([COMMUNITY-1] T14).
- Stall tools (current): Bloonchipper (and 3-x/4-x for blimps), Glue (glues MOABs since 6.6), Ice (pierce-capped since 6.12), Ninja Distraction / SSL, Mortar 0-4 stun, Sniper 4-0 Cripple MOAB, powers Big Bloon Slow, Glue Storm, Shield. Blowback was nerfed in 6.22 and ZOMG slows floored at 50 % in 6.23 [OFFICIAL].
- Red Hot Spikes: "spikes are worth about 30 lives, and … saving them for a MOAB can save 100+ lives" ([COMMUNITY-1] T12, Lawlzer, 2018 — before Powers, when spikes were the default boost). Exploding Pineapple and Road Spikes are path-placed consumables that hit camo [DATA].

## 5. Targeting priorities
- Every tower has a default targeting mode in data: most are `First`; Ice/Tack `AnyInRange`; Mortar `ManualActive` (aimed); Dartling `ManualPassive` (follows cursor/aim point); Ace/Heli `Any`; Spike Factory `Any` [DATA]. **The bot must aim Mortar and Dartling itself.**
- Tab cycles targeting [WIKI]. Heli 2-0 Pursuit no longer auto-switches targeting since 6.15 [OFFICIAL]. Sub 4-0 auto-switches to Submerged (3.6) [WIKI].
- Community: Sniper on **Strong** vs leads/MOABs (T1); Sub on Strong pops MOABs (T5); Triple Dart on Strong or Last vs spaced pinks (T12). Game hint: "Try changing some of your towers' attack settings from 'First' to 'Strong'" [DATA hints.json].
- Bloon Snipe hits the **strongest** bloon on your side (not necessarily the leading one) [WIKI]. COBRA Misdirection takes the **highest** bloon in range (max BFB) [DATA].

## 6. Ability & power timing
- Max 3 powers, one per category. **4 s global power cooldown** between any two power uses [DATA `PowerGlobalCooldown`]. `PowerCooldownMultiplier` 0.5556 also exists in data (how it scales the per-power Min/Max cooldowns is unverified) [DATA].
- Per-power cooldowns: most use Min/Max 15–30 s; Snipe 5–10 s; Cash Injection 7.5–15 s; Juggerlanche 4–8 s; track spikes/glue 0 s [DATA]. Assault caps Tower Boost and Bloon Boost at 3 uses [DATA Assault.mode].
- COBRA 3-0 Monkey Stim: Tower Power cooldown −5 s (min 15 s). 0-3 Finish Him!: Bloon Power cooldown −10 s (min 10 s). Village 4-0 Energy Beacon: −30 % ability cooldown nearby [DATA].
- **Hold a defensive answer in reserve for sabotage windows:** the attacker can open with Deactivated Abilities (15 s), Power Lock (10 s), Knock Out (8 s), Team Tower Stun (1.8 s), Tower Blindness (12 s) right as a rush arrives [DATA]. The 2019 complaint thread describes exactly this pattern ([COMMUNITY-3] T8). Counter [DERIVED]: don't let one ability or power be the only answer to a rush class; use abilities early in a rush, before Deactivated Abilities could be cast, when the opponent's sabotage is off cooldown.
- Ability examples with long cooldowns (6.24): Glue Striker 55 s (6.23), COBRA Misdirection on BFB 60 s (6.17), Sniper/Heli crate abilities [OFFICIAL].
- Bloon powers stacking was removed in 6.1 [OFFICIAL]. You can't layer Upgrade Bloons on itself.

## 7. Spying / information
- Lobby "Spy" exists in the data (`CanSpy`, `CostToSpy` 2 energy) but is **disabled** (`CanSpy: false`) in the default mode and in Arena, Tournament, Sandbox, Training and Free Powerups. No shipped mode enables it [DATA]. Flash Battles had a pre-match spy for battle energy [WIKI, Flash — not applicable].
- Live Battles TV replays hide a player's tower and power loadout until first use (6.10), and power cooldowns are hidden until the first power is used (6.12) [OFFICIAL/WIKI].
- **Gap:** I couldn't confirm what the defender sees of the opponent during a match (their towers, cash, eco, queued sends). The bot design should not assume visibility of the opponent's bank. Infer it from their send history (each send's cost and eco are known [DATA]) and the 6 s payout clock [DERIVED].

## 8. Map-specific notes (official descriptions + patch notes)
- Some maps have separate natural and sent paths. **Off Piste swapped natural and sent paths in 6.19** [OFFICIAL/WIKI]. The bot must defend both paths separately on such maps.
- Shield power now spawns at **every exit** (6.12) → matters on multi-exit maps (Leaky Pipes: "multiple entrances and exits"; Mayan Temple: "Multiple Bloon directions … choke points") [OFFICIAL map descriptions].
- Marsh: "tight turns … perfect for shutting down rushes using Tack Shooters and Apprentices", with water areas for Buccaneers [OFFICIAL 6.12].
- The Rift: "The path is short and brutal … ample placement areas" [WIKI 6.20 description] → rushes are strongest here [DERIVED].
- Circuit Board: "Long straights and tight turns" [WIKI 6.23]. Lily Pads: "plenty of space for both land and water towers" [OFFICIAL 6.24].
- Zen Garden (3.9): two short paths, added to speed up games between skilled players [OFFICIAL].
- Placement fairness fixes: Concrete Alley Heli placements (4.9); Swan Lake and Mountain Pass equal placement (6.11); Ice Flow and Snowy Castle more farm space (6.11) [WIKI].
- Water towers (Buccaneer, Sub) need water [DATA `CanBePlacedInWater`]. Loadouts relying on them fail on dry maps (data rule names `WaterMaps`/`NoWaterMaps` exist) [DATA].
- Community: farms are better on shorter maps (T5). "it changes depending on map (hydro dam, indoor pools maybe, etc)" (T13).

## 9. Late-game scaling
- From about round 30–31, bloon speed and MOAB health ramp per round (`DifficultyBloonSpeedRound` 31, `DifficultyMOABHealthRound` 31, `DifficultyMOABFullStrengthRound` 30, +0.2 speed and +0.4 MOAB-health "per round" units unknown) [DATA]. Ramping was increased in 3.9.1 [WIKI]. Players call "round 30 and above" late game ([COMMUNITY-2] T9) and say MOAB HP growth is "very noticable" from ~R18 ([COMMUNITY-1] T9, uncertain).
- Natural rounds after 27 contain MOABs nearly every round, and BFBs from round 33 [DATA]. Defence must scale even without sends.
- The round list in `Default.rounds` ends at round 43 (1 ZOMG). `TargetRound` 75 [DATA]. What happens after round 43 (repeat? freeplay generation?) is unverified.

## Sources (this file)
- [DATA] `game_data/Assets/JSON/` (Default.mode, Assault.mode, Speed.mode, Default.rounds, PowerDefinitions, TowerDefinitions, hints.json).
- Steam news API (official notes): https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=444640 (retrieved 2026-10-09)
- bloonswiki: https://www.bloonswiki.com/Bloons_TD_Battles_(multiplatform) (hotkeys, modes); https://www.bloonswiki.com/Bloon_send ; https://www.bloonswiki.com/Bloon_Snipe ; update pages …/Version_6.12, 6.19, 6.20, 6.21, 6.23.
- T1 https://steamcommunity.com/app/444640/discussions/0/143388132201407468 (2017-01-20)
- T2 https://steamcommunity.com/app/444640/discussions/0/1750106661703079692 (2018-11-08)
- T5 https://steamcommunity.com/app/444640/discussions/0/364039785158894061 (2016-04-23)
- T6 https://steamcommunity.com/app/444640/discussions/0/1640919103680811598 (2019-08-10)
- T8 https://steamcommunity.com/app/444640/discussions/0/1642043096902767445 (2019-07 → 2020-01)
- T9 https://steamcommunity.com/app/444640/discussions/0/1741106440023515668 (2019-01-24)
- T10 https://steamcommunity.com/app/444640/discussions/0/143388344303948020 (2017-01/02)
- T11 https://steamcommunity.com/app/444640/discussions/0/2828702372992372550 (2018-05-10)
- T12 https://steamcommunity.com/app/444640/discussions/0/1700542332316448284 (2018-02)
- T13 https://steamcommunity.com/app/444640/discussions/0/2906376154315252101 (2017-12)
- T14 https://steamcommunity.com/app/444640/discussions/0/1741094390476156373 (2018-09)
