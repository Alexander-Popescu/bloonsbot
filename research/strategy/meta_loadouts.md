# BTD Battles (multiplatform / Steam, app 444640): Assault meta loadouts

Compiled 2026-10-09. Scope: **Bloons TD Battles 1, multiplatform build (iOS/Android/Steam)**, Assault mode.
Flash *BTD Battles* and *Bloons TD Battles 2* material is excluded from conclusions (see "Excluded sources" at the bottom).
Every claim cites a source; full annotations are in `sources.md`. Short source keys are used inline, e.g. **[S-DFA]**.

## Read this first: three caveats that shape everything below

1. **Most current top-player footage is "Boosts Only", not ClassicRules.** The three top arenas (MOAB Pit, BFB Colosseum, ZOMG Superdome) "disable the fourth tower slot and, in non-Club Arena battles, use Boosts Only" [W-MOABPIT], [W-BFB], [W-ZOMG] (bloonswiki, retrieved 2026-10-09). Boosts Only allows only Tower Boost, Bloon Boost and Red Hot Spikes, 3 uses each, for free [G-BOOSTSONLY] (local game data `FreePowerups_BoostsOnly.ruleset`). This is the bot's target ruleset, so this footage matches our scope. ClassicRules (not our scope) differs: powers cost Battle Energy, and you get map skips and "Random Rolls" (the 4th/lottery tower slot) [G-CLASSIC] (local `ClassicRules.ruleset`). The **tower** meta below applies directly; the **power** meta is documented much more thinly (see `powers_meta.md`).
2. **Evidence from 2023–2026 is mostly video titles plus YouTube's machine-generated chapter/summary text.** The videos were not watched; YouTube blocks transcripts for unauthenticated clients. A loadout counts as "named" here only when the title, an auto-chapter, or the auto-summary names its towers. Auto-summaries sometimes garble tower names (e.g. "Wisp form super" = Wizard Farm Super). Treat this as **evidence of what top creators play, not of why it works**.
3. **Balance changes.** Patches v6.19 (Nov 2023) → v6.23 (Oct 2025) changed several meta towers; v6.24 (Android upload 2026-05-29 [A-624]; Steam announcement 2026-06-03) added the map Lily Pads plus a desktop input fix, with no balance changes. So the current balance state is 6.23 plus the 6.23.1 fixes, which agrees with the installed data files (see the sibling file `patch_history.md`). Older guides (2016–2018) are marked **(c) outdated**.

Classification used: **(a) widely agreed**: at least 2 independent sources, at least one from 2023 or later. **(b) single-source opinion.** **(c) outdated**: pre-v6.19, or contradicted by later patches.

Upgrade notation is `path1/path2` (BTD5-style, 4 tiers per path), e.g. `2/3` (also written `2-3`).

---

## 1. Structural facts every loadout must respect (non-opinion)

| Fact | Source |
|---|---|
| Loadout = 3 chosen towers (+ optional random 4th "bonus/lottery" tower in ClassicRules; not our scope; 4th slot disabled in top arenas and in Boosts Only) | [G-CLASSIC], [W-MOABPIT] |
| Banana Farm costs $1100 (was $1200); `x/2` $3500 (was $4000); `4/x` $12,500 (was $14,000) as of v6.23 (2025-10-06) | [W-623] |
| Farm upgrade names: More Bananas, Banana Plantation, Banana Republic, **Banana Research Facility** (4/x, "factory"); Long Life Bananas, Valuable Bananas, **Monkey Bank** (x/3), **Banana Investments Advisory** (x/4, "BIA") | local `UpgradeDefinitions/BananaFarm.upgrades` |
| Sniper `x/4` and Heli `x/4` abilities drop cash crates, fixed at $1,750 per crate since v6.21 (2024-11-21) | [W-621] |
| Higher-tier arenas "generally favor shorter maps" | [W-ARENA] |

---

## 2. Current meta loadouts (2024–2026)

### 2.1 Bloonchipper-based loadouts: (a) widely agreed as meta in late 2025–2026

- **Evidence:**
  - ZigZagPower, "Every Pro Is Using The Bloon Chipper Now..." (2025-10-13) [Y-L2oY]
  - lokeshFPS, "Chipper doesn't suck, it's literally META..." (2024-03-10) [Y-FjiO]
  - Asian Sensation, "Chipper is still insanely broken lol" (2026-07-11); auto-summary: "Wizard, Farm, and Chipper strategy" [Y-xRC8]
  - Asian Sensation, "So I abused the chipper in a Professional Series" (2026-07-13) [Y-YGE]
  - lokeshFPS, "Can't Beat Chipper? Just Do This!" (2026-09-12) [Y-ffFb]
  - ZigZagPower, "We Both Used The META Strategy..." (2026-06-05); chapter "Wizard chipper strategy" [Y-gOzH]
- **Named chipper loadouts:**
  - **Wizard–Farm–Chipper** [Y-xRC8], [Y-RzNP] (Asian Sensation, 2026-09-21, ZOMG Superdome, vs a "Chipper, Farm, and Ace opponent")
  - **Chipper–Farm–Ace** [Y-RzNP]; lokeshFPS "Top 3 BEST Strategies To Use in 2026" chapter "Chipper form ace" (2026-01-16) [Y-OmuA]
  - **Boomer–Farm–Chipper** [Y-KBnz] (2026-06-15), [Y--keI] (2026-01-25), [Y-d1Ra] (Asian Sensation, 2025-10-27, "drain-based")
  - **Wizard/Ace + Chipper** [Y-PNBX] (ZigZagPower, "This Is The META Strategy In 2026", 2026-07-21)
  - **Chipper–Glue–Ace** with eco sends instead of farms [Y-T3ps] (2026-01-02)
  - **Bomb + Chipper** [Y-PK6M] (2026-08-21)
  - **Sniper–Ace–Chipper** [Y-utGK] (lokeshFPS, "The NEW Meta Sniper Strategy", 2026-02-10)
- **Why it works:**
  - Patch buffs: v6.20 (2024-03-11) let other towers hit MOAB-class bloons while they are being shredded, and reshuffled the tier-3/4 upgrades [W-620]. v6.21 cut the `3/x` cost from $4,600 to $4,000 and raised BFB damage from 50 to 65 [W-621]. v6.23 raised the shred rate from every 0.5s to every 0.4s [W-623].
  - Older rationale, (c): chipper "never misses", is strong vs spaced pinks on round 4, regrow leads and ceramics, and stalls MOAB-class bloons [F-STRAT] (fandom, undated, flagged Outdated).
- **Key tier-3/4:** Super Wide Funnel (now `3/x`) and Omni-Shredder (now `4/x`), both since v6.20 [W-620]. Note: Supa-Vac (`x/4`) can no longer hold ZOMGs (fandom, update 4.1, (c)) [F-STRAT].

### 2.2 Super Monkey (Temple) late-game loadouts: (a) widely agreed

- **Evidence:**
  - lokeshFPS, "SuperMonkey is Officially Becoming The NEW META..." (2025-02-13) [Y-D84N]
  - lokeshFPS, "This Super Monkey Strategy DESTROYS The Current Meta!" (2026-01-06); chapters "Wizard farm strategy / Farming and temple prep / Temple spam" [Y-VZYB]
  - lokeshFPS's channel blurb sells "Max Super Monkey Temple & farm placements (all 65 maps)" (2026) [Y-OmuA]
  - ZigZagPower: Sniper–Ice–Super (2026-06-09) [Y-94Oi]; Super+Glue eco late game (2026-03-25) [Y-03_l]
- **Named loadouts:**
  - **Wizard–Farm–Super** [Y-OmuA] (Offside), [Y-wkp6] (ZigZagPower beginner top-3, 2023-09-18)
  - **Dart–Farm–Super** [Y-OmuA]
  - **Glue–Mortar–Super** "eco strategy", which "bypass[es] recent farm nerfs" (auto-summary, lokeshFPS, 2026-01-27) [Y-taPR]
  - **Glue + Super** eco (2026-02-18) [Y-nyBp]
  - **Super–Farm–Mortar**, tested in ZOMG Superdome Boosts Only (2026-01-04) [Y-QS0Y]
  - **Ninja–Farm–Super** [Y-PWg5] (with Copy Eco, 2026-06-15), [Y-r3EB] (MOAB Pit Speed Bananza, 2025-11-29), [Y-qYGP] (Speed Bananza, 2024-01-16)
- **Why:** v6.23 cut Super Monkey's base cost from $1800 to $1700 and its `1/x` from $2500 to $2200, but **increased attack cooldowns** on most crosspaths (0.058 s → 0.068 s etc.; the official notes call it "Super Monkey attack speed −20%", per `patch_history.md`), and cut `x/4` from $22,000 to $20,000 [W-623]. Earlier, v6.19 raised `3/x` (Sun God tier) from $15,000 to $17,000 [W-619].
- **Key tier-3/4:** Temple (`3/x`, built by sacrificing towers), Technological Terror (`x/4`). The "max temple" sacrifice mechanic has dedicated tutorials (e.g. Milk BTD "How To Get A MAX TEMPLE", ~2021) [Y-c4Qi].
- **Caveat:** several named examples are Speed / Bananza / Speed-with-Fire arenas, not Boosts Only (e.g. [Y-qYGP], [Y-r3EB], [Y-gbhe]).

### 2.3 Heli Pilot loadouts (Heli–Farm–Ice, Heli–Farm–Village): (a) agreed strong, but repeatedly nerfed

- **Evidence:**
  - lokeshFPS: "How To Play Heli Farm Ice – Easy Tutorial" (2023-12-12) [Y--Ezs], "Heli Farm Ice on SHORT MAPS is OP" (2023-12-29) [Y-eGM3], "This Heli Strategy Should Be Illegal!" (Heli/Farm/Village, 2025-12-08) [Y-t7pw], "The BEST Heli Pilot Combination" (Heli/Farm/Village, 2026-01-07) [Y-8wvo]
  - lokeshFPS: "Heli and Engi, the 2 strongest towers are banned for this tournament" (video description, 2024-11-12) [Y-CD60]. This is the most explicit top-player statement on tower strength found.
  - Counter-opinion: Asian Sensation, "This is why I don't use the Heli Pilot in BTD Battles *RAGE*" (2026-01-17; Heli/Farm/Village vs Cobra) [Y-fn0l]
  - Older: Boltrix "Eco META? Heli + Ice + Village (HIV)" (2018-04-11) [Y-yGM0], (c)
- **Nerfs since then:** v6.21 (2024-11-21) increased Downdraft cooldown from 0.2s to 0.233s and raised `4/x` from $15k to $16k [W-621]. v6.22 (2025-05-15) cut Downdraft blowback from 30–95% to 10–40% of the track [W-622]. Heli still appears as a top-creator pick in 2025-12 and 2026-01 [Y-t7pw], [Y-8wvo].
- **Map fit:** "Heli Farm Ice on SHORT MAPS is OP" [Y-eGM3]. Old fandom note: Heli is good on open maps (Battle Park, Offside, Pumpkin Patch) and bad on cramped ones (Ice Flow, Rally, Battle River), (c) [F-STRAT].

### 2.4 Monkey Engineer: (b) single explicit top-player statement

- "Heli and Engi, the 2 strongest towers" (lokeshFPS, 2024-11-12) [Y-CD60]
- ZigZagPower, "The Monkey Engineer Is Better Than You'd Expect..." (2026-10) [Y-WvbE]
- Asian Sensation, "Meet the BEST Monkey Engineer Strategy" (~2026-01) [Y-X8yG] and "This guy is INSANE with the Engineer" (~2026-07) [Y-OfvF]; titles only
- No 2025–2026 source names a full Engineer loadout. Older: Ninja–Farm–Engineer was in ZigZagPower's beginner top-3 (2023-09-18) [Y-wkp6].

### 2.5 Dart–Farm–Ace (DFA): (a) long-lived staple, still played in 2026

- **Evidence:**
  - Steam guide by 106462910: "Dart Monkey, Banana Farm, and either Monkey Ace or Bloonchipper", working on "almost all maps" except Ice Flow, Indoor Pools and Hydro Dam (posted 2016-05-25, updated 2023-08-21) [S-DFA]
  - Steam thread: "Dart, farm, ace is 100% better" (Kieran, 2018-04-07); "dart is far from being meta, Heli is cheaper" (Lilith Vampy, 2018-04-07) [S-DFH]
  - lokeshFPS, "Dart Farm Ace in 2026..." (2026-01-01); auto-summary: "the enduring power of the dart monkey, banana farm, and monkey ace strategy against high-level opponents" [Y-RhhG]
  - ZigZagPower, "7 Ways to EASILY Defend Round 13 Regen Rainbows" (2021-06-16): method 1 is "Dart farm ace" [Y-RAn_]
- **Patch notes:**
  - Dart buffs in v6.22 (2025-05-15): `3/x` pierce 40→50; `x/4` ability duration 11s→15s [W-622]
  - Dart nerf in v6.23 (2025-10-06): Super Monkey Fan Club now converts **7** darts instead of 10 [W-623]
  - Ace buffs in v6.22: `3/x` projectiles 8→10; pineapple cooldown 3s→2.5s [W-622]
- **Key tier-4s:** Juggernaut (`4/x` dart: camo-lead, ceramic damage), Super Monkey Fan Club (`x/4` dart ability), Ground Zero / Spectre (Ace) [S-DFA], [S-LATE].

### 2.6 Other loadouts seen at top level, 2024–2026: (b) single-creator evidence

| Loadout | Source (date) |
|---|---|
| Ice–Farm–Dartling (Boosts Only, Dreadbloon) | ZigZagPower "The Meta Strategies Have Completely Changed..." (2025-10-10) [Y-RWwg] |
| Dartling–Farm–Glue | Asian Sensation pro tourney (2025-03-26) [Y-LWcb]; Candyskill calls it his "2nd favorite" (2023-11-18) [Y-eD3x] |
| Ninja–Farm–Mortar | Candyskill "1st favorite" (2023-11-18) [Y-eD3x] |
| Triple Farm–Ace ("Super form ace" countered) | lokeshFPS "The NEW Strongest Meta Strategy" (2025-11-01) [Y-Hrer]; [Y-VZYB] |
| Sniper–Boat–Mortar; Sniper–Ice | ZigZagPower (2026-07-03) [Y-kGGW]; (2026-06-08) [Y-ipSS] |
| Wizard–Farm–Village | Asian Sensation (2026-06-16) [Y-xuOo] |
| Boomer–Spike Factory(–Farm) | lokeshFPS (2026-01-18) [Y-q4xP] |
| Cobra / Ninja aggression vs passive farmers | lokeshFPS "NOBODY Can Defend These Rushes" (2025-12-14) [Y-wHKf]; ZigZagPower Boomer+Cobra (2025-11-18) [Y-oYqA] |
| Dartling/Wizard/Cobra | Asian Sensation pro tourney top 16 (2025-11-21, "before the 6.23 update") [Y--ted] |

### 2.7 Pro-tournament rule signals

- Pro events have banned specific "meta" towers (Heli, Engi) [Y-CD60], [Y-Naoh] (2024-11).
- They have run "Dart tournaments" [Y-5bWd] (2024-07).
- They have banned right-side farm upgrades [Y-YGE] (2026-07).
- They often use "controlled, random tower sets in boost-only mode" (Asian Sensation grand finals, 2023-08-19) [Y-douZ].
- **Implication (inference, not a sourced claim):** right-side farm upgrades (Monkey Bank / BIA) and Heli/Engi are seen as strong enough to restrict.

---

## 3. Why these loadouts work: the recurring pattern

**(a) Agreed across eras:** nearly every top loadout is **[income tower] + [cheap early/rush-defense tower] + [late-game/MOAB tower]**.

- **Income slot:** Banana Farm in most named loadouts, from the 2016 Steam guides through 2026 creator videos [S-DFA], [S-COMBOS], [Y-RhhG], [Y-xRC8], [Y-8wvo].
  - "dart and farm is the standard … best overall for most maps" (Youtube – LYBRTY, 2016-06-13) [S-COMBOS], (c)
  - Non-farm income towers: Sniper `x/4` supply drop ("Why the sniper is the *BEST* farm", ZigZagPower 2024-04-01) [Y-ivfQ]; Heli `x/4` crates [W-621]; pure eco-send loadouts (Chipper–Glue–Ace, "prioritizing high-income eco production over traditional farming") [Y-T3ps]
- **Early/rush-defense slot:** dart, wizard (Apprentice), boomer, heli, chipper. Must handle round 4 spaced pinks, round 8 yellows, round 10–12 leads/camo-leads and the round 13 regrow rainbow/zebra all-out [F-STRAT], [Y-RAn_], [S-LATE].
- **MOAB/late slot:** Ace (Ground Zero/Spectre), Super (Temple/Tech Terror), Chipper (shred/stall), Ice (Absolute Zero stall), Sniper (Cripple MOAB), Bomb (Mauler/Assassin) [S-LATE], [F-STRAT].
- **Camo-lead coverage** must exist by round 12 [F-STRAT], [S-SAFE].

## 4. Map-type guidance

| Map trait | Guidance | Class |
|---|---|---|
| Short maps (favored in high arenas [W-ARENA]) | Heli–Farm–Ice "OP" on short maps (2023-12-29) [Y-eGM3]. Power Lock "a MUST on short maps" (Candyskill, 2023-11-18) [Y-eD3x]. Short maps (Indoor Pools, Hydro Dam, Zen Garden) are where early rushes (round 13) end games before farms pay off [S-DFA] (2016/2023), [F-STRAT] | (b) / (c) |
| Little build space (Ice Flow, Battle River, Hydro Dam) | Farms and Helis need space. "Ice flow allows only one farm" [S-DFA]; farm space hard on Battle River [S-ECOFARM] (2017) | (c) but structurally plausible |
| Water-heavy maps | Buccaneer/Sub loadouts: Boat–Mortar–Farm (Water Hazard; ZigZagPower 2023-09-18) [Y-wkp6]; Boat–Ice–Village eco on Snowy Castle (fandom, "March 2018") [F-STRAT] | (b)/(c) |
| Multiple exits, or sent bloons enter near the exit | Spike Factory weak [F-STRAT] | (c) |
| Long / open maps | Late game favors Super / Chipper / Mortar (JezuzLizard, 2016) [S-COMBOS]; Heli good on open maps [F-STRAT] | (c) |

**Gap:** no source maps the current 65-map pool to loadouts. lokeshFPS's paid Discord advertises a "full list of meta strats on every map" [Y-OmuA], which is not public.

## 5. Key tier-4s / signature upgrades (by frequency in sources)

- **Farm:** Banana Research Facility `4/x` and BIA `x/4`. The 4/x plan (sell plantations, buy 4/0 then 4/2) appears in 4 or more older guides [S-DFA], [S-ECOFARM], [F-STRAT]. BIA appears in 2026 Asian Sensation chapters ("Securing the BIA farm", "BIA establishment") [Y-lBio], [Y-GIG2].
- **Dart:** Juggernaut `4/x`; Super Monkey Fan Club `x/4` (nerfed to 7 darts in v6.23) [W-623].
- **Chipper:** Super Wide Funnel `3/x`; Omni-Shredder `4/x` [W-620].
- **Super:** Temple (`3/x` with sacrifices); Tech Terror `x/4` [Y-VZYB], [S-LATE].
- **Ace:** Ground Zero, Spectre [S-DFA], [S-LATE].
- **Tack:** Blade Maelstrom `x/4` (R13 rush answer) [F-STRAT].
- **Boomer:** Turbo Charge `x/4` [F-STRAT], [Y-RAn_].
- **Ninja:** Sabotage Supply Lines `x/4` (slow cut from −50% to −40% in v6.23) [W-623], [S-LATE].
- **Ice:** Absolute Zero `x/4` (slow cut from −50% to −45% in v6.19) [W-619].
- **Sniper:** Supply Drop `x/4` (cash); Cripple MOAB `4/x` [W-621], [Y-ivfQ].
- **Bomb:** MOAB Mauler / MOAB Assassin; Bloon Impact `4/x` [S-LATE].

## 6. Excluded / not used for conclusions

- **Flash BTD Battles:** fandom strategy page sections "Strategies requiring Battle Score 0/50/250/500" and most of the "Specific Strategy List" (Flash maps such as Bloontonium Mine, Rally, Battle River) [F-STRAT]. MechaGuides is a mirror of the same text.
- **Bloons TD Battles 2:** bloonswiki "Strategy:Bloons TD Battles 2/Loadouts", Charlie INTEL, ScreenRant, TouchTapPlay, Boltrix "(Bloons TD Battles 2)" videos, Steam app 1276390 threads.
- **HubPages "Bloon Battles Strategy Guide: Assault":** version unclear (mentions 4-tower picks on "PC, or flash"); not used.
