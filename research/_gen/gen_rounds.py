"""Generate research/rounds.md from Default.rounds + Default.mode + BloonDefinitions.
All binary-derived facts are hard-coded constants with their source addresses noted in the output."""
import json, os, re

ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot"
J = ROOT + "/game_data/Assets/JSON"
OUT = ROOT + "/research/rounds.md"


def load_lenient(path):
    # .rounds/.mode are JSON (tabs/whitespace only); plain json works
    return json.load(open(path))


rounds = load_lenient(J + "/GameModeDefinitions/Default/Default.rounds")["Rounds"]
mode = load_lenient(J + "/GameModeDefinitions/Default/Default.mode")
rules = mode["Rules"]
TIME_MUL = float(rules["BloonSpawnTimeMul"])
GAP_MUL = float(rules["BloonSpawnGapMul"])

bloons = {}
for name in ["Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic", "MOAB", "BFB", "ZOMG"]:
    bloons[name] = json.load(open(f"{J}/BloonDefinitions/{name}.bloon"))
RBE = {k: v["RBE"] for k, v in bloons.items()}
MOAB_CLASS = ["MOAB", "BFB", "ZOMG"]

# Difficulty rules (Default.mode)
SPEED_ROUND = rules["DifficultyBloonSpeedRound"]
SPEED_INC = rules["DifficultyBloonSpeedIncreasePerRound"]
HP_ROUND = rules["DifficultyMOABHealthRound"]
HP_INC = rules["DifficultyMOABHealthIncreasePerRound"]
SPEED_MOD = rules["SpeedModifier"]


def moab_hp_mult(r):
    d = r - HP_ROUND
    return 1.0 + d * HP_INC if d > 0 else 1.0


def scaled_rbe(name, r):
    """RBE when MOAB-class layers get the round health multiplier (CGameRules::GetBloonInitialHealthModifier)."""
    b = bloons[name]
    if name not in MOAB_CLASS:
        return RBE[name]
    m = moab_hp_mult(r)
    kids = [c.replace(".bloon", "") for c in b["ChildBloons"]]
    return b["InitialHealth"] * m + sum(scaled_rbe(k, r) for k in kids)


def fmt(x, nd=3):
    s = f"{x:.{nd}f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


L = []
w = L.append
w("# Natural rounds — Bloons TD Battles (Steam/macOS 6.24, \"multiplatform\")")
w("")
w("Scope: the natural (non-sent) bloon rounds that both players receive in Assault mode in the Boosts Only arena "
  "(rounds are identical under ClassicRules; not our scope). "
  "All values come from the decrypted game data unless a row says otherwise. Values taken from the game binary "
  "(`BTDB-Steam`, x86_64, inspected read-only with `objdump`/`nm`) give the function and address.")
w("")
w("## 1. Sources")
w("")
w("| What | Source |")
w("|---|---|")
w("| Round definitions (the only `.rounds` file in the data) | `game_data/Assets/JSON/GameModeDefinitions/Default/Default.rounds` |")
w("| Rules that apply to every match (`RoundFiles`, timing multipliers, difficulty ramps) | `GameModeDefinitions/Default/Default.mode` (`Setup.RoundFiles = [\"Default/Default.rounds\"]`) |")
w("| Assault mode overrides | `GameModeDefinitions/Modes/Assault.mode` (only GiveCashAmount, MinGiveCashAmount, TowerBoostLimit, BloonBoostLimit, RedHotSpikesLimit: **no round/timing overrides**) |")
w("| ClassicRules overrides | `GameModeDefinitions/Modes/ClassicRules.mode` (LobbyRules only), `RuleSets/ClassicRules.ruleset` (UI only): **no round/timing overrides** |")
w("| Bloon RBE / health / speed | `BloonDefinitions/<Type>.bloon` (`RBE`, `InitialHealth`, `BaseSpeed`, `SpeedMultiplier`, `ChildBloons`) |")
w("| Parsing, scaling, spawning, freeplay | binary functions `CRoundFactory::Create`, `CRoundFactory::Instantiate`, `CRoundFactory::ConstructFreeplayRound`, `GenerateBloonType`, `GetBloonCount`, `GenerateInterval`, `CBloonWave::CBloonWave`, `CBloonWave::Process`, `CRound::GetDuration`, `CRoundManager::StartRound`, `CGameRules::GetBloonSpeedModifier`, `CGameRules::GetBloonInitialHealthModifier`, `CGameRuleFactory::Create`, `CGameRules::CGameRules` |")
w("")
w("No other file in the data defines rounds. I grepped the tree for `.rounds`, `RoundFiles`, `Waves`. "
  "The `Difficulty/*.mode` files contain a `_Rounds` array, but the leading underscore means the parser never reads it "
  "(the parser reads only the key `Rounds`, string at 0x100b57322). They also point `RoundFiles` at themselves, and they "
  "only apply to the Easy/Medium/Hard difficulty options, not to multiplayer Assault.")
w("")
w("**Wiki cross-check: not possible.** bloonswiki.com has no page listing multiplatform Battles rounds. The page named in the task, "
  "`List_of_rounds_in_BATTD`, covers *Bloons Adventure Time TD*. The `Round` page links to `List of rounds in Battles (multiplatform)`, "
  "but the API returns `missingtitle` for it (the page does not exist). The game data below is therefore the only source. One check is possible: the round "
  "`Hint` strings name **odd** BTD5 rounds (`Round 1`, `Round 3`, … `Round 85`). That fits the known claim that multiplatform Battles "
  "is built from BTD5 rounds offset by one from the Flash version. The `BloonSpawnTimeMul = 0.666666` multiplier (below) fits the claim "
  "that group timings are about 34% shorter.")
w("")
w("## 2. Units and how rounds are executed (verified in the binary)")
w("")
w("* **Time** is in seconds. `StartTime` and `Duration` are floats in the same unit as all the other rule timers, for example "
  "`GiveCashTimer = 6.0`, which is the known 6-second income tick, and `InitialRoundDelay = 6`. `CBloonWave::Process` adds the "
  "frame delta (`SGameTime`) to the wave timer.")
w("* **HUD round number = internal round counter = array index in `Rounds` (no offset). Verified in the binary:**")
w("  * `CRoundManager::CRoundManager` (0x100155b50) initialises the current-round crypt-var (+0x28) to **0**.")
w("  * `CRoundManager::StartNextRound` (0x100157046) calls `StartRound(current + 1)`. `CGameScreen::StartRound` (0x1004d2c58) calls it "
  "for both players' round managers. `CRoundManager::StartRound(r)` sets `CRoundFactory.round = r` (0x10015709b), instantiates `Rounds[r]` "
  "(`CRoundFactory::Instantiate`, 0x1000943fa…) and stores r in +0x28.")
w("  * The in-game HUD text is `StringHelper::Format(\"Round %d\", roundManager+0x28)`, with the value passed through unmodified "
  "(`CGameHudScreen::HandleEvent(CRoundStartedEvent)` 0x10056dc76–0x10056dce9). The \"Round %d\" / \"Round %d/%d\" round-start banner "
  "(`CRoundStartDisplay::HandleEvent(CRoundStartedEvent)` 0x100436b62–0x100436c37) also uses the same raw counter.")
w("  * So the **first round played is round 1 = `Rounds[1]` (20 Red)**, shown as \"Round 1\". `Rounds[0]` (`Hint: \"Round 0\"`, no waves) is a "
  "placeholder: the counter sits at 0 before the first `StartNextRound`. Every rule that takes a round number (MOAB health ramp, speed ramp, "
  "send unlocks, the freeplay offset 43) uses this same counter, so **internal round = displayed round**. One caveat: I did not trace who "
  "calls `CRoundManager::SetCurrentRound` at match start (`Setup.StartRound = 0` in Default.mode). With the value 0, the first round is 1 as described.")
w("  * The file has **" + str(len(rounds)) + " entries (rounds 0–" + str(len(rounds) - 1) + ")**. The `Hint` strings are BTD5 round labels "
  "(odd BTD5 rounds), *not* the Battles round number.")
w(f"* **Timing multipliers.** `CRoundFactory::Create` (0x100093920–0x100093dc3) reads two `CGameRules` crypt-vars: +0xbc, "
  f"which is the JSON key `BloonSpawnTimeMul` (`SGameRulesInfo+0x58`, mapped in `CGameRules::CGameRules` at 0x10029c550), "
  f"and +0xcc, which is `BloonSpawnGapMul` (`+0x5c`). For every wave:")
w("  * `effStart = StartTime × BloonSpawnTimeMul`")
w("  * `effDuration = max'(Duration) × BloonSpawnTimeMul × BloonSpawnGapMul`. Here `max'(d) = d` if `d > 0.1`, else `0.1` "
  "(constant 0.1 at 0x100b10dd8/0x100b10d90), so a `Duration` of 0 becomes 0.1 s before scaling.")
w(f"  * Values in force (`Default.mode`, not overridden by Assault/ClassicRules): `BloonSpawnTimeMul = {rules['BloonSpawnTimeMul']}`, "
  f"`BloonSpawnGapMul = {rules['BloonSpawnGapMul']}`. So effective times are **{TIME_MUL} × raw** (about 33.3% shorter).")
w("  * **Yes, both multipliers apply to natural rounds.** `CRoundFactory::Create` is the parser for the `.rounds` files listed in `RoundFiles` "
  "(Default.rounds), and it applies them to every wave at parse time. `ConstructFreeplayRound` applies the same pair to generated rounds. "
  "(Whether they *also* affect player sends is a separate question for the sends research; the key names suggest the same `BloonSpawn*` family.)")
w("* **Spacing within a group.** `CBloonWave::CBloonWave` (0x10034aaae) sets `interval = effDuration / Count` and "
  "`timer = −effStart`. Each frame, `CBloonWave::Process` (0x10034ab98) adds dt to the timer. When `timer ≥ interval` it spawns **one** "
  "bloon and subtracts `interval`. So bloon *i* (1…Count) spawns at **`effStart + i × effDuration / Count`**. "
  "The first bloon comes one interval after `effStart`, the last at `effStart + effDuration`, and at most one bloon spawns per frame. "
  "Active spawn modifiers (powers and sends that alter spacing) multiply `interval` (`SBloonSpawnModifier`, not covered here).")
w("* **Round spawn window.** `CRound::GetDuration` (0x10029bd2c) returns `max over waves (effStart + effDuration)`. "
  "Round RBE is accumulated by `CRound::AddWave(wave, RBE(type) × Count)` (0x10029bea5). The RBE comes from `CBloon::GetRBE` "
  "(the `.bloon` `RBE` field).")
w("* **Camo/regrow flags.** `IsCamo` and `IsRegen` are read per wave. `CRoundFactory::ModifyWave` (0x10009386e) then applies "
  "`BloonLevelOffsets` (shifting the type up or down, clamped Red…ZOMG), sets camo if the type is in `BloonsForcedCamo`, and "
  "clears regen if `DisableRegenBloons`. All three are empty/false in `Default.mode`, so Assault/ClassicRules are unaffected.")
w("* **Round progression.** `CGame::ProcessGame` (≈0x1002147de–0x1002148c4) raises `CRoundEndedEvent` once "
  "`CRoundManager::HasRoundFinishedSpawning()` is true for the local and the opponent round managers. With "
  "`PauseBetweenRounds = true` (`Default.mode`) there is an extra condition: a container at game+0x30a8 must be empty. Its meaning is "
  "UNKNOWN; it may be the set of bloons still on track. `CGameScreen::HandleEvent(CRoundEndedEvent)` (0x1004d7914) then has the host "
  "schedule round `current+1` with a timer of **4.5 s** (float 0x100b21230, and `now + 4.5` double 0x100b21c70 in the "
  "`SHostStartingARound` network message). A second branch, whose condition is UNKNOWN, uses **2.0 s** (0x100b0f114, 0x100b21c78). "
  "Both players' round managers start the next round together (`CGameScreen::StartRound` loops over both, 0x1004d2c72). "
  f"`InitialRoundDelay = {rules['InitialRoundDelay']}` (seconds) delays the first round (round 1).")
w("")
w("### Round limits and what happens after the last defined round")
w("")
w(f"* The rounds file defines rounds **0–{len(rounds)-1}**. There is **no hard round cap** in Assault: `CRoundManager::StartRound` falls back to "
  "`CRoundFactory::ConstructFreeplayRound()` whenever no round file defines index r (0x100157119). Rounds keep coming "
  "until a player runs out of lives.")
w(f"* `TargetRound = {rules['TargetRound']}` (`Default.mode`, `SGameRulesInfo+0x4`) is read, but in this research I did not find "
  "it used in Assault (it is plausibly the win condition for single-player/difficulty modes: Easy 50 / Medium 43 / Hard 85). UNKNOWN for Assault.")
w("* Private matches can set a round limit (`roundLimit`, `RoundLimitInfo`, `eNET_OpponentRoundLimitHit`, `RoundLimit` end reason). Public "
  "Assault has no such field in the data.")
w(f"* `SuddenDeathRound` (`SGameRulesInfo+0x8`) exists, but no Assault/ClassicRules file sets it.")
w("")
w("### Late-game scaling that applies to *all* bloons, natural and sent (verified)")
w("")
w(f"* **MOAB-class health.** `CGameRules::GetBloonInitialHealthModifier(type, round)` (0x10029cca4): for types ≥ 0x1000 "
  f"(MOAB, BFB, ZOMG), `mult = 1 + (round − DifficultyMOABHealthRound) × DifficultyMOABHealthIncreasePerRound` when "
  f"`round > DifficultyMOABHealthRound`, else 1. Each MOAB-class layer's `InitialHealth` is multiplied by `mult` when the bloon is "
  f"created (`CBloonFactory::Instantiate` 0x100084024, `CBloonManager::Add` 0x100109e66). The result is then multiplied by the "
  f"`BloonInitialHealthModifier` map, which is empty in Default. Values: `DifficultyMOABHealthRound = {HP_ROUND}`, "
  f"`DifficultyMOABHealthIncreasePerRound = {HP_INC}`. **round 32 → ×{fmt(moab_hp_mult(32))}, round 40 → ×{fmt(moab_hp_mult(40))}, "
  f"round 43 → ×{fmt(moab_hp_mult(43))}, round 50 → ×{fmt(moab_hp_mult(50))}.** `round` is the round manager's current-round "
  "crypt-var (+0x28), the same counter that indexes `Rounds`.")
w(f"* **Bloon speed.** `CBloon::GetBloonSpeed` (0x1001729ea) = `BaseSpeed × (SpeedMultiplier + GetBloonSpeedModifier(round))`. Here "
  f"`GetBloonSpeedModifier(r) = max(1, 1 + (r − DifficultyBloonSpeedRound) × DifficultyBloonSpeedIncreasePerRound) × SpeedModifier` "
  f"(0x10029cd4c). `BaseSpeed` is stored × f32(9/14) (file 70 → 45, `CBloonFactory::Create` @0x100082bb3). Corrected 2026-10-21 "
  f"(ROADMAP H9): an Assault game layers `Difficulty/Medium.mode`, so `SpeedModifier = 0.05` (`bloons.md` §2; the engine's "
  f"`gd.rules.speed_modifier`), not {SPEED_MOD} (`Default.mode`): for r ≤ {SPEED_ROUND} every bloon moves at "
  f"`45 × (SpeedMultiplier + 0.05)` px/s (Red 47.25), and from round {SPEED_ROUND + 1} the term grows by "
  f"{fmt(SPEED_INC * 0.05, 2)} per round. Engine: `bloonsim/engine/bloons.py` `bloon_speed`, trace-verified (`[verify1]`).")
w(f"* `DifficultyMOABFullStrengthRound = {rules['DifficultyMOABFullStrengthRound']}` is parsed (`SGameRulesInfo+0x44` → `CGameRules+0x3c`), "
  "but neither function above uses it. Its effect is UNKNOWN; it is possibly a reduced-health rule for early *sent* MOABs.")
w("")
w("## 3. Bloon reference used for RBE")
w("")
w("| Bloon | RBE (file) | Layer HP | Children | Engine speed, rounds ≤ 31 = 45 × (mult + 0.05) (px/s) |")
w("|---|---|---|---|---|")
for n, b in bloons.items():
    kids = ", ".join(c.replace(".bloon", "") for c in b["ChildBloons"]) or "—"
    base = b["BaseSpeed"] * 9 / 14  # [H9] the f32(9/14) load scale: 70 -> 45
    m = b["SpeedMultiplier"] + 0.05
    w(f"| {n} | {b['RBE']} | {b['InitialHealth']} | {kids} | {base * m:g} ({base:g}×{m:g}) |")
w("")
w("RBE = the `.bloon` `RBE` field, which already includes children (e.g. MOAB 616 = 200 + 4×104). Camo and regrow do not change RBE. "
  "*Scaled RBE* applies the MOAB-class health multiplier to every MOAB-class layer (BFB children are MOABs and are scaled too; "
  "ceramics are not).")
w("")

# ---------- per-round computation ----------
rows = []
cum = 0
cum_s = 0
group_rows = []
for idx, r in enumerate(rounds):
    waves = r.get("Waves", [])
    rbe = 0
    rbe_s = 0
    end = 0.0
    nb = 0
    first_start = None
    for gi, wv in enumerate(sorted(waves, key=lambda x: (float(x["StartTime"]), x["Bloon"])), 1):
        st, du, c = float(wv["StartTime"]), float(wv["Duration"]), int(wv["Count"])
        du_c = du if du > 0.1 else 0.1
        es, ed = st * TIME_MUL, du_c * TIME_MUL * GAP_MUL
        iv = ed / c
        g = RBE[wv["Bloon"]] * c
        gs = scaled_rbe(wv["Bloon"], idx) * c
        rbe += g
        rbe_s += gs
        nb += c
        end = max(end, es + ed)
        first_start = es + iv if first_start is None else min(first_start, es + iv)
        flags = ("camo " if wv["IsCamo"] else "") + ("regrow" if wv["IsRegen"] else "")
        group_rows.append((idx, gi, wv["Bloon"], flags.strip() or "—", c, st, du, es, ed, iv, es + iv, es + ed, g))
    cum += rbe
    cum_s += rbe_s
    rows.append((idx, r.get("Hint", ""), len(waves), nb, rbe, rbe_s, end, cum, cum_s,
                 sorted({w_["Bloon"] for w_ in waves}, key=list(RBE).index),
                 any(w_["IsCamo"] for w_ in waves), any(w_["IsRegen"] for w_ in waves)))

w("## 4. Round summary (rounds 0–%d)" % (len(rounds) - 1))
w("")
w("`Window` = effective spawn window = max(effStart+effDuration), in seconds from round start. `Scaled RBE` includes the MOAB-class "
  "health multiplier (it differs from RBE only for rounds > 31 that contain MOAB-class bloons). Cumulative columns sum from round 1.")
w("")
w("| Round | BTD5 hint | Groups | Bloons | Types | Camo | Regrow | RBE | Scaled RBE | Window (s) | Cum. RBE | Cum. scaled RBE |")
w("|---|---|---|---|---|---|---|---|---|---|---|---|")
for (idx, hint, ng, nb, rbe, rbe_s, end, cum_, cum_s_, types, camo, regen) in rows:
    w(f"| {idx} | {hint} | {ng} | {nb} | {', '.join(types) or '—'} | {'yes' if camo else ''} | {'yes' if regen else ''} | {rbe} | "
      f"{fmt(rbe_s, 1)} | {fmt(end)} | {cum_} | {fmt(cum_s_, 1)} |")
w("")
w("## 5. Bloon groups (every natural round)")
w("")
w("Groups are sorted by start time within each round. *Raw* = file values. *Eff* = after `BloonSpawnTimeMul`/`BloonSpawnGapMul` "
  f"(×{TIME_MUL}; a raw duration ≤ 0.1 is first clamped to 0.1). `Interval` = effDuration/Count = spacing between consecutive bloons. "
  "`First`/`Last` = spawn times of the first and last bloon (s from round start). Group order in the file is not the spawn order.")
w("")
w("| Round | # | Bloon | Flags | Count | Start raw | Dur raw | Start eff | Dur eff | Interval eff | First | Last | RBE |")
w("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for (idx, gi, b, fl, c, st, du, es, ed, iv, first, last, g) in group_rows:
    w(f"| {idx} | {gi} | {b} | {fl} | {c} | {fmt(st,4)} | {fmt(du,4)} | {fmt(es)} | {fmt(ed)} | {fmt(iv,4)} | {fmt(first)} | {fmt(last)} | {g} |")
w("")

# ---------- first appearances ----------
w("### First natural appearance of each bloon type / property")
w("")
seen = {}
for (idx, gi, b, fl, *_rest) in group_rows:
    seen.setdefault(b, idx)
    if "camo" in fl:
        seen.setdefault("camo (any)", idx)
    if "regrow" in fl:
        seen.setdefault("regrow (any)", idx)
w("| Type | First round |")
w("|---|---|")
for k, v in seen.items():
    w(f"| {k} | {v} |")
w("")
w("Note: send-unlock rules (`BloonUnlockRoundOffset = %s`, `CamoUnlockRound = %s`, `RegenUnlockRound = %s` in Default.mode) concern "
  "*sent* bloons and belong to the sends research." % (rules["BloonUnlockRoundOffset"], rules["CamoUnlockRound"], rules["RegenUnlockRound"]))
w("")

# ---------- freeplay ----------
w(f"## 6. Rounds after {len(rounds)-1}: generated (\"freeplay\") rounds — verified from the binary")
w("")
w(f"`CRoundFactory::ConstructFreeplayRound` (0x100093680) runs for every round r ≥ {len(rounds)} "
  f"(the hard-coded offset 43 = the last defined index). Let **x = r − 43** (x = 1 for round {len(rounds)}).")
w("")
w("1. Number of groups: `N = (int)(x × 0.2 + 3.0)` (doubles at 0x100b10dc8 / 0x100b10dd0, truncated).")
w("2. Groups are laid out back-to-back: group k starts (raw) when group k−1 ends. raw start₀ = 0, raw startₖ = Σ previous `count × interval`. "
  "Each group then gets the same multipliers as file rounds: `effStart = start × BloonSpawnTimeMul`, `effDuration = count × interval × "
  "BloonSpawnTimeMul × BloonSpawnGapMul`.")
w("3. Bloon type (`GenerateBloonType`, 0x100093104). It draws `roll = rng() % 100` from a **std::minstd_rand** generator "
  "(×48271 mod 2³¹−1, state at `CRoundFactory+0xa4`, seeded by `CRoundFactory::Seed` from a value the host sends with "
  "`SHostStartingARound`, so both players get identical freeplay rounds). Weights are computed with float math and truncated, then clamped at ≥ 0:")
w("   * Rainbow: `wR = (int)((11 − x) × 2.27272)`")
w("   * Ceramic: `wC = (int)((15 − x) × 1.66666)`")
w("   * MOAB: `wM = (int)((30 − x) × 0.83333)`")
w("   * BFB: `wB = (int)((45 − x) × 0.55555)`")
w("   * The type is chosen by cumulative thresholds in that order: `roll < wR` → Rainbow, `< wR+wC` → Ceramic, `< …+wM` → MOAB, "
  "`< …+wB` → BFB, else **ZOMG**. (Type enum is a bit flag: Rainbow 0x400, Ceramic 0x800, MOAB 0x1000, BFB 0x2000, ZOMG 0x4000. "
  "MOAB-class is confirmed as ≥ 0x1000 by the health function. The lower types follow the doubling order Red 0x2 … Zebra 0x200, inferred from `ModifyWave`'s clamp 0x2…0x4000.)")
w("4. Count (`GetBloonCount`, 0x100093205): Rainbow `4x + 40`; Ceramic `3x + 20`; MOAB `3 + (rng & 3)` (3–6); BFB `1 + (rng & 1)` (1–2); ZOMG `1`.")
w("5. Interval in raw seconds (`GenerateInterval`, 0x1000932ec): Rainbow `0.15 − 0.02x`; Ceramic `0.3 − 0.02x`; MOAB `1.3 − 0.01x`; "
  "BFB `5.0 − 0.02x`; ZOMG `0.8`. The Rainbow interval reaches ≤ 0 at x ≥ 8 and Ceramic at x ≥ 15. Spawning then happens every frame "
  "(at most one bloon per frame, see §2), and the computed duration is ≤ 0.")
w("6. Camo/regen are never set by the generator (`ModifyWave` only applies the global rules). The MOAB-class health multiplier of §2 applies, "
  "since r > 31.")
w("")
w("Expected composition per generated round (weights are percent chance per group):")
w("")
w("| Round | x | Groups | P(Rainbow) | P(Ceramic) | P(MOAB) | P(BFB) | P(ZOMG) | Rainbow count / eff. interval | Ceramic count / eff. interval | MOAB-class HP mult |")
w("|---|---|---|---|---|---|---|---|---|---|---|")
for x in range(1, 31):
    r = 43 + x
    n = int(x * 0.2 + 3.0)
    wR = max(0, int((11 - x) * 2.2727200984954834))
    wC = max(0, int((15 - x) * 1.666659951210022))
    wM = max(0, int((30 - x) * 0.833329975605011))
    wB = max(0, int((45 - x) * 0.5555499792098999))
    s = wR + wC + wM + wB
    pz = max(0, 100 - min(100, s))
    # cumulative thresholds are capped by 100 implicitly
    def cap(a, b):
        return max(0, min(100, b) - min(100, a))
    pR, pC, pM, pB = cap(0, wR), cap(wR, wR + wC), cap(wR + wC, wR + wC + wM), cap(wR + wC + wM, s)
    ri = (0.15 - 0.02 * x) * TIME_MUL * GAP_MUL
    ci = (0.3 - 0.02 * x) * TIME_MUL * GAP_MUL
    w(f"| {r} | {x} | {n} | {pR} | {pC} | {pM} | {pB} | {pz} | {4*x+40} / {fmt(ri,4)} | {3*x+20} / {fmt(ci,4)} | ×{fmt(moab_hp_mult(r))} |")
w("")
w("MOAB interval (eff) = (1.3 − 0.01x)×%s, BFB (5.0 − 0.02x)×%s, ZOMG 0.8×%s s." % (TIME_MUL, TIME_MUL, TIME_MUL))
w("")

# ---------- MOAB-class scaled values ----------
w("## 7. MOAB-class health and RBE by round (Default rules)")
w("")
w("| Round | HP mult | MOAB HP / RBE | BFB HP / RBE | ZOMG HP / RBE |")
w("|---|---|---|---|---|")
for r in list(range(30, 61, 1)) + [70, 80, 90, 100]:
    m = moab_hp_mult(r)
    cells = []
    for n in MOAB_CLASS:
        cells.append(f"{fmt(bloons[n]['InitialHealth']*m,1)} / {fmt(scaled_rbe(n, r),1)}")
    w(f"| {r} | ×{fmt(m)} | " + " | ".join(cells) + " |")
w("")

# ---------- open questions ----------
w("## 8. Open questions / UNKNOWN")
w("")
w("1. **Wiki cross-check impossible**: bloonswiki has no multiplatform Battles round list (`List of rounds in Battles (multiplatform)` does not exist; "
  "`List_of_rounds_in_BATTD` is a different game). Every value above therefore rests on the game data and the binary only.")
w("2. (Mostly resolved.) HUD round = internal counter = `Rounds` index, and the first played round is 1 (see §2). Not traced: the caller of "
  "`CRoundManager::SetCurrentRound` at match start, i.e. confirming that it passes `Setup.StartRound = 0`.")
w("3. The exact round-end condition with `PauseBetweenRounds = true`: an extra check on a container at `CGame+0xe0→…+0x30a8` (meaning UNKNOWN; "
  "possibly the bloons still alive). Also which branch uses the 2.0 s next-round delay instead of 4.5 s.")
w("4. `TargetRound = 75` and `DifficultyMOABFullStrengthRound = 30`: parsed, but their effect in Assault was not located.")
w("5. Bloon speed unit: `BaseSpeed` is assumed to be map units per second (the same dt drives wave timers in seconds), but "
  "`CBloon::UpdateMotion` was not disassembled to confirm it.")
w("6. Spawn modifiers (`SBloonSpawnModifier`, `CRoundManager::ApplyModifierToWaves`) used by powers and boosts change wave intervals. "
  "They are out of scope here.")
w("7. `MOAB.bloon` is absent from `BloonDefinitions/CacheList.json` (all other types are present). Its effect is unknown; MOAB rounds clearly exist.")
w("")
open(OUT, "w").write("\n".join(L) + "\n")
print("rounds", len(rounds))
