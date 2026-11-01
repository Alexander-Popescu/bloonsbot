# Independent review: bloonsBot against the goal "farm medallions in the Battle Arena ladder and reach rank 1 with the most consistent win bot"

*Written 2026-11-01 by an independent reviewer (Fable) asked by the owner to look at the whole project from scratch: read-only, no commands, no edits. Saved verbatim by the coordinator. The plan documents were updated from section 7 the same day (see the "Review 2026-11-01" notes in `docs/ROADMAP.md`, `docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`, `docs/backlog/FEATURE_QUEUE.md`, `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`, `docs/decision/DESIGN.md`, `docs/AGENT_RULES.md`); section 8's questions are the owner's to answer.*

Everything below was read from the repo only (ROADMAP, PLAN, DESIGN, PRO_DATA_TO_DEFAULTS, the results files, the live docs, the decision code, the data files). No command was run, no file touched. Where a claim in the coordinator's notes could not be found in the repo it is marked as such.

## 1. Verdict in ten lines

1. The project is not currently on a path to a consistent-win online bot; it is on a path to a bot that beats a simulator-internal rusher, and that path is itself stalled (pro arm 6-0-34 vs champion 0's 22-0-18, `docs/strategy/results/pro_paired_2026-11-01.md`).
2. The bot has played zero matches on the real client. Every live item that touches the client (E1, E4, E5, E8's validation) has been "waiting on the user" since 2026-10-22 (`docs/ROADMAP.md` Phase E; `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md` "G3 status").
3. The live design (memory feed from an injected dylib, in-process input ring) rests on the recorder being armed in matchmaking, which the project's own rules forbid (`docs/ground_truth/RUNBOOK.md` §0: "Matchmaking / ranked / events: dormant (forced), never") and which carries a stated ban risk; the decision (`docs/live/G3_PLAN_2026-10-21.md` §7 Q1, branch `live-armed`) has been open since 2026-10-21.
4. The only reacting yardstick, `br`, is the hand-built meta script plus the exact kill finder with the bot's cash visible; its eco ($650 at round 20) sits between the pro p25 and p50 (`docs/decision/ECO_INCOME_TARGET_2026-11-01.md` §2). Beating it is neither necessary nor sufficient for beating humans, and the champion gate is built on it.
5. The pro-data pipeline is sound at the extraction end (285 replay files, 9245 placements, 1900 scored rushes) and statistically empty at the output end: 303 of 339 "lines" have one member, per-map loadouts rest on 2-7 players, and 24 lines come from games shorter than 10 rounds (`PRO_DATA_TO_DEFAULTS` §8 "Still open").
6. The simulator's verdicts, the thing every decision rests on, flip 75-83 % (holds) and 25-31 % (kills) on an RNG redraw (`PLAN_2026-10-19` "G1 status (c)"); the 5-fork vote that was decided as the rule is only in the `pool` preset, 1 by default.
7. On real pro positions the kill finder's "robust kill" is wrong 22 times in 23 (`docs/decision/PRO_YARDSTICK_2026-10-30.md` §9: precision 0.04) and the vulnerability finder misses 57 % of the leaks pros took, which is exactly the over-defence that freezes the pro arm's income.
8. Training (stages 2, 3, 5) produced null results after roughly eleven merged `train-*` branches; it was stopped correctly, but the code, docs and roadmap items remain as active surface.
9. Documentation is the largest single cost centre: `ROADMAP.md` is 1232 lines of accreted status prose, `DESIGN.md` is over 3000 lines, and results files carry 300-row tables (`pro_lines_eval_2026-11-01_floor.md`), all maintained by hand.
10. **The single biggest risk:** no closed loop with the real game. Strength is being tuned to an internal opponent, on verdicts that are not RNG-robust, under latencies 2-4x faster than the live loop delivers, with the one mechanism that would make live play possible undecided. Every week spent on eco patches before a human is beaten once is a week measured against the wrong thing.

## 2. Methodology critique

### (a) Simulator-as-truth and the fidelity evidence

What is verified is the combat and power layer tick-exact on three Battles TV spectator traces, two Sandbox sessions and one private match (ROADMAP Phase A: A2, A4, A6, A9, A10, A11 done; 17 engine fixes with trace regression tests; `semantics-v1` discipline). This is real and good work. What is not:

- **Rules.** The decision log says Arena ZOMG+ is the target (2026-10-28), yet "every evaluation to date ran Assault / FreePowerups_BoostsOnly" until 2026-10-31 because `MatchConfig` was built without a mode (`PRO_DATA_TO_DEFAULTS` §8 "Rules finding"). The one private recording (session P) ran ClassicRules. A7 (all three Boosts Only powers twice on an authoritative client) is still partial. The ladder's actual ruleset at ZOMG+ (Default with free power choice vs BoostsOnly) is not stated anywhere I could find; the dataset has 168 Default and 106 BoostsOnly matches and pools them for the book, loadouts and the income curve.
- **Replay reconstruction.** The 60 % figure (`PRO_YARDSTICK` §8d: 254/425 positions high fidelity, 236/372 through round 25) is after a "resync" mode that resets cash at every GT sample and takes lives from the record, so it measures local fidelity between samples, not the sim's ability to replay a match. The remaining 171 low-fidelity positions are "measured engine disagreement (the field's leaks)" (§8d, §8f item 2), including boss rounds (DUSFVMK: 2797 lives leaked over 30 s where the record lost none) and Play With Fire (an unmodelled rule). Before resync, every one of the 12 simulated matches ended early by lives.
- **Powers.** Arena/Default allows every power; the sim models Sabotage / Economy powers "only partly" (`PRO_YARDSTICK` §6). 168 of the 285 pro matches are in that group.
- **Boss arenas.** The pro-room gate (`loadouts.json` `pro_rooms`: boss, bloonarius, dreadbloon, lych, phayze, vortex, blastapopoulos) admits matches with boss rounds the sim does not reproduce. Their economy and build orders are shaped by the boss, not by the opponent, and they feed the income curve and the lines without a flag.

Conclusion: the simulator is a good combat model and an unverified economy-and-rules model for the target mode. "Exact to the game" is true of the tick engine and not yet of the match the bot will play.

### (b) The evaluation yardsticks

| yardstick | what it measures | what it cannot measure |
|---|---|---|
| `br` (meta script defence + exact kill finder; the bot's cash visible) | whether a given build survives a perfectly timed rush from a mediocre eco | human eco pressure, human openings, human reaction delays (4.9 s median, `UNBEATABLE` §1), the opponent adapting its line |
| champion 0 on the same draws (paired W-D-L, pair Elo, SPRT) | whether a change beats the previous bot against `br` | anything about humans; the pairs are dominated by `br`'s fixed script, so 22 of 40 pairs are "equal" |
| open-loop recorded pro | replay fidelity (correctly retired 2026-11-01) | strength |
| `proline` (decision player on a full recorded line) | design says survival/eco of a pro build under the bot's own finders | its reactions are the bot's (so it inherits every finder bias); the coordinator reports 2-38 but no results file for that run exists at any name under `docs/strategy/results/` that I could resolve (`pro_reacting_build_2026-10-31.md` is the build note, "not run") |
| scorecard at round 14 | lives / cash / income / tower value at one tick | nothing after round 14; the A-book run died at rounds 19-32 |
| D9 pro positions (`PRO_YARDSTICK`) | finder agreement with what pros did and what happened; placement agreement | strength in a match; late game (fidelity) |

None measures: humans reacting to the bot, the live client's latency (the harness's `latency_ticks` were raised to the measured live p95 on 2026-10-22, which cut champion 0 from 21-9 to 15-15 vs `br`, `docs/decision/results/latency_eval_2026-10-22.md`; the pro runs do not state which value they used), network conditions, disconnects, the lobby, or the ladder's opponent distribution. "Beats `br` in the sim" does not predict ladder wins: `br` never ecos like a pro, never banks for a round-13 all-in the way the pro replays do (`pro_opponent_2026-10-31.md` "Losses": 114-147 lives in one round-13/14 send), and never adapts. Note also that the map set changed between runs (A-book: park, the_rift, offside, shipwreck, hydro_dam; the Arena runs: park, the_rift, offside, interchange, snowy_castle), so the "book is a gain" result and the later "lines lose" result are not on the same maps.

### (c) The pro-data pipeline

Sound: the headless harvest (273 replays in one overnight run, no clicks, `docs/live/BTV_HEADLESS_2026-10-29.md`), the extractor with cash/income on every action (extractor 3), the placement clustering (held-out median 33.7 px vs 38.4 px for the hand book, paired 25.8 vs 38.4 on 3287 placements; `pro_holdout_2026-10-31.md`), the leave-one-out prior fit (multiplier 4.2, spread 0.03, i.e. the hand value 4.0 was already right).

Statistically thin or wrong:
- **Loadouts per map:** 528 players over 49 maps; the top row has 1 game on 8 maps and 2 on 19 (`PRO_DATA_TO_DEFAULTS` §8); per-side splits on interchange and snowy_castle rest on 2 games and produced the side-1 cells that go 0-12 in the paired run. The pooled top loadout (Farm + Dartling + Glue, 60 players) is the only row with support.
- **Lines:** at the brief's window 621 of 636 clusters had one member; the shipped window (K=6) still leaves 303 of 339 lines with one member; a "line" is therefore one player's first six purchases with that player's cash at each purchase as `min_cash` (the sampled `the_rift/BananaFarm+Bloonchipper+MonkeyAce.json`: one member, a win in a game that ended before round 10, eco window disabled, evaluated "adversary dead at round 8"). The builder clusters surrendered and disconnected games (29 and 24 of 320).
- **Eco windows:** derived from the members' sends; with one member, a window is one player's habit in one game. The eco floor then enforced that habit as a quota (`pro_eco_floor_2026-10-31.md` §4: 0.67 sends per round).
- **Income curve:** pooled over both rule groups and the boss rooms; `income` excludes farm cash (noted in `ECO_INCOME_TARGET` §2), and Economy powers inflate it in the Default group. It is nevertheless the first pro statistic with n in the hundreds per round, which is why it is the right direction.

Is "lines" the right carrier? No. The data say pros agree on the first 4-6 purchases and then diverge (§8). That is an opening book, not a line, and the planner already "takes over from there". What the data can support with n >= 200 per round through round 22 are **per-round profiles**: income, tower value, farm count, first-rush round, and the modal eco send; per loadout where n allows, pooled otherwise. A profile is a target the arbiter can track (as `eco.target` begins to do for one field); a one-member line is a schedule the arbiter fights. Imitation of pro decisions as a policy prior is the other viable carrier and is explicitly out of scope by the owner's rule (no training on the hand-built base; `PRO_OPPONENT_REACTING` §2 candidate C) — but behaviour cloning from pro recordings is not training on the hand-built base, so that rule does not actually forbid it; it should be asked (question 7).

### (d) The decision layer

Well-founded parts: fork == play for reactions (B3), the Observation-only rule (B4a), the decision/fork logs replayable byte-equal, the macro-action candidates with gates (`decision/actions.py`). Over-engineered parts: the anytime loop and verdict cache (off by default), the checkpoint reserve (off by default), the planner's searched lines (never feasible: park 2 broken, the_rift 2 broken, B10), the counter table, the opponent-type classifier (36 % six-way).

The core piece that is missing is not a module but a calibration: the vulnerability finder enumerates the opponent's lattice at `lenient` = 4x income with the full reaction catalogue and says "unsafe" at nearly every decision of a pro opening (`pro_paired_2026-10-31.md` "Why": 100 of 106 sampled rows hold eco). Each of the last three branches (`dec-eco-above-holds`, `dec-eco-floor`, `dec-eco-target`) adds a key that lets eco through a hold the finder imposed, instead of asking why the finder imposes it. The D9 numbers answer that: on pro positions the finder is right about what it finds (precision 0.80) and misses most small leaks (recall 0.43), and the kill finder's robust verdicts are refuted by human reactions 22/23 times. A pro defends thinly against what the opponent can afford *and* is likely to send; the finder defends against everything affordable. The leak-tolerance table (`0:35,10:15,13:5,22:0`) is a hand constant doing the job that a pro-derived "lives pros actually lose by round" statistic should do; that statistic is in the dataset (`eco[map][round]`, rush events with `lives_lost`) and nobody has fitted it.

The seven-rung arbiter is fine as a structure. The checkpoint/planner machinery (B2, B10, the 128-fork evaluation of 339 lines, 2762 s) is weight the goal does not need.

### (e) Training and self-play

Correctly stopped. Stage 2: coverage 91 %, prior saves 1-3 % of forks, `c1` pair Elo +12 [-50, +73]. Stage 3: value Brier improves, policy ranking at chance (tau -0.007). Stage 5: 36 % six-way. The owner's redirect (no training on the hand-built base) is right, but ROADMAP D3, D4, D11, D12 are still open items with "done when" clauses, `exploiters.json`, `counters/v1`, `s3_*.json`, `c1.json` are live files, and `LEAGUE.md`, `MIXTURE.md`, `DISTIL.md`, `MACRO.md`, `VALUE.md`, `OPTYPE.md` are maintained docs. Self-play against the bot's own mirror remains near-useless for this game (the owner's call, right); the only self-play worth anything later is against pro-cloned opponents, which needs the data pipeline's next step, not the league.

### (f) The live-play path

Neglected relative to its criticality. Built offline: memory importer exact on v6 frames, ring channel (frame age 7-9 ms p50), async thinks, memory-verified actuation with an offline guard that refuses every non-Training match (`live/actuate.py`), dry runs with 0 plan errors. Never run against the client. Not built at all: the HUD layout (`screen_calibration/` does not exist, E4 blocked on the owner's screenshots), the lobby (loadout pick, map skip, power choice; `PRO_DATA_TO_DEFAULTS` §8 D5 "nothing in `bloonsim/live/` performs"), matchmaking entry, reconnect/disconnect handling, session management (how many matches, stop rules on a loss streak), and any account-risk policy beyond the RUNBOOK caveat. The screen perception layer (E0, recall 0.956 on synthetic frames) is now a fallback that has never seen a real frame.

Two measured facts cut against the design: think results land 42-122 ticks late (periodic) and 18-49 late (event) against modelled 30 / 12 (`docs/live/results/g3_w1w2_2026-10-22.md`), and a refused native spec (Heli 1-1-1-1 at the time) loses the whole think. The harness's realistic-latency baseline is 15-15 vs `br`. The pro paired results do not stamp the latency model they used.

The hard question is §(3) of the verdict: the memory feed in a matchmaking match. RUNBOOK §0 forbids it; `live-armed` is designed "behind two explicit locks" and held; the G3 plan calls it "the user's". Until that is decided, the primary live design has no legal path to the ladder, and the fallback (screen) has had no calibration work since October 18. This is the critical path and it is not on anyone's board.

## 3. What is good (keep exactly as is)

- **Engine exactness discipline:** Python spec + C++ port digest-equal every tick, `tests/fast` sweep across 91 purchase orders per tower, goldens regenerated only in their own commit (H4), `semantics-v1` pointer, strict pool with `PoolError` on any Python tick (ROADMAP Phase C, `docs/simulator/CONFORMANCE.md`). This is the asset of the project.
- **Trace verification tests** (`tests/trace_real/*`): tick-exact income timer over 17 rounds, 635-send eco ledger, bank cap at 5000, Heli FollowPlayer exact for 3812 frames. Real evidence, pinned.
- **The headless replay harvest** (`bloonsim/btv/harvest.py`, dylib calling the client's own list/download functions): 273 replays overnight, no clicks, dormant rule. The best single week of the project for the goal.
- **The D9 pro-position yardstick** (`tools/pro_positions.py`): 9547 positions, 28 s to 15 min to score, real human outcomes. It is the cheapest honest measurement in the repo and should become the iteration loop.
- **Paired harness** with identical draws, pair Elo and SPRT; versions stamped in every summary; decision logs replayable byte-equal on 0 and 8 workers.
- **`docs/AGENT_RULES.md`** compute discipline (one evaluation per wave, unit tests only). It was violated by the training wave (16-22 workers across three jobs, `stage3_value.md`) but it is the right rule.
- **The per-cell reading of `pro_paired_2026-11-01.md`** (income at round 14 to the dollar across seeds; the two cells at pro-median income win 6 of 8, the eight cells at $250-320 win 0 of 32). That is the correct kind of diagnosis; the conclusion drawn from it (another eco key) is the wrong kind of fix.
- **The pro spot book** as a data product (closer to held-out pro placements than the hand book on both quantiles).

## 4. What is bad

1. **`br` as the champion gate.** It shaped champion 0 (hand-tuned to survive `br`) and now shapes the pro arm (eco keys to out-eco `br`). It should be a smoke test, as `AGENT_RULES` §4 itself hints by naming "real human recordings" as the later yardstick.
2. **Lines as the pro-knowledge carrier.** One-member medoids with recorded cash gates, evaluated by a 128-fork adversary search for 46 minutes, shipped on weight = result weight. Reverse: openings of 4-6 purchases (which is what the data support) plus per-round profiles.
3. **Per-map, per-side loadouts from 2-7 players.** The side-1 0-12 is this decision. Reverse to the pooled row until n >= 10 per map.
4. **The vulnerability finder's cash bound and reaction catalogue are tuned for `br`, and the finders' calibration against pro play (D9 precision/recall) has not been fed back.** Each eco key is a workaround; `eco.target` will be the fourth. The debt: a bot that ecos because a key says so, and defends because a finder says so, with the two never reconciled by a pro statistic.
5. **Verdict RNG fragility accepted by default.** A hold that flips 75-83 % under RNG redraw is not a verdict. "No death to a rush the sim judged held" (UNBEATABLE §1, the planned stop rule for online play) cannot be enforced with 1 sample.
6. **Rules drift.** Assault evaluated for two weeks while the target was Arena; ClassicRules in the private session; Default and BoostsOnly pooled in the data; Economy powers unmodelled; boss rooms admitted. The target mode must be written down once (ruleset, powers, map pool at ZOMG+) and every table filtered to it.
7. **Latency modelling not stamped.** After the 2026-10-22 finding, every summary should print `latency_ticks` / `rush_latency_ticks`; the pro runs print jitter only.
8. **The training wave was premature** and its residue is still "open" on the roadmap.
9. **Memory visibility as the harness default** (`EvalConfig.visibility = "memory"`, opponent cash exact) presumes the dylib runs in the live match. If the live-armed answer is no, two weeks of results are on the wrong visibility.

## 5. What is wasting time

- **Training stack maintenance:** D3/D4/D11/D12 items, `train-*` docs (six), `exploiters.json` stats, the league/mixture/distil code paths. Null results, stopped, still carried.
- **Attribution runs:** run B started twice and stopped (7 h at 4 workers planned); the A run took 13212 s; the 2026-10-31 Arena rerun ran 2 h to confirm a 0-0-40 that the first batch already showed. At 0.012-0.027 games/s an 80-game paired run is 1-4 hours of the whole machine, and most have ended "SPRT undecided".
- **`prolines evaluate` on 339 lines** (2762 s) with the finders off, producing a 310-row table that says every line is broken at 4-9 checkpoints, twice (`_rate`, `_spots`, `_floor` versions).
- **Planner line search** (B10): park/the_rift lines never feasible since 2026-10-19; the checkpoint reserve off by default; the slow stored-lines gate still a test.
- **UI work:** FEATURE_QUEUE §1 and §3 (cursor overlay, corner table, replay viewer in the simulator UI, three commits on `ui-overlay`). Display only; no bearing on the goal.
- **The screen-driven Battles TV auto-recorder** (seven `btv-*` branches, 209 tests) superseded four days later by the headless harvest. Sunk; stop maintaining the "fallback route".
- **Documentation volume:** every branch appends 10-40 lines of status prose to ROADMAP and DESIGN (B9 alone has ten dated status paragraphs); results files replicate the harness's full output. The reading cost for a new agent is a day; the writing cost per branch is an hour; the information per line is low. The audit doc (`ROADMAP_AUDIT_2026-10-21.md`) exists because the ROADMAP had become unreadable.
- **Hygiene H8** (rename test folders): low priority and correctly left; delete the item.
- **The 100k ticks/s target** was argued over across C4/C9/G1(b) and then re-decided; closed, fine, but the paragraphs remain.

## 6. Missing

1. **A ladder model.** Nothing describes the Battle Arena: medallion entry cost and reward per arena, rank points, the opponent-strength distribution at ZOMG+ (Battles TV gives player names and rooms; ranks are null for every record), match length, how many matches an hour, what a loss streak costs. "Rank 1" has no numeric target (win rate x matches per day x medallion delta).
2. **The target mode written down once** (ruleset, power choice, map pool, lottery slot) and enforced in the harness, the dataset filters and the live loop.
3. **Lobby and session automation:** loadout pick from the table, map skip, power choice (Arena/Default lets pros pick DualEcoBoost; the bot is restricted to the three boosts by design), queueing, result detection, stop rules, reconnect.
4. **An account-risk policy and the live-armed decision** (dylib in matchmaking: yes/no; which account).
5. **Pro-calibrated defence:** lives-lost-by-round and rush-rate-by-round from the 285 matches as the finders' tolerance and prior, replacing the hand `leak_tolerance` table and the `lenient` 4x bound's role as "always affordable".
6. **Human reaction in the kill finder's robust test** (B8 recorded reaction delays, named as "the missing input" in `PRO_YARDSTICK` §9 and still absent), without which the bot will send rushes humans hold.
7. **Farm economy in the target** (`income` excludes farms; pros farm; the bot's deaths at rounds 19-32 are cash deaths).
8. **Late-game play** (rounds 25-35: fidelity 0-15/43 at 30+; the A-book run lost 7 games at round 32).
9. **A real-frame calibration set** (five screenshots from a Training match: still the owner's) so the screen fallback exists at all.

## 7. Recommended plan changes

None of these requires breaking an owner constraint (no launch without a go; play from pro recordings; local markdown; 8 cores; exact engine). Items 1 and 4 need the owner's decisions (section 8), not a constraint change.

1. **`docs/ROADMAP.md` Phase E, new item E10 "First online Arena matches (owner go)":** done when the bot has played 10 recorded Arena matches on an account the owner designates, every loss replayed in the sim and classified (perception / actuation / verdict / strategy). Promote to the top of the roadmap. Reorder Phase E: E4 (armed Training run) -> E5 (private match, both sides) -> E10. Status for E1/E4/E5: "blocked on the owner since 2026-10-22; the next session date is …".
2. **`docs/ROADMAP.md` Decisions log: add the live-armed decision as a row** ("recorder armed in matchmaking: yes/no; account: …") and, if no, **retire the memory feed as primary** (E8 -> "offline validation tool") and promote E1/E0/E3 (screen) back to the critical path. Until the row exists, every live-path item is "undecidable".
3. **`docs/AGENT_RULES.md` §4 and `docs/decision/DESIGN.md` "Design of record": demote `br` to a smoke test.** Replace the champion gate with: (a) the D9 pro-position score (`tools/pro_positions.py score`, 1000 positions) on kill-robust precision, vulnerability recall and placement/upgrade agreement with the recorded loadout; (b) the round-14 and round-20 scorecard against `proline` (survival, income within one send of the pro p50); (c) from E10 on, the live record. `br` runs once per wave at most as a regression check.
4. **`docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md` §3 "lines": retire the line abstraction as the carrier** (status: "lines = openings of K=6 purchases, no `min_cash`, no eco windows; everything after the opening comes from the profile of item 5"). Keep the game-length gate (`--min-rounds 10`) as proposed in §8, and add a ruleset filter and a boss-room exclusion for everything economic.
5. **`PRO_DATA_TO_DEFAULTS` new §3b "Pro profiles per round":** generalise `docs/decision/ECO_INCOME_TARGET_2026-11-01.md` from one field to a per-round table with n: income p25/p50/p75, tower value, farm count, lives (pros' lives by round = the leak tolerance), first-rush round and rush size by round (= the vulnerability prior), the modal eco send. Promote `dec-eco-target` to "the profile tracker" rather than a fourth eco key; the arbiter tracks the profile's income and tower-value floors, and the finders' tolerance and lattice prior read the profile's lives and rush rates. Owner-constraint check: all of it comes from pro recordings.
6. **`PRO_DATA_TO_DEFAULTS` §1A loadout table:** set `min_n` to 10 for a per-map row, raise `split_min_n` so no per-side split exists today, default to the pooled row (Farm + Dartling + Glue). Status: "per-map rows are reports until n >= 10".
7. **`docs/decision/DESIGN.md` "Verdicts robust to what the opponent controls":** make `rng_samples = 5` the default compute preset (the G1(c) decision), and stamp the sample count and the latency model in every harness summary. Mark B8 "recorded reaction delays in the robust test" as the one open finder item and give it a branch before any eco work.
8. **`docs/ROADMAP.md` Phase D:** set D3, D4, D11, D12 to "retired 2026-11-01 (null results; no training before a live record exists; code kept)"; move the `train-*` docs under `docs/training/archive/`. Set B2 and B10 to "retired: the profile tracker replaces the reserve and the searched line; the opening book replaces the stored lines". Delete H8.
9. **`docs/backlog/FEATURE_QUEUE.md`:** §1 and §3 live overlays -> "defer until E10"; §2 -> close (memory visibility settled); §4 -> done (fit done, 4.0 kept); §5 -> done with the pro book; add "§7 Lobby and session automation" and "§8 Ladder model" as the two open requests that matter.
10. **Documentation diet (ROADMAP "How to use this file"):** one status line per item ("state, date, commit, link to the result file"); history moves to `docs/archive/ROADMAP_HISTORY.md`; results files keep the header, the overall line, the per-map table and the Reading, never the full exploitability dump or 300-row tables; DESIGN frozen except for the design-of-record section.
11. **Compute (`AGENT_RULES` §1):** cap at one 40-game paired run per week; every other measurement is the D9 score (minutes) or a planted position. Delete the attribution-run clause.
12. **New doc `docs/strategy/LADDER_2026-11.md`:** the arena tiers, entry/reward, matchmaking, opponent distribution (Battles TV names and rooms), target win rate and matches/day for "rank 1", and the per-match checklist the live loop must execute. Half a day of reading the client's data files and the Battles TV listings; it defines the goal numerically for the first time.

**Priority order for the next four weeks on 8 cores**

- Week 1 (owner-gated, in parallel with agents): the owner's E4 screenshots and armed Training run, the live-armed decision, the E5 private match. Agents: items 4 (gate, ruleset filter, boss exclusion), 6 (loadout fallback), 7 (vote default, latency stamp), 12 (ladder doc). No evaluation run. Reason: nothing downstream is interpretable until the mode, the data filters and the live path are settled.
- Week 2: item 5 (profiles) and B8 (recorded reaction delays in the robust test), iterated on the D9 score; one `proline` 40-game run at the end. Reason: this replaces the eco-key series with the one pro statistic that has support, and fixes the finder bias that causes it.
- Week 3: lobby and session automation, the online guard (what the bot does on a disconnect, on a loss, on an unknown screen), a dry run of a full match on the private account with the bot acting. Reason: E10 cannot happen without it.
- Week 4: E10, ten matches at the lowest arena the owner allows, every loss replayed. Then the plan is rewritten from real losses rather than from `br`.

## 8. Questions for the owner

1. May the recorder dylib stay armed in a matchmaking Arena match (RUNBOOK §0 forbids it; ban risk stated)? If not, the live path must be screen-based and the plan changes materially.
2. Which account plays online, and is it one you can afford to lose?
3. What ruleset and power choice does the target ladder use at ZOMG+ (Default with free powers, or BoostsOnly)? May the bot pick Economy/Sabotage powers if the ladder allows them?
4. Should boss-arena matches (boss rounds the sim does not model) be excluded from the economy data and lines?
5. What is "rank 1" numerically: which arena, what win rate, how many matches per day, what medallion budget for losses?
6. When are the E4 (Training) and E5 (private) sessions? They have blocked the live path since 2026-10-22.
7. Does "play from pro recordings, no training on the hand-built base" permit behaviour cloning of pro decisions from the 285 replays as a policy prior? It is not training on the hand-built base.
8. Do you accept retiring `br` as the champion gate in favour of the pro-position score and `proline`, and moving the ROADMAP status history to an archive file?
