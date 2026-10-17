# Strategic review: bloonsBot (2026-10-11)

> **Historical (marked 2026-10-17).** Superseded for the roadmap by `docs/review/strategic_review_2.md` and
> `docs/ROADMAP.md`; the decisions of §5.4 are recorded in the ROADMAP decisions log. The option analysis (§3, §4)
> stays valid. Content below is unchanged.

Independent review of the project against its end goal: a bot that plays BTD Battles 1 (Steam/macOS 6.24, Assault,
Boosts Only, all 66 maps, tier-4 unlocked) "completely optimally" and beats any human.

What I looked at: every file in `docs/strategy/` and `docs/simulator/`, the research index files, `bloonsim/` layout and
hot modules, the conformance suite, the git history, and the game binary (`nm`/`otool`/`strings` through scripts in
`scratch/`). I also ran two measurements: a headless scripted-vs-scripted match for speed, and a clone timing. Claims
tagged **[measured]** come from those runs; **[binary]** from the symbol/string listings; **[speculation]** is my guess.

---

## 1. Assessment of the current state

### 1.1 What exists (numbers)

| Item | Value |
|---|---|
| `bloonsim/` | 73 files, 18,967 lines of Python; engine 7.3k, match 3.1k, data 2.9k, UI 3.0k, players 1.8k |
| Tests | 89 files, 16,508 lines, 779 test functions (about 1,800 collected with parametrisation) |
| `UnknownsConfig` knobs | 78 named knobs; `PROVISIONAL` constants; 13 listed gaps (CONFORMANCE §Gaps); 27 `pending` xfails |
| Engine spec | `engine_semantics.md`: static disassembly reading with addresses, 32-item dynamic (lldb) plan, **never executed** |
| Binary | x86_64 Mach-O, **no `LC_CODE_SIGNATURE`** (unsigned), 10.2 MB `__text`, 214k symbols with full C++ names, links OpenGL/AppKit/OpenAL/libsteam_api/discord_game_sdk **[binary]** |
| Engine core size | about 2,300 functions in the gameplay classes (CBloon*, CWeapon*, CProjectile*, CTower*, statuses, tasks, managers) **[binary, prefix count]** |
| History | whole codebase written 2026-10-09 to 10-11 in one research pass plus an 8-workstream wave merged by `c880f3e`/`acac085` |

### 1.2 Solid

- **Data layer.** Everything numeric comes from `game_data/`; 22 towers x 462 combos x 2002 purchase orders resolve; 66 maps and 132 masks decode and agree with `tools/decode_mask.py`; rules layering is right for `FreePowerups_BoostsOnly`. Low risk, high value, keep.
- **The engine spec (ES).** Tick order, float32 timers, pop-next-tick, collide-then-move, weapon state machine, per-tower MINSTD and round-start reseed, round scheduling, send queue timing, Boosts Only power rules: all read from code with addresses. This is the project's most valuable artefact after the data. It is also the only thing that makes any later approach (port, harness, oracle) cheap.
- **Engineering hygiene.** Plain-data state, deterministic ids, digest/fork/replay, `UNIMPLEMENTED`/`UNKNOWN_FALLBACK` events, strict `pending` xfails tied to named knobs, golden digests keyed by data fingerprint and feature set. This is better discipline than most game-sim projects reach.
- **Scope choice.** Boosts Only is the smallest power surface the top arenas actually use (`research/strategy/meta_loadouts.md` caveat 1).

### 1.3 Weak or at risk

| Risk | Evidence | Consequence |
|---|---|---|
| **Zero dynamic verification.** Every CONFIRMED is "read in the disassembly"; the game has never been run with instrumentation. | ES header; 32 checks still pending; CONFORMANCE "pending" table | Nobody knows the discrepancy density. Reimplementations of game engines from static reading typically diverge in dozens of places on first contact (ordering, rounding, flag semantics). |
| **Upgrade resolution model is unresolved and load-bearing.** 149/462 combos (123 in natural order) differ between the ES-confirmed "incremental at purchase" reading and the wiki-matching rebuild reading. The default was switched to `rebuild_file_order` (commit `0c029b6`) because it matches wiki numbers, which contradicts ES §6.1. | `upgrade_diff_report.md` headline and §0 | Most tier-3/4 towers (Ring of Fire, Triple Darts, Spike-O-Pult, bank deposits, Bloonchipper multipliers, Bomb, Ninja, Super...) have stats that are a bet. This is probably why the Tack Shooter "felt off". Only an in-game read settles it. |
| **Performance is 40-100x below target.** | ARCHITECTURE §7 target: early rounds >= 1000x real time. **[measured]** meta-vs-meta on park, single process: 1,566 ticks/s (26x) in round 2 with 2 towers; 655-770 ticks/s (11-13x) in rounds 3-4 with 4-6 towers. Clone of a round-4 state 2.8-4.0 ms (target < 2 ms at round 30). Idle-only number in CONFORMANCE (16k ticks/s) is not representative. | A 30-round match is about 90k ticks: 2-3 min of CPU before late-round load. "Hundreds of what-ifs per 6 s income tick" needs 30 s horizons (1,800 ticks) at 1-3 s each: roughly 20-40 per sweep on 8 cores, and worse late. Self-play training at scale (10^4-10^5 matches) is out of reach in this implementation. |
| **Speed can't be rescued by NumPy.** Engine-order fidelity (bloon vector order, grid scan order, insertion-order tasks, per-bloon status maps) forces per-entity Python loops; `f32()` wrapping adds a call per scalar op. | `engine/bloons.py` 19 for-loops, 91 np calls, 36 f32 calls; `projectiles.py` 94 f32 calls | The SoA/NumPy design pays NumPy's overhead without getting NumPy's throughput. |
| **The scripted "meta" bot cannot survive its own game.** | **[measured]** meta vs meta, park, seed 1: `both_dead` at tick 4946, round 4 | The league (`08` §3) has no viable baseline; Bloonchipper handlers landed hours ago (WS4b) and may be the cause. Tuning its opening now (in progress) is tuning against an unverified engine. |
| **Known holes in the engine.** | G11 Heli/Ace never attack; G12 stubbed handlers (Boomerang/Dartling/Engineer RestoreAmmo, Cobra tasks, Engineer traps, Super Monkey sacrifice); knob fallbacks reached by nearly every tower (`child_spacing_px`, `random_fire_model`, `chain_tasks_model`) | Two whole meta-relevant towers (Ace is loadout rank 2) are absent. |
| **Two-client network model is simplified.** The sim runs both authoritative fields; the real client sees a *mirror* of the opponent with empty-region sync and 2 s cash sync. | ARCHITECTURE §5, G10 | Fine for own-field decisions; the bot's "opponent board" is more exact in the sim than in the real client. Modest risk, but it means the live perception layer must be designed around the mirror, not the sim's observation. |
| **Test suite verifies the spec, not the game.** | Every expected value in CONFORMANCE traces to ES, research tables, or the sim's own goldens. | 1,800 green tests say "the code does what the document says", which is necessary and not sufficient. |
| **Scope text was inconsistent (resolved: Boosts Only).** | `research/strategy/*.md` headers said "Assault, ClassicRules (powers on)" (ClassicRules; not our scope); the sim, ARCHITECTURE and this brief say Boosts Only. | Docs now say Boosts Only; ClassicRules facts are labelled "not our scope". |

### 1.4 How far from "identical to the real game"

Structurally: most of the Boosts Only surface exists (rounds, sends, 20 of 22 towers attack, 3 powers, farm/bank,
village, statuses, network latency model). Fidelity: unknown, and the honest prior is "many small divergences plus a
few large ones (upgrade model, child spacing, handler stubs)".

Strict bit-identity is impossible by design, and the ES already says so: mid-round towers seed from `clock()`,
`CRandomFireTask` falls back to libc `rand()`, real latency jitters, and the opponent's field on your client is a
mirror. The achievable target is **"own field bit-identical within a round given the same inputs"** plus
**"opponent field equal in everything the client resyncs (cash, income, lives, sends)"**. That is enough for the bot.

### 1.5 What "identical" can realistically be verified against

| Oracle | What it gives | Access | Checked |
|---|---|---|---|
| **Sandbox mode** | Single-field local game: any tower, any bloon set sent to yourself, any round (`CGameScreen::StartSandboxRound(int)`), pause, unlimited money (`Sandbox.mode`: `Money 9999999`, `HasLiveOpponent false`, `AllowPause true`). Ideal for controlled experiments. | "Sandbox mode is only available to Club members." **[binary string]**. Uses ruleset `Defense + Sandbox`, and "No tower boost power set for sandbox!" suggests the powers differ. | `CSandboxHud::{SendBloons, ClearTowers, ClearBloons, ResetPowerCooldowns, StartSandboxRound}`, `Modes/Sandbox.mode`, `RuleSets/Sandbox.ruleset` |
| **Private match between two accounts** | Full two-client behaviour incl. round scheduling, latency, mirror sync. | Needs a second Steam account/copy. | `Modes/Private.mode`, `private_match` endpoints |
| **Battles TV replays** | A timed **network-message stream per client** (`CSpectateClient::SMessageAtTime`, `ReceiveMessage(CNetworkMessage, float)`), re-simulated locally in spectator mode. Carries builds/upgrades/sells/sends/powers with times, lives events, and 2 s cash/income ticks. | Downloaded through the client from `replays-static-api.nkstatic.com`; replay format is version-locked ("replays created in earlier versions can no longer be viewed"). | `Replays::CSpectateClient::{DigestReplay, TranslateReplay}`, `CReplayPrinter::Print` ("ReadableReplays.cpp", `%s.replayscript`, "Replay dump not enabled") |
| **Ghost / Challenge mode** | You play live against a **recorded opponent stream** (`CGameScreen::EnterGhostGame(..., array<CSpectateClient,2>, SMatchMetadata, ...)`, `CGhostGameController` handles every opponent event type). A local two-field game with one authoritative side. | Fed by server "challenge replaydata" normally. | `Modes/Ghost.mode` (`GhostModeGame: true`), `CGameScreen::ProcessGhost` |
| **Own-match screen recordings** | Coarse: lives, cash, pops visible; no tick precision. | Free. | n/a |

Bottom line for §1: the project is a well-built **unverified** reimplementation that is too slow for its own plan. The
next unit of work that moves the end goal is not more engine code; it is a ground-truth loop.

---

## 2. Review of past decisions

| Decision | Verdict | Why |
|---|---|---|
| **Python + NumPy for the sim** | **Change** (keep Python as the spec/reference, test harness, data layer and bot logic; move the tick engine to a compiled core) | **[measured]** 11-26x real time with 2-6 towers vs the 1000x the plan needs; the engine's ordering rules defeat vectorisation, so NumPy buys nothing here. A compiled core (C++ with libc++, pybind11) mirrors the engine's own data structures (`std::vector` order, `std::map` by bit, libc++ `std::sort` instability for AoE ties) more faithfully than SoA arrays. Do the port **after** the first verification pass, not before, or the same guesses get ported. |
| **Reimplementing the engine from disassembly** | **Keep as the spec; stop extending it blind** | The ES is excellent and makes every other option cheaper. But it was produced without running the game, and its dynamic plan is still at zero. The next 32 answers come from lldb in an hour each, not from another week of reading. Also see §3.5: with full symbols, porting decompiler output is often cheaper and more exact than prose-then-Python. |
| **8-workstream parallel split** | **Retire** (it served its purpose) | It produced 35k lines in two days, with the expected integration debt: seams with `NotImplementedError` defaults, duplicated test layers (`tests/wsN` and `tests/conformance`), post-merge findings (F1 Buccaneer crash, F2 scenario positions), and a baseline bot that dies in round 4. From here the work is serial and empirical (verify, diff, fix). Drop "one owner per file". |
| **Data-driven task handlers** | **Keep** | It is the engine's own structure (`CWeaponTaskManager`, `*Task::FireAt`, task trees in `.weapon` files). The registry plus `UNIMPLEMENTED` reporting is the right way to grow coverage. Risk is only in handler semantics (G12), which is a verification problem. |
| **Knob-based unknowns** | **Keep the mechanism, change the process** | 78 knobs is honest, but a knob only has value if something is scheduled to resolve it. Today nothing is. Freeze new knobs, attach each existing knob to a concrete oracle experiment, and delete knobs by deciding. Also note: goldens and the bot are implicitly tied to the default knob vector; 2^78 sims is not "the" sim. |
| **The scripted bot** | **Keep as a regression opponent; stop hand-tuning it now** | It is needed so matches run end to end. Tuning its opening against an unverified engine (in progress) is work that will be redone. Minimum bar: survive natural rounds to 20 with the meta loadout; nothing more until fidelity is measured. |
| **Boosts Only scope** | **Keep; fix the docs** | Smallest power surface, what the top arenas use, forced loadout removes a decision dimension. The research docs formerly said ClassicRules (ClassicRules; not our scope); they now say Boosts Only. |
| **Testing strategy** | **Change** | Current tiers: spec numbers, research tables, self-goldens. Add the missing tier: **traces from the real engine** (per-tick bloon distance/health, weapon timers, projectile positions, cash/lives) diffed against the sim on the same action log, reported as "first divergent tick". Consolidate the ws/conformance duplication once that exists. Keep goldens for regression. |
| **Separate L0/L1/L2 fidelity levels** (strategy docs) | **Keep the idea, reorder** | L0 analytic and L1 event-sim only earn trust from a correct L2. Build the correct, fast L2 first; derive L0/L1 (or a learned surrogate) from it. |
| **My earlier answer "don't turn the binary into an RL environment" (no offline match, real-time, no forking)** | **Partly wrong; see §3** | "No offline match" is false in a useful sense: Sandbox and Ghost/Challenge run the engine locally with no live opponent; the server is matchmaking, relay and replay storage, not simulation. "Real-time only" is one compare instruction (`acc = min(acc, 6*step)`) and a `DrawView` call. "No forking" is a property of the GUI app, not of the engine. What stays true: RL is the wrong tool regardless (§4.1). |
| **My rejected proposal "Python sim for training, real binary as oracle via lldb/replay playback"** | **Reframe** | Every path in §3 still ends with "the real engine is the only ground truth". What was wrong in the proposal: *replay playback* as the oracle is uncontrolled, non-deterministic and server-dependent. The right oracle is **controlled experiments in Sandbox with a trace recorder**, where we choose the inputs. |

---

## 3. Brainstorm: more efficient test environments

Legend: Effort S/M/L/XL (days to weeks to months), Speed as a multiple of real time, Fidelity 1-5 (5 = the real
engine), Risk = technical, with ToS/legal flagged where relevant. Everything stays local and uses the installed game
through its own features; nothing uploads.

### 3.1 Sandbox + lldb (the ES dynamic plan, finally executed)

- **What:** attach `lldb -p` to the running client in Sandbox, use the 32 breakpoints already listed in ES with their file VAs, log values, run the 7 upgrade-swap experiments from `upgrade_diff_report.md` §0 (Tack 1,1,1,1 Ring of Fire cooldown 1.324 vs 0.202; bank 1,1,2,2,2 MaxShots 45 vs 63; etc.).
- **Feasibility:** high. Binary is unsigned (no code signature load command) so lldb attaches without entitlements. Sandbox needs Club **[binary string]**; the ES also lists "a private match" as the alternative.
- **Effort S** (the plan exists). **Speed** 1x. **Fidelity 5** for single-field mechanics; does not exercise round scheduling between two clients. **Risk:** low; Sandbox uses `Defense + Sandbox` rules, so compare mechanics, not economy.
- **Gates:** Club membership (user decision), and permission to attach a debugger to the local client (user decision; it is read-only observation of one's own process).

### 3.2 Trace recorder: injected dylib that dumps per-tick engine state

- **What:** `DYLD_INSERT_LIBRARIES` a small dylib (works for unsigned, non-hardened third-party binaries; launch the binary directly rather than via Steam's launcher). Hook `CGame::Process` (0x100213f60) and after each tick walk `CBloonManager`'s vector (ES gives +0x340 distance, +0x300 health, +0x2fc/+0x2f8/+0x2f9 flags, type at info+0x30), each tower's weapons (+0x60 state, +0x68 timer, +0x330 RNG), live projectiles (position, prev +0x2cc, pierce +0x278), profile cash/income/lives. Also hook the input/event path to log every player action with its tick. Write a compact binary trace.
- **Then:** a Python "trace replayer" drives `bloonsim` with the same action log and reports the first tick where any column differs. This becomes the project's fidelity metric.
- **Effort M** (2-5 days; offsets are known for 6.24). **Speed** 1x (recording), unlimited (diffing). **Fidelity 5.** **Risk:** low-medium (version-locked offsets; occasional crash). Works in Sandbox, private matches, ghost mode, or ordinary matches you play anyway.
- This is the cheapest thing that converts "CONFIRMED by reading" into "CONFIRMED by observation", and it keeps paying as the engine gets ported.

### 3.3 Drive the real engine offline through its own replay/ghost entry points

- **What:** build an `array<CSpectateClient,2>` whose message deques we fill ourselves (both players' actions as the known event types: 15 built, 16 sold, 17 upgraded, 18 sent wave, 32/33/51 powers, 13/14 round messages, plus `CGameNetTickMessage`), then call `CGameScreen::EnterSpectateGame` or `EnterGhostGame` from the injected dylib. The game's own engine then simulates a complete two-field match from our script, with no live opponent and no matchmaking. **Spectator mode honours `CChangeSimulationSpeedEvent`** (ES §1.2), so it runs faster than real time; the 6-ticks-per-frame clamp still caps it at about 6x at 60 fps unless patched (see 3.4).
- **Ghost mode variant:** our side authoritative and driven live by the bot's actions (injected as input events), the opponent side a scripted stream. That is an offline bot-vs-scripted-opponent environment on the real engine.
- **Feasibility:** plausible but unproven **[speculation]**. The pieces exist with names (`CSpectateClient::ReceiveMessage(CNetworkMessage const&, float)`, `SetGameStartTimeOffset`, `SMatchMetadata`, per-event `Serialise`/`Deserialise` functions). The unknowns are the `SMatchMetadata` contents (map, rules, loadouts), the lobby/screen state machine before `EnterSpectateGame`, and whether login is required to reach a game screen at all.
- **Effort L** (2-4 weeks). **Speed** 6x, maybe 20-50x with the clamp patched and rendering skipped **[speculation]**. **Fidelity 5** for the engine; note that in pure spectate both fields are mirrors (`eSimulationType 1`), so `ApplyPlayerDamage` returns early and lives come only from events; Ghost mode avoids that for our side. **Risk:** high engineering, fragile across versions; no state forking.

### 3.4 Speeding up or batching the real game

- **Clamp:** `acc = min(acc, 6*step)` in `CGameScreen::Process` (constant 6.0 at 0x100b112d0). Do not patch the constant: ES notes the same 6.0 is read by `CShredBloon::Apply` for BFB/ZOMG layers. Patch the compare's operand or the branch, in memory, from the dylib.
- **Rendering:** hook `CApp::DrawView`/`CGame::DrawAllLayers` to return early; keep `CApp::StartFrame` so frame time flows. Audio similarly.
- **Multiple instances:** Steam allows one client per account; multiple engine processes would mean bypassing `libsteam_api` init, which is ToS-grey. Don't.
- **Effort S-M** on top of 3.2/3.3. **Speed** 10-50x per instance **[speculation]**, single core. **Fidelity 5.** **Risk:** moderate; never a training-scale environment, useful for verification runs and league evaluation.

### 3.5 Decompiler-assisted native port ("recompiling the engine")

- **What:** export Ghidra/IDA decompilation of the ~2,300 engine-core functions (full symbols make this unusually clean), hand-clean them into a C++ library that keeps the engine's class layout, container types and float32 arithmetic, link against libc++ so `std::sort`/`std::map` behave identically, expose it to Python with pybind11 (same `MatchState`-like API as today, so the tests, players, UI and replay tooling survive).
- **Why it beats prose-then-Python:** every ordering rule, rounding, `<=` vs `<`, and flag check is carried over mechanically instead of being re-derived; the ES becomes the commentary rather than the source. Why it beats a from-scratch Rust/C++ rewrite: same reason, plus libc++ parity.
- **Effort L-XL** (4-8 weeks for the Boosts Only surface, growing with towers), but mechanical and parallelisable per class. **Speed** native: 100-1000x real time single core **[speculation, typical for this size]**; state is plain structs, so snapshot/fork is a deep copy in microseconds. **Fidelity 4-5** (decompiler slips exist; 3.2 catches them). **Risk:** the result is a derivative of the game's code and must stay private (user decision); needs the oracle anyway.
- **Lifting instead of porting** (McSema/remill/Ghidra-to-LLVM): exact semantics, but lifted code drags the whole runtime (allocators, vtables, exceptions, boost) and is miserable to interface with. Not recommended beyond leaf functions.

### 3.6 Headless real engine harness (the moonshot)

- **What:** from the injected dylib, construct the engine objects directly, bypassing screens: `CGameSystemPointers` (its constructor takes 29 managers/factories **[binary]**), `CGame(CGameSystemPointers*, eSimulationType, SPlayerPacket*)`, `CGame::LoadRules/LoadSetup/LoadMap/Init`, then loop `CGame::Process` and `CPlayerGameController::FixedProcess` ourselves, with the round timers re-created from `CGameScreen::UpdateRoundStartTimer` logic. No rendering, no network thread. Snapshot/fork by `fork()` of a single-threaded harness process (copy-on-write memory gives a near-free state fork, which is exactly what the analyzers want).
- **Feasibility:** uncertain **[speculation]**. Blockers: the factories load from the data archive through the app's file system singletons; `PopBloon` reads sprite extents from `CCompoundSprite` for child spacing, so sprite loading cannot be skipped; many objects touch `CTextureManager`/audio in constructors.
- **Effort XL** (1-3 months of reverse engineering with no guarantee). **Speed** potentially 100-1000x. **Fidelity 5 with fork.** **Risk:** very high. Worth a time-boxed spike (one week) only after 3.2 exists, because 3.2 tells you how far the engine's behaviour is from the Python sim; if the gap is small, 3.5/3.8 are better bets.

### 3.7 Emulated leaf functions as an offline oracle

- **What:** map `__TEXT` into Unicorn (Python), call pure engine functions directly with crafted arguments: `CPath::Setup` (segment lengths, teleports), `CModifierStack::CalculateCooldown/CalculatePoppingPower`, `CRoundFactory::Seed/GenerateBloonType`, `CCubicBezier`, `MATHS::*`, `CBloon::GetBloonSpeed` on a fake `SBloonInfo`, `CTowerFactory::ApplyUpgrade` on a constructed tower (harder).
- **Feasibility:** high for leaf math, medium for anything that allocates. **Effort S-M per function.** **Speed** irrelevant. **Fidelity 5** for what it covers. **Risk:** low. Needs no Club, no login, no running game. Unconventional and cheap; it settles the "Euclidean path lengths", rounding and RNG questions without touching the app.

### 3.8 Hybrid: real engine for verification, fast surrogate for search

- This is where every option above lands. The only open questions are (a) what the fast side is: the Python sim as-is (too slow), the Python sim with its hot loops in C++ (medium), the ported engine (3.5), or the harness (3.6); and (b) how traces flow from the real engine into tests (3.2). I recommend 3.2 now, 3.5 as the fast side, 3.6 as a time-boxed spike.

### 3.9 Replays as ground truth and as human data

- **As fidelity oracle:** weak. A replay is inputs plus coarse outputs (lives events, 0.5-2 s cash/income syncs, round messages), re-simulated non-deterministically. Useful as a *smoke test* ("our sim reaches the same lives timeline within tolerance"), not as a tick oracle.
- **As human data:** strong. Thousands of top-player games as timestamped action streams (builds, spots, upgrade orders, sends, boost timing) are an opening book, a rush-timing distribution and an opponent-model prior in one. Capture by hooking `CSpectateClient::ReceiveMessage` or `CReplayManager::RequestReplayDataResponse` in the dylib while you browse Battles TV in the client; `CReplayPrinter` already knows how to print messages readably ("Replay dump not enabled" is a settings flag, presumably from the server SKU JSON `replay_settings` **[speculation]**; flipping it in memory is local-only).
- **Effort M.** **Risk:** version-locked format; scraping the static API outside the client would be grey, so only capture what the client itself downloads during normal use.

### 3.10 Recording human play (own matches)

- Screen video plus an input log of the user's own games. Needed for the perception layer regardless; as a sim oracle it only gives lives/cash/pop timing at frame granularity. **Effort S. Fidelity 2.**

### 3.11 Learned simulator

- A model predicting (held/leak time/margin) from (board, rush) features. It needs a trusted sim to generate labels, and it is worst exactly where the bot cares most (tail cases near the margin). Keep it where `08` §2 puts it: a pruner/surrogate for the analyzers, trained later from the verified engine. **Not a path to fidelity.**

### 3.12 C++/Rust/JAX rewrite from the ES (no decompiler)

- **JAX:** wrong tool. Per-entity ordering, dynamic container sizes, branchy statuses and insertion-order tasks do not batch; XLA would fight the semantics. Rule out.
- **Rust:** fine language, but libc++ parity (`std::sort` tie order, `std::map` iteration during erase) must be reimplemented by hand, and the port is from prose, so it inherits every ES gap. 
- **C++:** right target, and 3.5 is the better way to get there. A from-the-ES rewrite only makes sense if the decompiler route is ruled out for policy reasons.

### 3.13 Summary table

| Option | Effort | Speed | Fidelity | Risk | Needs |
|---|---|---|---|---|---|
| 3.1 Sandbox + lldb | S | 1x | 5 (single field) | low | Club, debugger OK |
| 3.2 Dylib trace recorder + diff | M | 1x record | 5 | low-med | injection OK |
| 3.3 Engine via spectate/ghost entry points | L | 6-50x | 5 | high | injection OK, RE |
| 3.4 Clamp/render patches | S-M | 10-50x | 5 | med | on top of 3.2/3.3 |
| 3.5 Decompiler-assisted C++ port | L-XL | 100-1000x | 4-5 | med | policy OK, oracle |
| 3.6 Headless harness + fork() | XL | 100-1000x | 5 | very high | deep RE |
| 3.7 Unicorn leaf-function oracle | S-M | n/a | 5 (leaf) | low | nothing |
| 3.9 Replay capture | M | n/a | 2 as oracle, 5 as human data | low | client browsing |
| 3.11 Learned sim | M | 10^4x | 2-3 | low | trusted labels |
| Python sim as-is | 0 | 11-26x | unknown | n/a | n/a |

---

## 4. Brainstorm: creative paths to the end goal

### 4.1 Search vs RL vs solved subproblems

- **RL end-to-end is a poor fit.** Matches are 15-40 minutes of game time with sparse terminal reward and a tiny number of decisive decisions; a policy needs 10^5+ episodes; at 1000x real time that is still about 10^3 CPU-days per training run, and you have no way to verify the learned policy except in the sim it was trained in. Rule it out as the main method.
- **The game decomposes.** (a) *Defense sufficiency* is a deterministic question: does board B on map M at round r hold rush R with reactions X? It is an oracle call, cacheable per (map, board template, round). (b) *Economy* is closed-form: income every 6 s, eco sends at 1:25 with known unlock rounds, farms with per-round payouts, sells at 80%. Optimal eco timing is a small integer program per map, not a learning problem. (c) *Attack and reserve* is the only strategic part: a two-player game of hidden cash with observable boards. Treat it as search with interval beliefs (already in `04`/`05`) plus a learned opponent prior.
- **So: search over a solved substrate, with small learned parts** (hold-table surrogate, opponent prior). This matches `01`/`04`/`05`/`06`, which are sound; what they lack is the verified, fast oracle underneath.

### 4.2 Exploit the game's structure

- **Natural rounds are fixed** and sends are a 25-item menu with a 5-slot FIFO queue: the rush space at any round is enumerable (dominance-pruned to tens or hundreds). Precompute **hold tables** per map x side x playbook board x round offline. At runtime the threat analyzer is a lookup plus a few confirmations.
- **Eco curves are arithmetic.** Precompute, per map and opening, the cash trajectory under each eco policy and the opponent's cash upper bound given observed sends. The "they are saving for round 13" detector is a threshold on that bound.
- **Deterministic per-tower RNG reseeded every round start** means spread patterns and RandomFire targets of towers placed before the round are predictable; most Boosts Only damage is deterministic anyway. Treat randomness as negligible except for the clock-seeded mid-round towers.
- **Round-start scheduling** (`min(host+4.5, guest+4.0, ...)`) means the host can influence round pacing by clearing fast; a measurable edge if the bot is host (`host_slot` knob to resolve).
- **Sell/rebuild timing** and bank withdraw are exact-cash decisions the sim can brute-force.

### 4.3 A minimal viable bot that wins early

What beats most humans is not "optimal"; it is never making the three classic mistakes: dying to an affordable rush, idling eco, and attacking into a held board. An MVP:
1. One meta loadout (Chipper-Farm-Wizard) and per-map opening books taken from replays/videos (spots and purchase order).
2. Perfect eco micro: keep the queue busy with the best 1:25 send, aligned to the 6 s payout; stop eco exactly when the hold table says the reserve is needed.
3. Hold tables from the current sim, sanity-checked in Sandbox for a handful of boards (even an unverified sim gets "does 2/2 chipper hold 5x grouped zebra" right more often than a human guess).
4. Three scripted punish patterns: round-13 regrow-zebra all-out with Bloon Boost, punish-sell (opponent sold: push now), punish-greed (opponent bought a big farm upgrade: push with what their reserve cannot hold).
5. A crude perception layer that reads only cash, lives, round, send icons and tower sprites on the opponent side.

This can play real games months before "identical". It also generates the live data the calibration loop needs.

### 4.4 Human data

- Replays (3.9) are the best source: timestamped actions of strong players on every map. Mine them for opening books, spot choices, rush timing distributions conditioned on observable state, and boost usage. Videos are a weak second (titles and auto-summaries only, per `meta_loadouts.md`).
- Use human data for priors and books, not for imitation of the decision layer; the bot should out-calculate humans on holds and eco, and copy them only where calculation is expensive (spot choice, opening).

### 4.5 Opponent modelling

- Cash/income interval bounds (planned) plus **behavioural priors from replays**: P(all-out at r13 | banked >= 3.5k), P(sell-to-rush | farms >= 4 and queue empty), reaction latency distributions (how fast humans Tower Boost after a send lands). Humans are exploitable in timing: bait Tower Boost with a quarter-cost send, hit during its cooldown (already in `mechanics_tips.md`).
- Treat the opponent's visible board plus their sends as a type signal (eco player, farm player, rusher) and keep a small mixture over types.

### 4.6 What actually decides high-level BTDB matches

From the research (`rushes.md`, `mechanics_tips.md`, `meta_loadouts.md`) and the engine facts:
- **Eco discipline and timing** (send every payout, right send, right stop) compounds into the mid-game cash gap.
- **The calendar windows** (r4 pinks, r8 regrow, r12 camo, r13 all-out, r15 ceramics, r18 MOAB, r20 BFB, r22 ZOMG) decide most games: being held at each and punishing an opponent who is not.
- **Farm transitions and sells** (5 farms by r13, sell 4 for a 4/0 at r18-20, or bank) and whether the opponent catches you mid-transition.
- **Boost economy**: 3 Tower Boosts are the defender's reserve; baiting one is worth more than any single send.
- **Not dying to the affordable rush**: the coverage invariant. Everything else is second order, including projectile-level micro.
- **Live execution**: the 6.24 desktop input rule (no placement during a send) and perception latency matter more than tick-level fidelity for the live bot.

---

## 5. Recommendation

### 5.1 Revised roadmap (ordered)

1. **Ground truth first (1-2 weeks).** Resolve access (Club for Sandbox, or a second-account private match). Run the 32 ES checks and the 7 upgrade-swap experiments with lldb (3.1). Build the dylib trace recorder and the Python trace diff (3.2). Deliverable: a `docs/simulator/fidelity.md` table of first-divergence ticks per experiment, and knobs resolved or deleted. Everything else waits for this; it also answers "Tack feels off" definitively.
2. **Fix what the traces say (1-2 weeks).** Expect the upgrade model, child spacing, a handful of handler semantics and the Bloonchipper to move. Re-baseline goldens. Make the meta bot survive natural rounds to 20; nothing fancier.
3. **Choose and build the fast core (4-8 weeks).** Default recommendation: decompiler-assisted C++ port (3.5) of the engine core behind the existing Python API, verified against the same traces. If step 1 shows the Python sim is close and the diff is small, the cheaper variant is porting only the BLOONS/TASKS/TOWERS phases to C++ and keeping Python around them. In parallel, a one-week time-boxed spike on the headless harness (3.6); keep it only if it runs a match.
4. **MVP bot on the fast core (3-6 weeks).** Hold tables + eco planner + opening books + three punish patterns (4.3); scenario library from `08` §4 as the regression suite; perception reduced to the few HUD numbers it needs; live games in private matches or arenas as the real validation.
5. **Then** the full analyzers, opponent model from replays, per-map playbook search, league and surrogate training, in that order.

### 5.2 Stop doing

- Hand-tuning the scripted bot's opening before step 1 lands.
- Adding knobs; each new unknown should become an experiment in the trace plan instead.
- Verifying towers by re-reading disassembly when the game can be instrumented in an afternoon.
- Growing the 8-workstream process and its per-WS test layer; one integrator, one fidelity loop.
- Treating "tests green" as progress on fidelity.

### 5.3 Keep

- The data layer and `GameData` fingerprinting.
- `engine_semantics.md` as the spec and its dynamic plan as the first sprint.
- Plain-data state, digests, fork, replay logs, the Player/Observation API, the pygame UI (useful for debugging traces visually).
- The task-handler registry and `UNIMPLEMENTED` reporting.
- Boosts Only scope; the strategy docs `01`, `04`, `05`, `06` (their architecture survives a core swap).

### 5.4 Decisions the user must make

1. **Oracle access:** Club membership for Sandbox, or a second Steam account for private matches, or neither (then the only oracles are replays and own-match recordings, and fidelity stays unverified).
2. **Instrumenting the local client:** allow attaching lldb and injecting a dylib into the running game on this machine (read-only observation, local patches like the frame clamp, no server effect). Without this there is no ground truth at tick level; say yes or no explicitly.
3. **Fast core language and method:** C++ via decompiler-assisted port (recommended; result is a private derivative of the game's code), vs C++/Rust rewrite from the ES only, vs Python with C++ hot loops.
4. **Scope text:** decided: Boosts Only everywhere; the research docs were updated (ClassicRules; not our scope).
5. **Moonshot budget:** whether to spend one time-boxed week on the headless harness (3.6).
6. **Replay capture policy:** capturing message streams of replays the client downloads during normal browsing (recommended, local only) vs not touching replays.

### 5.5 Scratch artefacts

Listings used for this review are under `scratch/review_out/` (git-ignored): `bin_classes.txt`, `sec_*.txt`
(symbol groups), `bin_strings_hits*.txt`, `gd_mode_files.txt`, `bench.json`, `loc.json`, `knobs.txt`.
