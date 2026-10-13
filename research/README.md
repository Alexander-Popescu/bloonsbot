# bloonsBot research: index

Target: **Bloons TD Battles 1, Steam/macOS v6.24**, all 66 maps. **Scope: Assault in the Boosts Only arena** (forced Tower Boost, Bloon Boost, Red Hot Spikes; no energy cost; 0 s global power cooldown; see `docs/strategy/README.md`). The files were first written against ClassicRules; ClassicRules-specific facts are labelled "(ClassicRules; not our scope)". Every other rule and stat below applies.
Source of truth: decrypted game data in `game_data/Assets/JSON/` (read-only; see `tools/extract_jet.py`), plus the game binary for hard-coded rules. Web sources are secondary and cited per claim.

## Files

| Area | File(s) | Contents |
|---|---|---|
| Rules & economy | `economy_and_rules.md` | Mode/ruleset layering, start values, income tick, selling, send queue, energy, round timing |
| Bloons | `bloons.md` | Health, children, RBE, speed, immunities, MOAB scaling |
| Sends | `bloon_sends.md` | All 25 sends: cost, eco, unlock round, camo/regrow cost; derived eco/$, RBE/$, payback |
| Rounds | `rounds.md` | Rounds 1–43 group-by-group, RBE, timings; generator for rounds 44+ |
| Towers | `towers/<tower>.md` (22) | Base stats, weapons, upgrades, all 21 crosspath combos with cost/sell/DPS |
| Tower schema | `towers/_schema_group_a.md`, `_schema_group_b.md` | File formats, upgrade-resolution model, damage-type matrix |
| Powers | `powers.md`, `powers/{tower,bloon,economy,sabotage,track}.md` | 65 usable powers: cooldowns, uses, effects, unlock chains, counters |
| Maps | `maps/_index.md`, `maps/<map>.md` (66), `maps/_schema.md` | Paths, routes, lengths, red travel time, water/blocked share, symmetry |
| Placement | `maps/placement.md`, `maps/masks/*.png`, `tools/decode_mask.py` | Exact tower placement rule (from the binary) + decoded masks; `check <map> <side> <Tower> x y` |
| Strategy | `strategy/meta_loadouts.md`, `build_orders.md`, `powers_meta.md`, `rushes.md`, `counters.md`, `mechanics_tips.md`, `patch_history.md`, `terminology.md`, `sources.md` | Online meta, rush calendar, counter matrix, patch history |
| Generators | `_gen/*.py`, `towers/_gen/` | Scripts that produced the tables. Some `_gen/*.py` still point at the session scratchpad and need path fixes before re-running |

## Core constants (Assault, Boosts Only; confirmed in data/binary)

- **Mode loading order:** Default.mode → Medium.mode → Assault.mode → ruleset mode (BoostsOnly.mode for us; ClassicRules.mode is not our scope). Each file overrides only the keys it contains.
- **Starting state:** $650 cash, 150 lives, 250 income.
- **Income:**
  - Paid every 6 s.
  - Can't go below 0, has no cap, never decays.
  - Each send changes income the moment it's bought.
- **Eco sends:** most give +1 eco per $25 (0.04 eco/$), so they pay back in about 150 s.
- **Send queue:** at most 5, processed one at a time in order.
- **Camo/regrow cost:** camo ×2.2, regrow ×1.8, both ×3.96. Not available on MOAB-class sends, and neither changes eco.
- **Send unlock round:** the shown round = file value + 2.
  - Pinks 4, Leads 10, Zebras 11, Ceramics 15, MOAB 18, BFB 20, ZOMG 22. Grouped versions come later.
  - Regrow unlocks at round 8, camo at round 12.
- **Round numbering:** the HUD round equals the internal counter. Round 1 is the first played; entry 0 is a placeholder.
- **Next round:** starts 4.5 s after spawning finishes, regardless of whether bloons are cleared. The first round waits 6 s.
- **Rounds 44+:** generated from a seeded random generator shared by both players, with no cap.
- **Leaks:** cost lives equal to the bloon's full RBE.
  - A ceramic costs 104 lives.
  - Any MOAB-class leak exceeds 150 lives, so a single leak loses the game.
- **MOAB-class health:**
  - Sent MOAB-class bloons have half health below round 30.
  - All MOAB-class health × (1 + 0.4·(round − 31)) after round 31.
- **Bloon speed:** no speed ramp in this mode (`SpeedModifier` 0).
- **Selling:** refunds 80%, with no decay.
- **Tower attack interval:** CooldownTime + FireDelayTime, in seconds.
- **Crosspaths:** 21 combos per tower (one path up to 4, the other up to 2).
- **Damage types:**
  - Piercing and Fire can't hit lead.
  - Explosive can't hit black or zebra.
  - Ice can't hit white or zebra.
  - Plasma hits everything.
  - Juggernaut hurts only ceramics, MOABMauler only MOAB-class, Foam only lead.
- **Powers:**
  - Forced loadout of 3 powers: Tower Boost, Bloon Boost, Red Hot Spikes.
  - No energy cost and 0 s global cooldown. (ClassicRules; not our scope: each use cost 1 Battle Energy, with a 4 s global cooldown.)
  - Uses per match come from each power's own count.
  - Mega Boosts are banned in this mode.
  - Powers start the match about half-charged (inferred).
- **Assault limits:** `TowerBoostLimit`, `BloonBoostLimit` and `RedHotSpikesLimit` in Assault.mode are never read by the game.
- **Map edges and placement:** masks are 240×320 cells; there is no explicit distance-from-path rule (the painted blocked band enforces it).
- **Overlap:** tower circles may touch but not overlap. Engineer sentries can be overlapped.

## Reconciled conflicts between reports

- **Assault power limits:** the powers report says these limits are unknown. The economy report shows they're never read. The economy report is right.
- **"Boost → … → MegaBoost" chain:** this chain doesn't exist; Mega Boosts belong to no unlock chain.
- **Unlock round offset:** the wiki lists raw unlock rounds. The +2 offset is confirmed four ways: the binary, Speed mode, patch notes and player reports.

## Open questions to verify in-game (Sandbox/Training/private match)

Highest impact for the bot first:
1. **Screen-to-mask transform** (runtime scale factor, side rectangles) and which of `_left`/`_right` is the local side. Calibrate from known waypoints.
2. **Power cooldown multiplier.** Does `PowerCooldownMultiplier` 0.5556 apply? (Global cooldown is 0 in Boosts Only; the 4 s figure is ClassicRules; not our scope.) Do powers really start the match half-charged?
3. **What the opponent can see/infer mid-match** (cash, income, queued sends). This decides how the bot reads opponent decisions.
4. **Game tick rate.** It caps every cooldown at or below one tick (Energy Beacon, Tech Terror, Ray of Doom).
5. **Upgrade resolution edge cases:**
   - same-depth multi-match (White Hot Spikes, Enhanced Freeze);
   - file order vs purchase order (Bloonchipper).
6. **Bank/interest timing:**
   - whether the +30/+80 income per round is cumulative;
   - interest vs deposit order;
   - what happens to the bank on sell.
7. **Frozen-bloon immunity per damage type**; regrow timing.
8. **Village buff stacking**; behaviour when Overclock and Call To Arms overlap.
9. **Children of sent BFB/ZOMG:** do they also get half health?
10. **Alternate 2.0 s round delay:** what condition triggers it?
11. **Map link flags** (underground vs teleport); which spawn node natural bloons use on multi-spawn maps.
12. **Map pool:** the Boosts Only arena map pool is server-side and not in local data.

Full per-topic open-question lists are at the end of each file.

## Strategy-source caveat

- **Top-level play mostly uses the Boosts Only arenas** (our scope), which allow only Tower Boost, Bloon Boost and Red Hot Spikes. Full-power (ClassicRules; not our scope) meta is mostly undocumented and not needed.
- **Detailed text build orders are from 2016–2018.** The 2025–26 meta comes from video titles and summaries:
  - Chipper loadouts are dominant.
  - Super Temple and Heli loadouts are also strong.
  - Banana Farm appears in nearly every loadout.
