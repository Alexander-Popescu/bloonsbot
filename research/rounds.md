# Natural rounds — Bloons TD Battles (Steam/macOS 6.24, "multiplatform")

Scope: the natural (non-sent) bloon rounds that both players receive in Assault mode in the Boosts Only arena (rounds are identical under ClassicRules; not our scope). All values come from the decrypted game data unless a row says otherwise. Values taken from the game binary (`BTDB-Steam`, x86_64, inspected read-only with `objdump`/`nm`) give the function and address.

## 1. Sources

| What | Source |
|---|---|
| Round definitions (the only `.rounds` file in the data) | `game_data/Assets/JSON/GameModeDefinitions/Default/Default.rounds` |
| Rules that apply to every match (`RoundFiles`, timing multipliers, difficulty ramps) | `GameModeDefinitions/Default/Default.mode` (`Setup.RoundFiles = ["Default/Default.rounds"]`) |
| Assault mode overrides | `GameModeDefinitions/Modes/Assault.mode` (only GiveCashAmount, MinGiveCashAmount, TowerBoostLimit, BloonBoostLimit, RedHotSpikesLimit: **no round/timing overrides**) |
| ClassicRules overrides | `GameModeDefinitions/Modes/ClassicRules.mode` (LobbyRules only), `RuleSets/ClassicRules.ruleset` (UI only): **no round/timing overrides** |
| Bloon RBE / health / speed | `BloonDefinitions/<Type>.bloon` (`RBE`, `InitialHealth`, `BaseSpeed`, `SpeedMultiplier`, `ChildBloons`) |
| Parsing, scaling, spawning, freeplay | binary functions `CRoundFactory::Create`, `CRoundFactory::Instantiate`, `CRoundFactory::ConstructFreeplayRound`, `GenerateBloonType`, `GetBloonCount`, `GenerateInterval`, `CBloonWave::CBloonWave`, `CBloonWave::Process`, `CRound::GetDuration`, `CRoundManager::StartRound`, `CGameRules::GetBloonSpeedModifier`, `CGameRules::GetBloonInitialHealthModifier`, `CGameRuleFactory::Create`, `CGameRules::CGameRules` |

No other file in the data defines rounds. I grepped the tree for `.rounds`, `RoundFiles`, `Waves`. The `Difficulty/*.mode` files contain a `_Rounds` array, but the leading underscore means the parser never reads it (the parser reads only the key `Rounds`, string at 0x100b57322). They also point `RoundFiles` at themselves, and they only apply to the Easy/Medium/Hard difficulty options, not to multiplayer Assault.

**Wiki cross-check: not possible.** bloonswiki.com has no page listing multiplatform Battles rounds. The page named in the task, `List_of_rounds_in_BATTD`, covers *Bloons Adventure Time TD*. The `Round` page links to `List of rounds in Battles (multiplatform)`, but the API returns `missingtitle` for it (the page does not exist). The game data below is therefore the only source. One check is possible: the round `Hint` strings name **odd** BTD5 rounds (`Round 1`, `Round 3`, … `Round 85`). That fits the known claim that multiplatform Battles is built from BTD5 rounds offset by one from the Flash version. The `BloonSpawnTimeMul = 0.666666` multiplier (below) fits the claim that group timings are about 34% shorter.

## 2. Units and how rounds are executed (verified in the binary)

* **Time** is in seconds. `StartTime` and `Duration` are floats in the same unit as all the other rule timers, for example `GiveCashTimer = 6.0`, which is the known 6-second income tick, and `InitialRoundDelay = 6`. `CBloonWave::Process` adds the frame delta (`SGameTime`) to the wave timer.
* **HUD round number = internal round counter = array index in `Rounds` (no offset). Verified in the binary:**
  * `CRoundManager::CRoundManager` (0x100155b50) initialises the current-round crypt-var (+0x28) to **0**.
  * `CRoundManager::StartNextRound` (0x100157046) calls `StartRound(current + 1)`. `CGameScreen::StartRound` (0x1004d2c58) calls it for both players' round managers. `CRoundManager::StartRound(r)` sets `CRoundFactory.round = r` (0x10015709b), instantiates `Rounds[r]` (`CRoundFactory::Instantiate`, 0x1000943fa…) and stores r in +0x28.
  * The in-game HUD text is `StringHelper::Format("Round %d", roundManager+0x28)`, with the value passed through unmodified (`CGameHudScreen::HandleEvent(CRoundStartedEvent)` 0x10056dc76–0x10056dce9). The "Round %d" / "Round %d/%d" round-start banner (`CRoundStartDisplay::HandleEvent(CRoundStartedEvent)` 0x100436b62–0x100436c37) also uses the same raw counter.
  * So the **first round played is round 1 = `Rounds[1]` (20 Red)**, shown as "Round 1". `Rounds[0]` (`Hint: "Round 0"`, no waves) is a placeholder: the counter sits at 0 before the first `StartNextRound`. Every rule that takes a round number (MOAB health ramp, speed ramp, send unlocks, the freeplay offset 43) uses this same counter, so **internal round = displayed round**. One caveat: I did not trace who calls `CRoundManager::SetCurrentRound` at match start (`Setup.StartRound = 0` in Default.mode). With the value 0, the first round is 1 as described.
  * The file has **44 entries (rounds 0–43)**. The `Hint` strings are BTD5 round labels (odd BTD5 rounds), *not* the Battles round number.
* **Timing multipliers.** `CRoundFactory::Create` (0x100093920–0x100093dc3) reads two `CGameRules` crypt-vars: +0xbc, which is the JSON key `BloonSpawnTimeMul` (`SGameRulesInfo+0x58`, mapped in `CGameRules::CGameRules` at 0x10029c550), and +0xcc, which is `BloonSpawnGapMul` (`+0x5c`). For every wave:
  * `effStart = StartTime × BloonSpawnTimeMul`
  * `effDuration = max'(Duration) × BloonSpawnTimeMul × BloonSpawnGapMul`. Here `max'(d) = d` if `d > 0.1`, else `0.1` (constant 0.1 at 0x100b10dd8/0x100b10d90), so a `Duration` of 0 becomes 0.1 s before scaling.
  * Values in force (`Default.mode`, not overridden by Assault/ClassicRules): `BloonSpawnTimeMul = 0.666666`, `BloonSpawnGapMul = 1.0`. So effective times are **0.666666 × raw** (about 33.3% shorter).
  * **Yes, both multipliers apply to natural rounds.** `CRoundFactory::Create` is the parser for the `.rounds` files listed in `RoundFiles` (Default.rounds), and it applies them to every wave at parse time. `ConstructFreeplayRound` applies the same pair to generated rounds. (Whether they *also* affect player sends is a separate question for the sends research; the key names suggest the same `BloonSpawn*` family.)
* **Spacing within a group.** `CBloonWave::CBloonWave` (0x10034aaae) sets `interval = effDuration / Count` and `timer = −effStart`. Each frame, `CBloonWave::Process` (0x10034ab98) adds dt to the timer. When `timer ≥ interval` it spawns **one** bloon and subtracts `interval`. So bloon *i* (1…Count) spawns at **`effStart + i × effDuration / Count`**. The first bloon comes one interval after `effStart`, the last at `effStart + effDuration`, and at most one bloon spawns per frame. Active spawn modifiers (powers and sends that alter spacing) multiply `interval` (`SBloonSpawnModifier`, not covered here).
* **Round spawn window.** `CRound::GetDuration` (0x10029bd2c) returns `max over waves (effStart + effDuration)`. Round RBE is accumulated by `CRound::AddWave(wave, RBE(type) × Count)` (0x10029bea5). The RBE comes from `CBloon::GetRBE` (the `.bloon` `RBE` field).
* **Camo/regrow flags.** `IsCamo` and `IsRegen` are read per wave. `CRoundFactory::ModifyWave` (0x10009386e) then applies `BloonLevelOffsets` (shifting the type up or down, clamped Red…ZOMG), sets camo if the type is in `BloonsForcedCamo`, and clears regen if `DisableRegenBloons`. All three are empty/false in `Default.mode`, so Assault/ClassicRules are unaffected.
* **Round progression.** `CGame::ProcessGame` (≈0x1002147de–0x1002148c4) raises `CRoundEndedEvent` once `CRoundManager::HasRoundFinishedSpawning()` is true for the local and the opponent round managers. With `PauseBetweenRounds = true` (`Default.mode`) there is an extra condition: a container at game+0x30a8 must be empty. Its meaning is UNKNOWN; it may be the set of bloons still on track. `CGameScreen::HandleEvent(CRoundEndedEvent)` (0x1004d7914) then has the host schedule round `current+1` with a timer of **4.5 s** (float 0x100b21230, and `now + 4.5` double 0x100b21c70 in the `SHostStartingARound` network message). A second branch, whose condition is UNKNOWN, uses **2.0 s** (0x100b0f114, 0x100b21c78). Both players' round managers start the next round together (`CGameScreen::StartRound` loops over both, 0x1004d2c72). `InitialRoundDelay = 6` (seconds) delays the first round (round 1).

### Round limits and what happens after the last defined round

* The rounds file defines rounds **0–43**. There is **no hard round cap** in Assault: `CRoundManager::StartRound` falls back to `CRoundFactory::ConstructFreeplayRound()` whenever no round file defines index r (0x100157119). Rounds keep coming until a player runs out of lives.
* `TargetRound = 75` (`Default.mode`, `SGameRulesInfo+0x4`) is read, but in this research I did not find it used in Assault (it is plausibly the win condition for single-player/difficulty modes: Easy 50 / Medium 43 / Hard 85). UNKNOWN for Assault.
* Private matches can set a round limit (`roundLimit`, `RoundLimitInfo`, `eNET_OpponentRoundLimitHit`, `RoundLimit` end reason). Public Assault has no such field in the data.
* `SuddenDeathRound` (`SGameRulesInfo+0x8`) exists, but no Assault/ClassicRules file sets it.

### Late-game scaling that applies to *all* bloons, natural and sent (verified)

* **MOAB-class health.** `CGameRules::GetBloonInitialHealthModifier(type, round)` (0x10029cca4): for types ≥ 0x1000 (MOAB, BFB, ZOMG), `mult = 1 + (round − DifficultyMOABHealthRound) × DifficultyMOABHealthIncreasePerRound` when `round > DifficultyMOABHealthRound`, else 1. Each MOAB-class layer's `InitialHealth` is multiplied by `mult` when the bloon is created (`CBloonFactory::Instantiate` 0x100084024, `CBloonManager::Add` 0x100109e66). The result is then multiplied by the `BloonInitialHealthModifier` map, which is empty in Default. Values: `DifficultyMOABHealthRound = 31`, `DifficultyMOABHealthIncreasePerRound = 0.4`. **round 32 → ×1.4, round 40 → ×4.6, round 43 → ×5.8, round 50 → ×8.6.** `round` is the round manager's current-round crypt-var (+0x28), the same counter that indexes `Rounds`.
* **Bloon speed.** `CBloon::GetBloonSpeed` (0x1001729ea) = `BaseSpeed × (SpeedMultiplier + GetBloonSpeedModifier(round))`. Here `GetBloonSpeedModifier(r) = max(1, 1 + (r − DifficultyBloonSpeedRound) × DifficultyBloonSpeedIncreasePerRound) × SpeedModifier` (0x10029cd4c). `BaseSpeed` is stored × f32(9/14) (file 70 → 45, `CBloonFactory::Create` @0x100082bb3). Corrected 2026-10-21 (ROADMAP H9): an Assault game layers `Difficulty/Medium.mode`, so `SpeedModifier = 0.05` (`bloons.md` §2; the engine's `gd.rules.speed_modifier`), not 0.0 (`Default.mode`): for r ≤ 31 every bloon moves at `45 × (SpeedMultiplier + 0.05)` px/s (Red 47.25), and from round 32 the term grows by 0.01 per round. Engine: `bloonsim/engine/bloons.py` `bloon_speed`, trace-verified (`[verify1]`).
* `DifficultyMOABFullStrengthRound = 30` is parsed (`SGameRulesInfo+0x44` → `CGameRules+0x3c`), but neither function above uses it. Its effect is UNKNOWN; it is possibly a reduced-health rule for early *sent* MOABs.

## 3. Bloon reference used for RBE

| Bloon | RBE (file) | Layer HP | Children | Engine speed, rounds ≤ 31 = 45 × (mult + 0.05) (px/s) |
|---|---|---|---|---|
| Red | 1 | 1 | — | 47.25 (45×1.05) |
| Blue | 2 | 1 | Red | 65.25 (45×1.45) |
| Green | 3 | 1 | Blue | 83.25 (45×1.85) |
| Yellow | 4 | 1 | Green | 146.25 (45×3.25) |
| Pink | 5 | 1 | Yellow | 159.75 (45×3.55) |
| Black | 11 | 1 | Pink, Pink | 83.25 (45×1.85) |
| White | 11 | 1 | Pink, Pink | 92.25 (45×2.05) |
| Lead | 23 | 1 | Black, Black | 56.25 (45×1.25) |
| Zebra | 23 | 1 | Black, White | 83.25 (45×1.85) |
| Rainbow | 47 | 1 | Zebra, Zebra | 101.25 (45×2.25) |
| Ceramic | 104 | 10 | Rainbow, Rainbow | 114.75 (45×2.55) |
| MOAB | 616 | 200 | Ceramic, Ceramic, Ceramic, Ceramic | 47.25 (45×1.05) |
| BFB | 3164 | 700 | MOAB, MOAB, MOAB, MOAB | 13.5 (45×0.3) |
| ZOMG | 16656 | 4000 | BFB, BFB, BFB, BFB | 10.35 (45×0.23) |

RBE = the `.bloon` `RBE` field, which already includes children (e.g. MOAB 616 = 200 + 4×104). Camo and regrow do not change RBE. *Scaled RBE* applies the MOAB-class health multiplier to every MOAB-class layer (BFB children are MOABs and are scaled too; ceramics are not).

## 4. Round summary (rounds 0–43)

`Window` = effective spawn window = max(effStart+effDuration), in seconds from round start. `Scaled RBE` includes the MOAB-class health multiplier (it differs from RBE only for rounds > 31 that contain MOAB-class bloons). Cumulative columns sum from round 1.

| Round | BTD5 hint | Groups | Bloons | Types | Camo | Regrow | RBE | Scaled RBE | Window (s) | Cum. RBE | Cum. scaled RBE |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | Round 0 | 0 | 0 | — |  |  | 0 | 0 | 0 | 0 | 0 |
| 1 | Round 1 | 1 | 20 | Red |  |  | 20 | 20 | 11.675 | 20 | 20 |
| 2 | Round 3 | 3 | 25 | Red, Blue |  |  | 30 | 30 | 9.136 | 50 | 50 |
| 3 | Round 5 | 3 | 30 | Red, Blue |  |  | 55 | 55 | 11.039 | 105 | 105 |
| 4 | Round 7 | 4 | 50 | Red, Blue, Green |  |  | 85 | 85 | 17.875 | 190 | 190 |
| 5 | Round 9 | 1 | 30 | Green |  |  | 90 | 90 | 12.638 | 280 | 280 |
| 6 | Round 11 | 4 | 34 | Red, Blue, Green, Yellow |  |  | 74 | 74 | 12.13 | 354 | 354 |
| 7 | Round 13 | 3 | 127 | Red, Green, Yellow |  |  | 185 | 185 | 20.556 | 539 | 539 |
| 8 | Round 15 | 4 | 40 | Red, Green, Yellow, Pink |  |  | 91 | 91 | 17.23 | 630 | 630 |
| 9 | Round 17 | 3 | 22 | Yellow |  | yes | 88 | 88 | 8.667 | 718 | 718 |
| 10 | Round 19 | 4 | 26 | Green, Yellow, Pink |  | yes | 101 | 101 | 10.523 | 819 | 819 |
| 11 | Round 21 | 4 | 26 | Pink |  |  | 130 | 130 | 8.667 | 949 | 949 |
| 12 | Round 24 | 2 | 21 | Green | yes |  | 63 | 63 | 6 | 1012 | 1012 |
| 13 | Round 25 | 1 | 31 | Yellow |  | yes | 124 | 124 | 11.42 | 1136 | 1136 |
| 14 | Round 27 | 4 | 265 | Red, Blue, Green, Yellow |  |  | 545 | 545 | 20.678 | 1681 | 1681 |
| 15 | Round 29 | 2 | 37 | Yellow, Pink |  | yes | 160 | 160 | 10.408 | 1841 | 1841 |
| 16 | Round 31 | 3 | 20 | Zebra |  | yes | 460 | 460 | 10 | 2301 | 2301 |
| 17 | Round 33 | 1 | 20 | Yellow | yes |  | 80 | 80 | 17 | 2381 | 2381 |
| 18 | Round 35 | 3 | 65 | Pink, White, Rainbow |  |  | 685 | 685 | 17.472 | 3066 | 3066 |
| 19 | Round 37 | 5 | 72 | Black, White, Lead, Zebra | yes |  | 1092 | 1092 | 29.007 | 4158 | 4158 |
| 20 | Round 39 | 5 | 78 | Black, White, Lead, Zebra, Rainbow |  |  | 1986 | 1986 | 29.311 | 6144 | 6144 |
| 21 | Round 41 | 2 | 120 | Black, Zebra |  |  | 2040 | 2040 | 30.805 | 8184 | 8184 |
| 22 | Round 43 | 2 | 17 | Rainbow, Ceramic |  |  | 1198 | 1198 | 6.173 | 9382 | 9382 |
| 23 | Round 45 | 3 | 233 | Pink, Lead, Rainbow |  |  | 2359 | 2359 | 52.667 | 11741 | 11741 |
| 24 | Round 47 | 2 | 82 | Pink, Ceramic | yes |  | 1598 | 1598 | 16.43 | 13339 | 13339 |
| 25 | Round 49 | 6 | 411 | Green, Zebra, Rainbow, Ceramic |  | yes | 4771 | 4771 | 36.896 | 18110 | 18110 |
| 26 | Round 51 | 2 | 38 | Rainbow, Ceramic |  | yes | 2926 | 2926 | 14.085 | 21036 | 21036 |
| 27 | Round 53 | 4 | 83 | Pink, MOAB | yes |  | 2248 | 2248 | 30.073 | 23284 | 23284 |
| 28 | Round 55 | 5 | 41 | Ceramic, MOAB |  |  | 4776 | 4776 | 19.253 | 28060 | 28060 |
| 29 | Round 57 | 3 | 44 | Rainbow, MOAB |  |  | 4344 | 4344 | 17.483 | 32404 | 32404 |
| 30 | Round 59 | 2 | 78 | Lead, Ceramic | yes |  | 5844 | 5844 | 18.653 | 38248 | 38248 |
| 31 | Round 61 | 2 | 155 | Zebra, MOAB |  | yes | 6530 | 6530 | 13.333 | 44778 | 44778 |
| 32 | Round 63 | 4 | 197 | Lead, Ceramic |  |  | 14413 | 14413 | 28.169 | 59191 | 59191 |
| 33 | Round 65 | 5 | 225 | Zebra, Rainbow, Ceramic, MOAB, BFB |  |  | 18966 | 21846 | 41.333 | 78157 | 81037 |
| 34 | Round 67 | 3 | 25 | Ceramic, MOAB |  |  | 7720 | 10120 | 17.623 | 85877 | 91157 |
| 35 | Round 69 | 2 | 130 | Lead, Ceramic |  | yes | 8660 | 8660 | 39.38 | 94537 | 99817 |
| 36 | Round 71 | 2 | 40 | Ceramic, MOAB |  |  | 9280 | 13280 | 11.033 | 103817 | 113097 |
| 37 | Round 73 | 3 | 11 | MOAB, BFB |  |  | 11872 | 23392 | 17.967 | 115689 | 136489 |
| 38 | Round 75 | 7 | 35 | Lead, MOAB, BFB |  |  | 12600 | 27440 | 15.058 | 128289 | 163929 |
| 39 | Round 77 | 2 | 19 | MOAB, BFB |  |  | 24444 | 57404 | 39.28 | 152733 | 221333 |
| 40 | Round 79 | 2 | 507 | Rainbow, BFB |  | yes | 45648 | 83448 | 40 | 198381 | 304781 |
| 41 | Round 81 | 1 | 9 | BFB |  |  | 28476 | 82476 | 13.333 | 226857 | 387257 |
| 42 | Round 83 | 4 | 180 | Ceramic, MOAB |  |  | 34080 | 60480 | 40.133 | 260937 | 447737 |
| 43 | Round 85 | 1 | 1 | ZOMG |  |  | 16656 | 64656 | 0.067 | 277593 | 512393 |

## 5. Bloon groups (every natural round)

Groups are sorted by start time within each round. *Raw* = file values. *Eff* = after `BloonSpawnTimeMul`/`BloonSpawnGapMul` (×0.666666; a raw duration ≤ 0.1 is first clamped to 0.1). `Interval` = effDuration/Count = spacing between consecutive bloons. `First`/`Last` = spawn times of the first and last bloon (s from round start). Group order in the file is not the spawn order.

| Round | # | Bloon | Flags | Count | Start raw | Dur raw | Start eff | Dur eff | Interval eff | First | Last | RBE |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | Red | — | 20 | 0 | 17.5125 | 0 | 11.675 | 0.5837 | 0.584 | 11.675 | 20 |
| 2 | 1 | Red | — | 10 | 0 | 5.139 | 0 | 3.426 | 0.3426 | 0.343 | 3.426 | 10 |
| 2 | 2 | Blue | — | 5 | 5.71 | 2.284 | 3.807 | 1.523 | 0.3045 | 4.111 | 5.329 | 10 |
| 2 | 3 | Red | — | 10 | 8.565 | 5.139 | 5.71 | 3.426 | 0.3426 | 6.053 | 9.136 | 10 |
| 3 | 1 | Blue | — | 10 | 0 | 5.139 | 0 | 3.426 | 0.3426 | 0.343 | 3.426 | 20 |
| 3 | 2 | Red | — | 5 | 5.71 | 2.284 | 3.807 | 1.523 | 0.3045 | 4.111 | 5.329 | 5 |
| 3 | 3 | Blue | — | 15 | 8.565 | 7.994 | 5.71 | 5.329 | 0.3553 | 6.065 | 11.039 | 30 |
| 4 | 1 | Blue | — | 10 | 0 | 5.14 | 0 | 3.427 | 0.3427 | 0.343 | 3.427 | 20 |
| 4 | 2 | Green | — | 5 | 5.71 | 4.95 | 3.807 | 3.3 | 0.66 | 4.467 | 7.107 | 15 |
| 4 | 3 | Red | — | 20 | 11.8125 | 10.85 | 7.875 | 7.233 | 0.3617 | 8.237 | 15.108 | 20 |
| 4 | 4 | Blue | — | 15 | 22.82 | 3.992 | 15.213 | 2.661 | 0.1774 | 15.391 | 17.875 | 30 |
| 5 | 1 | Green | — | 30 | 0 | 18.957 | 0 | 12.638 | 0.4213 | 0.421 | 12.638 | 90 |
| 6 | 1 | Yellow | — | 2 | 0 | 0.571 | 0 | 0.381 | 0.1903 | 0.19 | 0.381 | 8 |
| 6 | 2 | Green | — | 12 | 3.8 | 6.281 | 2.533 | 4.187 | 0.3489 | 2.882 | 6.721 | 36 |
| 6 | 3 | Blue | — | 10 | 10.24 | 3.804 | 6.827 | 2.536 | 0.2536 | 7.08 | 9.363 | 20 |
| 6 | 4 | Red | — | 10 | 13.62 | 4.575 | 9.08 | 3.05 | 0.305 | 9.385 | 12.13 | 10 |
| 7 | 1 | Red | — | 100 | 0 | 27.42 | 0 | 18.28 | 0.1828 | 0.183 | 18.28 | 100 |
| 7 | 2 | Yellow | — | 4 | 11.42 | 1.354 | 7.613 | 0.903 | 0.2257 | 7.839 | 8.516 | 16 |
| 7 | 3 | Green | — | 23 | 17.13 | 13.704 | 11.42 | 9.136 | 0.3972 | 11.817 | 20.556 | 69 |
| 8 | 1 | Red | — | 20 | 0 | 10.85 | 0 | 7.233 | 0.3617 | 0.362 | 7.233 | 20 |
| 8 | 2 | Pink | — | 3 | 12.42 | 0.83 | 8.28 | 0.553 | 0.1844 | 8.464 | 8.833 | 15 |
| 8 | 3 | Green | — | 12 | 15.13 | 8 | 10.087 | 5.333 | 0.4444 | 10.531 | 15.42 | 36 |
| 8 | 4 | Yellow | — | 5 | 23.195 | 2.65 | 15.463 | 1.767 | 0.3533 | 15.817 | 17.23 | 20 |
| 9 | 1 | Yellow | regrow | 8 | 0 | 4 | 0 | 2.667 | 0.3333 | 0.333 | 2.667 | 32 |
| 9 | 2 | Yellow | regrow | 7 | 5 | 3.5 | 3.333 | 2.333 | 0.3333 | 3.667 | 5.667 | 28 |
| 9 | 3 | Yellow | regrow | 7 | 9.5 | 3.5 | 6.333 | 2.333 | 0.3333 | 6.667 | 8.667 | 28 |
| 10 | 1 | Green | — | 10 | 0 | 2.887 | 0 | 1.925 | 0.1925 | 0.192 | 1.925 | 30 |
| 10 | 2 | Yellow | regrow | 5 | 2.33 | 2.855 | 1.553 | 1.903 | 0.3807 | 1.934 | 3.457 | 20 |
| 10 | 3 | Pink | — | 7 | 5.95 | 7.62 | 3.967 | 5.08 | 0.7257 | 4.692 | 9.047 | 35 |
| 10 | 4 | Yellow | — | 4 | 13.5 | 2.284 | 9 | 1.523 | 0.3807 | 9.381 | 10.523 | 16 |
| 11 | 1 | Pink | — | 10 | 0 | 5 | 0 | 3.333 | 0.3333 | 0.333 | 3.333 | 50 |
| 11 | 2 | Pink | — | 4 | 5.5 | 1.5 | 3.667 | 1 | 0.25 | 3.917 | 4.667 | 20 |
| 11 | 3 | Pink | — | 6 | 8 | 2 | 5.333 | 1.333 | 0.2222 | 5.556 | 6.667 | 30 |
| 11 | 4 | Pink | — | 6 | 11 | 2 | 7.333 | 1.333 | 0.2222 | 7.556 | 8.667 | 30 |
| 12 | 1 | Green | camo | 1 | 0 | 1.142 | 0 | 0.761 | 0.7613 | 0.761 | 0.761 | 3 |
| 12 | 2 | Green | — | 20 | 4 | 5 | 2.667 | 3.333 | 0.1667 | 2.833 | 6 | 60 |
| 13 | 1 | Yellow | regrow | 31 | 0 | 17.13 | 0 | 11.42 | 0.3684 | 0.368 | 11.42 | 124 |
| 14 | 1 | Yellow | — | 45 | 0 | 7.725 | 0 | 5.15 | 0.1144 | 0.114 | 5.15 | 180 |
| 14 | 2 | Green | — | 45 | 9.42 | 7.345 | 6.28 | 4.897 | 0.1088 | 6.389 | 11.177 | 135 |
| 14 | 3 | Blue | — | 55 | 19 | 5.53 | 12.667 | 3.687 | 0.067 | 12.734 | 16.353 | 110 |
| 14 | 4 | Red | — | 120 | 24.58 | 6.4375 | 16.387 | 4.292 | 0.0358 | 16.422 | 20.678 | 120 |
| 15 | 1 | Yellow | — | 25 | 0 | 9 | 0 | 6 | 0.24 | 0.24 | 6 | 100 |
| 15 | 2 | Pink | regrow | 12 | 13.5 | 2.112 | 9 | 1.408 | 0.1173 | 9.117 | 10.408 | 60 |
| 16 | 1 | Zebra | — | 8 | 0 | 5 | 0 | 3.333 | 0.4167 | 0.417 | 3.333 | 184 |
| 16 | 2 | Zebra | regrow | 2 | 6 | 2 | 4 | 1.333 | 0.6667 | 4.667 | 5.333 | 46 |
| 16 | 3 | Zebra | — | 10 | 9 | 6 | 6 | 4 | 0.4 | 6.4 | 10 | 230 |
| 17 | 1 | Yellow | camo | 20 | 0 | 25.5 | 0 | 17 | 0.85 | 0.85 | 17 | 80 |
| 18 | 1 | White | — | 25 | 0 | 10 | 0 | 6.667 | 0.2667 | 0.267 | 6.667 | 275 |
| 18 | 2 | Rainbow | — | 5 | 14.35 | 2.284 | 9.567 | 1.523 | 0.3045 | 9.871 | 11.089 | 235 |
| 18 | 3 | Pink | — | 35 | 19.2125 | 6.995 | 12.808 | 4.663 | 0.1332 | 12.942 | 17.472 | 175 |
| 19 | 1 | Black | — | 20 | 0 | 10.85 | 0 | 7.233 | 0.3617 | 0.362 | 7.233 | 220 |
| 19 | 2 | White | — | 20 | 11.42 | 10.85 | 7.613 | 7.233 | 0.3617 | 7.975 | 14.847 | 220 |
| 19 | 3 | Lead | — | 15 | 22.84 | 7.994 | 15.227 | 5.329 | 0.3553 | 15.582 | 20.556 | 345 |
| 19 | 4 | Zebra | — | 10 | 31.405 | 5.14 | 20.937 | 3.427 | 0.3427 | 21.279 | 24.363 | 230 |
| 19 | 5 | White | camo | 7 | 41.92 | 1.59 | 27.947 | 1.06 | 0.1514 | 28.098 | 29.007 | 77 |
| 20 | 1 | Black | — | 10 | 0 | 5.14 | 0 | 3.427 | 0.3427 | 0.343 | 3.427 | 110 |
| 20 | 2 | White | — | 10 | 5.71 | 5.14 | 3.807 | 3.427 | 0.3427 | 4.149 | 7.233 | 110 |
| 20 | 3 | Lead | — | 20 | 11.42 | 7.2625 | 7.613 | 4.842 | 0.2421 | 7.855 | 12.455 | 460 |
| 20 | 4 | Zebra | — | 20 | 22.84 | 10.85 | 15.227 | 7.233 | 0.3617 | 15.588 | 22.46 | 460 |
| 20 | 5 | Rainbow | — | 18 | 34.26 | 9.707 | 22.84 | 6.471 | 0.3595 | 23.199 | 29.311 | 846 |
| 21 | 1 | Black | — | 60 | 0 | 18.77 | 0 | 12.513 | 0.2086 | 0.209 | 12.513 | 660 |
| 21 | 2 | Zebra | — | 60 | 18.85 | 27.358 | 12.567 | 18.239 | 0.304 | 12.871 | 30.805 | 1380 |
| 22 | 1 | Rainbow | — | 10 | 0 | 5.14 | 0 | 3.427 | 0.3427 | 0.343 | 3.427 | 470 |
| 22 | 2 | Ceramic | — | 7 | 5.71 | 3.55 | 3.807 | 2.367 | 0.3381 | 4.145 | 6.173 | 728 |
| 23 | 1 | Rainbow | — | 25 | 0 | 13.704 | 0 | 9.136 | 0.3654 | 0.365 | 9.136 | 1175 |
| 23 | 2 | Pink | — | 200 | 14.275 | 60.73 | 9.517 | 40.487 | 0.2024 | 9.719 | 50.003 | 1000 |
| 23 | 3 | Lead | — | 8 | 75 | 4 | 50 | 2.667 | 0.3333 | 50.333 | 52.667 | 184 |
| 24 | 1 | Ceramic | — | 12 | 0 | 6.281 | 0 | 4.187 | 0.3489 | 0.349 | 4.187 | 1248 |
| 24 | 2 | Pink | camo | 70 | 6.5 | 18.145 | 4.333 | 12.097 | 0.1728 | 4.506 | 16.43 | 350 |
| 25 | 1 | Green | — | 343 | 0 | 55.344 | 0 | 36.896 | 0.1076 | 0.108 | 36.896 | 1029 |
| 25 | 2 | Rainbow | — | 10 | 4 | 5.14 | 2.667 | 3.427 | 0.3427 | 3.009 | 6.093 | 470 |
| 25 | 3 | Ceramic | — | 18 | 15.5 | 6.54 | 10.333 | 4.36 | 0.2422 | 10.576 | 14.693 | 1872 |
| 25 | 4 | Zebra | — | 20 | 29.275 | 3.513 | 19.517 | 2.342 | 0.1171 | 19.634 | 21.859 | 460 |
| 25 | 5 | Rainbow | — | 10 | 43 | 5.14 | 28.667 | 3.427 | 0.3427 | 29.009 | 32.093 | 470 |
| 25 | 6 | Rainbow | regrow | 10 | 43 | 5.14 | 28.667 | 3.427 | 0.3427 | 29.009 | 32.093 | 470 |
| 26 | 1 | Ceramic | — | 20 | 0 | 15.42 | 0 | 10.28 | 0.514 | 0.514 | 10.28 | 2080 |
| 26 | 2 | Rainbow | regrow | 18 | 15.988 | 5.14 | 10.659 | 3.427 | 0.1904 | 10.849 | 14.085 | 846 |
| 27 | 1 | Pink | camo | 80 | 0 | 45.11 | 0 | 30.073 | 0.3759 | 0.376 | 30.073 | 400 |
| 27 | 2 | MOAB | — | 1 | 27.9625 | 0 | 18.642 | 0.067 | 0.0667 | 18.708 | 18.708 | 616 |
| 27 | 3 | MOAB | — | 1 | 31.976 | 0 | 21.317 | 0.067 | 0.0667 | 21.384 | 21.384 | 616 |
| 27 | 4 | MOAB | — | 1 | 35.733 | 0 | 23.822 | 0.067 | 0.0667 | 23.889 | 23.889 | 616 |
| 28 | 1 | Ceramic | — | 10 | 1.17 | 1.6375 | 0.78 | 1.092 | 0.1092 | 0.889 | 1.872 | 1040 |
| 28 | 2 | Ceramic | — | 10 | 7.83 | 1.47 | 5.22 | 0.98 | 0.098 | 5.318 | 6.2 | 1040 |
| 28 | 3 | Ceramic | — | 10 | 14.42 | 1.47 | 9.613 | 0.98 | 0.098 | 9.711 | 10.593 | 1040 |
| 28 | 4 | Ceramic | — | 10 | 22.17 | 0.91 | 14.78 | 0.607 | 0.0607 | 14.841 | 15.387 | 1040 |
| 28 | 5 | MOAB | — | 1 | 28.78 | 0 | 19.187 | 0.067 | 0.0667 | 19.253 | 19.253 | 616 |
| 29 | 1 | MOAB | — | 2 | 0 | 0.571 | 0 | 0.381 | 0.1903 | 0.19 | 0.381 | 1232 |
| 29 | 2 | Rainbow | — | 40 | 0.975 | 25.25 | 0.65 | 16.833 | 0.4208 | 1.071 | 17.483 | 1880 |
| 29 | 3 | MOAB | — | 2 | 12.56 | 0.571 | 8.373 | 0.381 | 0.1903 | 8.564 | 8.754 | 1232 |
| 30 | 1 | Ceramic | — | 50 | 0 | 27.979 | 0 | 18.653 | 0.3731 | 0.373 | 18.653 | 5200 |
| 30 | 2 | Lead | camo | 28 | 10.2 | 7.45 | 6.8 | 4.967 | 0.1774 | 6.977 | 11.767 | 644 |
| 31 | 1 | Zebra | regrow | 150 | 0 | 20 | 0 | 13.333 | 0.0889 | 0.089 | 13.333 | 3450 |
| 31 | 2 | MOAB | — | 5 | 1.92 | 14 | 1.28 | 9.333 | 1.8667 | 3.147 | 10.613 | 3080 |
| 32 | 1 | Lead | — | 75 | 0 | 42.254 | 0 | 28.169 | 0.3756 | 0.376 | 28.169 | 1725 |
| 32 | 2 | Ceramic | — | 40 | 3.88 | 0.2 | 2.587 | 0.133 | 0.0033 | 2.59 | 2.72 | 4160 |
| 32 | 3 | Ceramic | — | 40 | 20.08 | 0.2 | 13.387 | 0.133 | 0.0033 | 13.39 | 13.52 | 4160 |
| 32 | 4 | Ceramic | — | 42 | 36.42 | 0.2 | 24.28 | 0.133 | 0.0032 | 24.283 | 24.413 | 4368 |
| 33 | 1 | Zebra | — | 100 | 0 | 32.35 | 0 | 21.567 | 0.2157 | 0.216 | 21.567 | 2300 |
| 33 | 2 | Rainbow | — | 70 | 32.59 | 14.31 | 21.727 | 9.54 | 0.1363 | 21.863 | 31.267 | 3290 |
| 33 | 3 | Ceramic | — | 50 | 47.32 | 10.85 | 31.547 | 7.233 | 0.1447 | 31.691 | 38.78 | 5200 |
| 33 | 4 | MOAB | — | 3 | 58.57 | 0.57 | 39.047 | 0.38 | 0.1267 | 39.173 | 39.427 | 1848 |
| 33 | 5 | BFB | — | 2 | 60 | 2 | 40 | 1.333 | 0.6667 | 40.667 | 41.333 | 6328 |
| 34 | 1 | MOAB | — | 5 | 0 | 2.284 | 0 | 1.523 | 0.3045 | 0.305 | 1.523 | 3080 |
| 34 | 2 | Ceramic | — | 15 | 9.1 | 7.994 | 6.067 | 5.329 | 0.3553 | 6.422 | 11.396 | 1560 |
| 34 | 3 | MOAB | — | 5 | 24.15 | 2.284 | 16.1 | 1.523 | 0.3045 | 16.405 | 17.623 | 3080 |
| 35 | 1 | Lead | — | 60 | 0 | 16.55 | 0 | 11.033 | 0.1839 | 0.184 | 11.033 | 1380 |
| 35 | 2 | Ceramic | regrow | 70 | 17.13 | 41.94 | 11.42 | 27.96 | 0.3994 | 11.819 | 39.38 | 7280 |
| 36 | 1 | Ceramic | — | 30 | 0 | 16.55 | 0 | 11.033 | 0.3678 | 0.368 | 11.033 | 3120 |
| 36 | 2 | MOAB | — | 10 | 4.42 | 5 | 2.947 | 3.333 | 0.3333 | 3.28 | 6.28 | 6160 |
| 37 | 1 | MOAB | — | 7 | 0 | 2.284 | 0 | 1.523 | 0.2175 | 0.218 | 1.523 | 4312 |
| 37 | 2 | BFB | — | 2 | 13.4 | 3 | 8.933 | 2 | 1 | 9.933 | 10.933 | 6328 |
| 37 | 3 | MOAB | — | 2 | 26.38 | 0.571 | 17.587 | 0.381 | 0.1903 | 17.777 | 17.967 | 1232 |
| 38 | 1 | BFB | — | 1 | 0 | 0 | 0 | 0.067 | 0.0667 | 0.067 | 0.067 | 3164 |
| 38 | 2 | Lead | — | 14 | 0.571 | 7.43 | 0.381 | 4.953 | 0.3538 | 0.734 | 5.334 | 322 |
| 38 | 3 | MOAB | — | 2 | 8.565 | 0.571 | 5.71 | 0.381 | 0.1903 | 5.9 | 6.091 | 1232 |
| 38 | 4 | BFB | — | 1 | 9.71 | 0 | 6.473 | 0.067 | 0.0667 | 6.54 | 6.54 | 3164 |
| 38 | 5 | Lead | — | 14 | 10.278 | 7.43 | 6.852 | 4.953 | 0.3538 | 7.206 | 11.805 | 322 |
| 38 | 6 | MOAB | — | 2 | 18.272 | 0.571 | 12.181 | 0.381 | 0.1903 | 12.372 | 12.562 | 1232 |
| 38 | 7 | BFB | — | 1 | 22.4875 | 0 | 14.992 | 0.067 | 0.0667 | 15.058 | 15.058 | 3164 |
| 39 | 1 | MOAB | — | 14 | 0 | 58.92 | 0 | 39.28 | 2.8057 | 2.806 | 39.28 | 8624 |
| 39 | 2 | BFB | — | 5 | 26.67 | 4.554 | 17.78 | 3.036 | 0.6072 | 18.387 | 20.816 | 15820 |
| 40 | 1 | Rainbow | regrow | 500 | 0 | 60 | 0 | 40 | 0.08 | 0.08 | 40 | 23500 |
| 40 | 2 | BFB | — | 7 | 3.2 | 52.95 | 2.133 | 35.3 | 5.0429 | 7.176 | 37.433 | 22148 |
| 41 | 1 | BFB | — | 9 | 0 | 20 | 0 | 13.333 | 1.4815 | 1.481 | 13.333 | 28476 |
| 42 | 1 | Ceramic | — | 50 | 0 | 60 | 0 | 40 | 0.8 | 0.8 | 40 | 5200 |
| 42 | 2 | Ceramic | — | 50 | 0.1 | 60 | 0.067 | 40 | 0.8 | 0.867 | 40.067 | 5200 |
| 42 | 3 | Ceramic | — | 50 | 0.2 | 60 | 0.133 | 40 | 0.8 | 0.933 | 40.133 | 5200 |
| 42 | 4 | MOAB | — | 30 | 10 | 10 | 6.667 | 6.667 | 0.2222 | 6.889 | 13.333 | 18480 |
| 43 | 1 | ZOMG | — | 1 | 0 | 0 | 0 | 0.067 | 0.0667 | 0.067 | 0.067 | 16656 |

### First natural appearance of each bloon type / property

| Type | First round |
|---|---|
| Red | 1 |
| Blue | 2 |
| Green | 4 |
| Yellow | 6 |
| Pink | 8 |
| regrow (any) | 9 |
| camo (any) | 12 |
| Zebra | 16 |
| White | 18 |
| Rainbow | 18 |
| Black | 19 |
| Lead | 19 |
| Ceramic | 22 |
| MOAB | 27 |
| BFB | 33 |
| ZOMG | 43 |

Note: send-unlock rules (`BloonUnlockRoundOffset = 2`, `CamoUnlockRound = 12`, `RegenUnlockRound = 8` in Default.mode) concern *sent* bloons and belong to the sends research.

## 6. Rounds after 43: generated ("freeplay") rounds — verified from the binary

`CRoundFactory::ConstructFreeplayRound` (0x100093680) runs for every round r ≥ 44 (the hard-coded offset 43 = the last defined index). Let **x = r − 43** (x = 1 for round 44).

1. Number of groups: `N = (int)(x × 0.2 + 3.0)` (doubles at 0x100b10dc8 / 0x100b10dd0, truncated).
2. Groups are laid out back-to-back: group k starts (raw) when group k−1 ends. raw start₀ = 0, raw startₖ = Σ previous `count × interval`. Each group then gets the same multipliers as file rounds: `effStart = start × BloonSpawnTimeMul`, `effDuration = count × interval × BloonSpawnTimeMul × BloonSpawnGapMul`.
3. Bloon type (`GenerateBloonType`, 0x100093104). It draws `roll = rng() % 100` from a **std::minstd_rand** generator (×48271 mod 2³¹−1, state at `CRoundFactory+0xa4`, seeded by `CRoundFactory::Seed` from a value the host sends with `SHostStartingARound`, so both players get identical freeplay rounds). Weights are computed with float math and truncated, then clamped at ≥ 0:
   * Rainbow: `wR = (int)((11 − x) × 2.27272)`
   * Ceramic: `wC = (int)((15 − x) × 1.66666)`
   * MOAB: `wM = (int)((30 − x) × 0.83333)`
   * BFB: `wB = (int)((45 − x) × 0.55555)`
   * The type is chosen by cumulative thresholds in that order: `roll < wR` → Rainbow, `< wR+wC` → Ceramic, `< …+wM` → MOAB, `< …+wB` → BFB, else **ZOMG**. (Type enum is a bit flag: Rainbow 0x400, Ceramic 0x800, MOAB 0x1000, BFB 0x2000, ZOMG 0x4000. MOAB-class is confirmed as ≥ 0x1000 by the health function. The lower types follow the doubling order Red 0x2 … Zebra 0x200, inferred from `ModifyWave`'s clamp 0x2…0x4000.)
4. Count (`GetBloonCount`, 0x100093205): Rainbow `4x + 40`; Ceramic `3x + 20`; MOAB `3 + (rng & 3)` (3–6); BFB `1 + (rng & 1)` (1–2); ZOMG `1`.
5. Interval in raw seconds (`GenerateInterval`, 0x1000932ec): Rainbow `0.15 − 0.02x`; Ceramic `0.3 − 0.02x`; MOAB `1.3 − 0.01x`; BFB `5.0 − 0.02x`; ZOMG `0.8`. The Rainbow interval reaches ≤ 0 at x ≥ 8 and Ceramic at x ≥ 15. Spawning then happens every frame (at most one bloon per frame, see §2), and the computed duration is ≤ 0.
6. Camo/regen are never set by the generator (`ModifyWave` only applies the global rules). The MOAB-class health multiplier of §2 applies, since r > 31.

Expected composition per generated round (weights are percent chance per group):

| Round | x | Groups | P(Rainbow) | P(Ceramic) | P(MOAB) | P(BFB) | P(ZOMG) | Rainbow count / eff. interval | Ceramic count / eff. interval | MOAB-class HP mult |
|---|---|---|---|---|---|---|---|---|---|---|
| 44 | 1 | 3 | 22 | 23 | 24 | 24 | 7 | 44 / 0.0867 | 23 / 0.1867 | ×6.2 |
| 45 | 2 | 3 | 20 | 21 | 23 | 23 | 13 | 48 / 0.0733 | 26 / 0.1733 | ×6.6 |
| 46 | 3 | 3 | 18 | 19 | 22 | 23 | 18 | 52 / 0.06 | 29 / 0.16 | ×7 |
| 47 | 4 | 3 | 15 | 18 | 21 | 22 | 24 | 56 / 0.0467 | 32 / 0.1467 | ×7.4 |
| 48 | 5 | 4 | 13 | 16 | 20 | 22 | 29 | 60 / 0.0333 | 35 / 0.1333 | ×7.8 |
| 49 | 6 | 4 | 11 | 14 | 19 | 21 | 35 | 64 / 0.02 | 38 / 0.12 | ×8.2 |
| 50 | 7 | 4 | 9 | 13 | 19 | 21 | 38 | 68 / 0.0067 | 41 / 0.1067 | ×8.6 |
| 51 | 8 | 4 | 6 | 11 | 18 | 20 | 45 | 72 / -0.0067 | 44 / 0.0933 | ×9 |
| 52 | 9 | 4 | 4 | 9 | 17 | 19 | 51 | 76 / -0.02 | 47 / 0.08 | ×9.4 |
| 53 | 10 | 5 | 2 | 8 | 16 | 19 | 55 | 80 / -0.0333 | 50 / 0.0667 | ×9.8 |
| 54 | 11 | 5 | 0 | 6 | 15 | 18 | 61 | 84 / -0.0467 | 53 / 0.0533 | ×10.2 |
| 55 | 12 | 5 | 0 | 4 | 14 | 18 | 64 | 88 / -0.06 | 56 / 0.04 | ×10.6 |
| 56 | 13 | 5 | 0 | 3 | 14 | 17 | 66 | 92 / -0.0733 | 59 / 0.0267 | ×11 |
| 57 | 14 | 5 | 0 | 1 | 13 | 17 | 69 | 96 / -0.0867 | 62 / 0.0133 | ×11.4 |
| 58 | 15 | 6 | 0 | 0 | 12 | 16 | 72 | 100 / -0.1 | 65 / 0 | ×11.8 |
| 59 | 16 | 6 | 0 | 0 | 11 | 16 | 73 | 104 / -0.1133 | 68 / -0.0133 | ×12.2 |
| 60 | 17 | 6 | 0 | 0 | 10 | 15 | 75 | 108 / -0.1267 | 71 / -0.0267 | ×12.6 |
| 61 | 18 | 6 | 0 | 0 | 9 | 14 | 77 | 112 / -0.14 | 74 / -0.04 | ×13 |
| 62 | 19 | 6 | 0 | 0 | 9 | 14 | 77 | 116 / -0.1533 | 77 / -0.0533 | ×13.4 |
| 63 | 20 | 7 | 0 | 0 | 8 | 13 | 79 | 120 / -0.1667 | 80 / -0.0667 | ×13.8 |
| 64 | 21 | 7 | 0 | 0 | 7 | 13 | 80 | 124 / -0.18 | 83 / -0.08 | ×14.2 |
| 65 | 22 | 7 | 0 | 0 | 6 | 12 | 82 | 128 / -0.1933 | 86 / -0.0933 | ×14.6 |
| 66 | 23 | 7 | 0 | 0 | 5 | 12 | 83 | 132 / -0.2067 | 89 / -0.1067 | ×15 |
| 67 | 24 | 7 | 0 | 0 | 4 | 11 | 85 | 136 / -0.22 | 92 / -0.12 | ×15.4 |
| 68 | 25 | 8 | 0 | 0 | 4 | 11 | 85 | 140 / -0.2333 | 95 / -0.1333 | ×15.8 |
| 69 | 26 | 8 | 0 | 0 | 3 | 10 | 87 | 144 / -0.2467 | 98 / -0.1467 | ×16.2 |
| 70 | 27 | 8 | 0 | 0 | 2 | 9 | 89 | 148 / -0.26 | 101 / -0.16 | ×16.6 |
| 71 | 28 | 8 | 0 | 0 | 1 | 9 | 90 | 152 / -0.2733 | 104 / -0.1733 | ×17 |
| 72 | 29 | 8 | 0 | 0 | 0 | 8 | 92 | 156 / -0.2867 | 107 / -0.1867 | ×17.4 |
| 73 | 30 | 9 | 0 | 0 | 0 | 8 | 92 | 160 / -0.3 | 110 / -0.2 | ×17.8 |

MOAB interval (eff) = (1.3 − 0.01x)×0.666666, BFB (5.0 − 0.02x)×0.666666, ZOMG 0.8×0.666666 s.

## 7. MOAB-class health and RBE by round (Default rules)

| Round | HP mult | MOAB HP / RBE | BFB HP / RBE | ZOMG HP / RBE |
|---|---|---|---|---|
| 30 | ×1 | 200 / 616 | 700 / 3164 | 4000 / 16656 |
| 31 | ×1 | 200 / 616 | 700 / 3164 | 4000 / 16656 |
| 32 | ×1.4 | 280 / 696 | 980 / 3764 | 5600 / 20656 |
| 33 | ×1.8 | 360 / 776 | 1260 / 4364 | 7200 / 24656 |
| 34 | ×2.2 | 440 / 856 | 1540 / 4964 | 8800 / 28656 |
| 35 | ×2.6 | 520 / 936 | 1820 / 5564 | 10400 / 32656 |
| 36 | ×3 | 600 / 1016 | 2100 / 6164 | 12000 / 36656 |
| 37 | ×3.4 | 680 / 1096 | 2380 / 6764 | 13600 / 40656 |
| 38 | ×3.8 | 760 / 1176 | 2660 / 7364 | 15200 / 44656 |
| 39 | ×4.2 | 840 / 1256 | 2940 / 7964 | 16800 / 48656 |
| 40 | ×4.6 | 920 / 1336 | 3220 / 8564 | 18400 / 52656 |
| 41 | ×5 | 1000 / 1416 | 3500 / 9164 | 20000 / 56656 |
| 42 | ×5.4 | 1080 / 1496 | 3780 / 9764 | 21600 / 60656 |
| 43 | ×5.8 | 1160 / 1576 | 4060 / 10364 | 23200 / 64656 |
| 44 | ×6.2 | 1240 / 1656 | 4340 / 10964 | 24800 / 68656 |
| 45 | ×6.6 | 1320 / 1736 | 4620 / 11564 | 26400 / 72656 |
| 46 | ×7 | 1400 / 1816 | 4900 / 12164 | 28000 / 76656 |
| 47 | ×7.4 | 1480 / 1896 | 5180 / 12764 | 29600 / 80656 |
| 48 | ×7.8 | 1560 / 1976 | 5460 / 13364 | 31200 / 84656 |
| 49 | ×8.2 | 1640 / 2056 | 5740 / 13964 | 32800 / 88656 |
| 50 | ×8.6 | 1720 / 2136 | 6020 / 14564 | 34400 / 92656 |
| 51 | ×9 | 1800 / 2216 | 6300 / 15164 | 36000 / 96656 |
| 52 | ×9.4 | 1880 / 2296 | 6580 / 15764 | 37600 / 100656 |
| 53 | ×9.8 | 1960 / 2376 | 6860 / 16364 | 39200 / 104656 |
| 54 | ×10.2 | 2040 / 2456 | 7140 / 16964 | 40800 / 108656 |
| 55 | ×10.6 | 2120 / 2536 | 7420 / 17564 | 42400 / 112656 |
| 56 | ×11 | 2200 / 2616 | 7700 / 18164 | 44000 / 116656 |
| 57 | ×11.4 | 2280 / 2696 | 7980 / 18764 | 45600 / 120656 |
| 58 | ×11.8 | 2360 / 2776 | 8260 / 19364 | 47200 / 124656 |
| 59 | ×12.2 | 2440 / 2856 | 8540 / 19964 | 48800 / 128656 |
| 60 | ×12.6 | 2520 / 2936 | 8820 / 20564 | 50400 / 132656 |
| 70 | ×16.6 | 3320 / 3736 | 11620 / 26564 | 66400 / 172656 |
| 80 | ×20.6 | 4120 / 4536 | 14420 / 32564 | 82400 / 212656 |
| 90 | ×24.6 | 4920 / 5336 | 17220 / 38564 | 98400 / 252656 |
| 100 | ×28.6 | 5720 / 6136 | 20020 / 44564 | 114400 / 292656 |

## 8. Open questions / UNKNOWN

1. **Wiki cross-check impossible**: bloonswiki has no multiplatform Battles round list (`List of rounds in Battles (multiplatform)` does not exist; `List_of_rounds_in_BATTD` is a different game). Every value above therefore rests on the game data and the binary only.
2. (Mostly resolved.) HUD round = internal counter = `Rounds` index, and the first played round is 1 (see §2). Not traced: the caller of `CRoundManager::SetCurrentRound` at match start, i.e. confirming that it passes `Setup.StartRound = 0`.
3. The exact round-end condition with `PauseBetweenRounds = true`: an extra check on a container at `CGame+0xe0→…+0x30a8` (meaning UNKNOWN; possibly the bloons still alive). Also which branch uses the 2.0 s next-round delay instead of 4.5 s.
4. `TargetRound = 75` and `DifficultyMOABFullStrengthRound = 30`: parsed, but their effect in Assault was not located.
5. Bloon speed unit: `BaseSpeed` is assumed to be map units per second (the same dt drives wave timers in seconds), but `CBloon::UpdateMotion` was not disassembled to confirm it.
6. Spawn modifiers (`SBloonSpawnModifier`, `CRoundManager::ApplyModifierToWaves`) used by powers and boosts change wave intervals. They are out of scope here.
7. `MOAB.bloon` is absent from `BloonDefinitions/CacheList.json` (all other types are present). Its effect is unknown; MOAB rounds clearly exist.

