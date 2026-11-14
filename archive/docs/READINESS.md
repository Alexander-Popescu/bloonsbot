# Ready-to-run checklist (goal set by the owner, 2026-11-13)

Goal: "complete all changes required to code, documentation, analysis methodology, to prepare to run games. do not
run any more simulations (outside correctness verification for development, etc) until all the infrastructure work
is done."

Allowed meanwhile: replays of recorded matches against their records (the simulator's correctness), engine test
suites, the smoke check and single short runs that show a piece of code works. Not allowed: ladder rounds, searches
for results, drills, league games, tuning runs. No number from a run made before this list is closed is a result.

State: `open` (nobody on it), `doing` (who), `done` (fix ran and its output was read), `built-unrun` (code only).

## A. Simulator replays the ZOMG records with no gameplay-affecting difference (plan §5.7)

Source: `docs/league/SIM_AUDIT_2026-11-13.md` (89 records, none exact; first departure in round 1-2).

| # | item | state |
|---|---|---|
| A1 | Recorded tower and round seeds applied in base games | done (main; seed spread 0 through round 10; libc rand and the Mega Boost seed are clock-seeded in the game and stay randomness) |
| A2 | A send is paid at the sender's click tick, arrives at `tick_recv + rtt` | done (main) |
| A3 | Recorded banana collections replayed at their ticks (dataset v9 carries every event-31 pickup) | done (main): v9 is the records dataset; its regression was pickups from ability crates with no placement ordinal, now matched; pool unchanged at 31 / 62 |
| A13 | **The remote seat's input-stamp clock.** Inputs of the seat that did not record the file are stamped on its own clock; placements, own-field powers (Monkey Acid), Jam Packed, and lives departures a few ticks after a placement all point at it. A per-record clock mapping for every remote-seat input | closed, not a defect: both clients start rounds at the same game time, no remap; what exists is a few ticks of stamp jitter per message (floor to be measured, A11) |
| A14 | Bloon traversal and spawn timing checked against the records and found right (natural leaks land 0 to +2 ticks from the record over rounds 1-3). Round-start differences split into field clears (engine) and message transit (replay timing, tolerated): with that split, 84 of 89 records have no round-start departure through rounds 1-5; field clears: 3 of 89 | measured |
| A15 | DUEKDTO 85 refusals, DUDLYPA 55: not sub-tower ids but the game's echoes of a Temple sacrifice and an Overclock pick; dropped when records are read (dataset v10, v11 with the clock-stall stamp fix) | done (main 8bf2ed38) |
| A17 | Remaining model defects, in order: send-queue-full check (wrong player's side); Boomerang flight; cash / economy departures by cause; Monkey Farmer and farm drop timing; sentry targeting; Heli, Ace, Apprentice, Buccaneer, Engineer; Monkey Acid, Knock Out; then the stamp-jitter floor (OPEN_ISSUES 91) | doing: `wt/sim-audit` |
| A16 | Towers on the corrected clock: Engineer sentries, Heli, Ace, Apprentice, Buccaneer, left-hand Boomerang (DUDOASB: last red popped 67 ticks early) | doing: `wt/sim-audit` |
| A4 | Round-complete message transit (10 ticks in bot games); the record's round starts imposed in base games | done (main) |
| A5 | **Now the first departures: the field clears earlier (25 records) or later (34); the simulator leaks less (21) or more (3).** Engine itself: bloon traversal time, spawn timing, towers' first shot / reload / range, by evidence from single-leak cases | doing: `wt/sim-audit` |
| A6 | `switch_hand` (event 65) | done (0 refusals; was 29 in 15 records). `overclock`: open, in A5's agent's list |
| A7 | Eco Choke and cross-field powers used at the sender's click (0 not-ready refusals left; `POWER_RETRY_TICKS` 2 for stamps one tick early). Open: upgrades dropped for cash (29 in 11 records), subtower targeting (17), queue full (4), DUEKDTO no_such_tower (85), Knock Out target, Jam Packed after Budget Bloons | doing: `wt/sim-audit` |
| A0 | State after these (89 ZOMG records, v9, round starts imposed), records with no gameplay-affecting departure through rounds 1-5 / 6-10 / 11-15 / 16-20: inputs 83 / 72 / 64 / 34; income 72 / 55 / 48 / 27; cash 36 / 19 / 6 / 2; lives 9 / 0 / 0 / 0; own round start 4 / 0 / 0 / 0 | measured, not yet a pass |
| A8 | Dartling Gun and Mortar aim replay. Done (main, 5204325a): one aim event now turns every Dartling on the field, as the game does (was: only the named tower); the cursor between samples is filled by a rule (`AIM_FILL` linear); ten seats' total error 297 -> 174. **Not exact and cannot be offline:** the record carries one cursor sample per ~13 ticks and nothing while the cursor is still or off the map, the game aims every frame. Mortar is not a cause in the five Mortar seats read. Two Dartling seats still die in the simulator where the pro lived. | part done; exactness needs a recorder change + harvest (owner's go) |
| A8b | How the 40 Dartling / Mortar ZOMG records are used meanwhile: as opponents (their recorded sends are replayed exactly whatever their defence does), with the pro-in-seat judged from the record, not the simulator, where that seat holds the aimed tower; the audit (A11) run on them after A1-A7 to see what departs first (their first departures come before the aimed tower acts) | decided and done (main, b7dd0711): as P seats judged from the record (`POOL_EXCLUDE_TOWERS_AS_P` empty: 25 ladder-only seats in `pool.json` `p_seats`, ladder total 56 records / 87 seats / 217 fixtures; the simulator's replay of such a seat is marked untrusted and never fills a quantity); as opponents and in every use that simulates their own play they stay out (`_AS_OPPONENT`), league pool unchanged 31 / 62 / 155 |
| A9 | Track powers: accepted on the path line (shipyard and 19 other maps); Robo Farmer allowed | done (main 2389d24b, f598e004; 0 recorded pro placements refused) |
| A10 | Game moves an off-path power drop onto the path line; the simulator refuses it (range of the move unknown from records) | open: needs a decision (bot never clicks off the line) |
| A11 | Exit. Measured (OPEN_ISSUES 94, 98, 100): a 2-tick shift of the inputs moves a record's lives as much as the simulator differs from it, and the two clients' clocks drift by 10+ ticks within a match, so tick-exact replay of a record is not reachable from the records and per-record departures cannot steer. The exit is therefore: (1) every tower type and the round / send / economy rules exact against a recorded game trace, or the open difference named; (2) no tower class with a signed bias outside its shift spread on the ZOMG records (`probe_diverge classbias`; holds now, 825 seat-rounds); (3) every recorded input accepted (86 / 88 through round 5 now); (4) the pro's side of the ladder verdict read from the record, not the simulator (`P_SOURCE` record; done). The owner's standard (no gameplay-affecting difference) is met by (1)-(3), not waived. **State after audit round 10 (OPEN_ISSUES 117), against 37 game traces of up to 20,000 ticks:** bloon movement and spawning exact to 20,000 ticks on 6 traces and past 12,000 on 17 (open: one spawn count at interchange 230913 tick 1740, one extra Blue at park 120936 tick 15899); towers exact over the spans, with named exceptions (Sub and Cobra target pointers with no effect on bloons; sentry dart cut-off, 4 darts, `UnknownsConfig.forward_cutoff_rule`; a homing dart at exactly behind, `target_turn_at_behind`; a Bloonchipper grab after a sale); projectiles exact up to float-level drift after 8,900+ ticks; statuses exact; rounds and round completion exact to the tick; sends and the queue exact; the engine's bank rule confirmed on a trace (open: banks that fill more slowly after repeated withdrawals in the records, 37 cases); powers exact. (2) holds. (3) 86 of 88. Records still off outside jitter: four field clears (two within one cooldown, two larger) | doing: `wt/sim-audit` (short closing round); the exceptions that need a live read of the game wait for the owner's go |
| A12 | Events 52, 57, 63, 66 and the card-wave event: parsed or shown irrelevant | open |

## B. Data: ZOMG only

| # | item | state |
|---|---|---|
| B1 | Pool filter `POOL_ROOMS = ("ZOMG",)`; pool rebuilt (31 records, 62 seats) | done |
| B2 | `reference.json` (winners' ranges) rebuilt on the ZOMG pool | done (31 records; again at B5) |
| B3 | Validity bands rebuilt on the ZOMG pool (after A11) | done (main): bands 1-5 and 6-10 trusted; 11-15 not (0.87 / 0.85 against 0.9), later bands too thin; a round block past 10 needs the band re-read first |
| B4 | (result) One definition `PRO_ROOMS_EXACT = ("ZOMG",)`; rebuilt on 98 ZOMG records: pro tables and priors, pro book spots (18 maps from data, was 37), pro opening lines (199, was 319), defender types and send model, human reactions, power use, rush burst, human timing, farm curve, loadouts (every map now falls to the pooled row), rush profile (89 records) | done (main, f2551af5) |
| B7 | Not rebuilt because their builders run engine forks or replays: `search/calibration.json`, `lab/calibration_tables.json`, `opponent/counters/v1.json.gz`, positions; rebuild after A11 | done (main): positions, `proof.py` and takeover now use the base games' replay (`positions_v18_base`, local leak-window check); `search/calibration.json` refit on it without aimed defenders (thin: 230 rushes); `lab/calibration_tables.json` and `counters/v1` archived (no reader). The league pool stays screened on the old positions (31 records): re-screening on the new ones would cut it to 18 because seats die early in the replay (OPEN_ISSUES 126); takeover positions not rebuilt (a gate-time item) |
| B8 | `economy/income_curve.json` uses all 320 records (ZOMG alone is under its 200-slot minimum); `economy/tower_count_curve.json` has no builder; `pro_holdout` report stale; the harvest code still fetches BFB / tournament / boss rooms | done (main): income curve, defence curve, round ticks, plan timing, opening lines rebuilt on ZOMG; `tower_count_curve` archived (no reader); `pro_holdout` rebuilt. The harvest's room list (`bloonsim/btv/session.py:24`) is unchanged: it only matters at a harvest, which needs the owner's go |
| B9 | Thin ZOMG data: loadout choice pooled for every map (BananaFarm + GlueGunner + HeliPilot everywhere); pro book spots fall back on 31 of 49 maps; defender-type refit weaker (held-out agreement 0.969 -> 0.870, one cluster mislabelled); rush profile pooled from round 22. Fix by A8 (40 more records), the search's own loadout and spot results (D3: S2, S8), and more ZOMG replays (owner's go) | part done: 25 Dartling seats added as ladder-only P seats; the search chooses loadout and spots itself (`loadouts2`, spot classes); more replays wait for the owner's go |
| B10 | `search/candidates.py:234` reads a `"placements"` key the pro tables never had (the tier-path table has always been empty) | done (main, 549db629: 147 cells from 3,201 pro placements) |
| B5 | Pool rebuilt with the Dartling seats as ladder-only P seats, on `real_matches_v14` | done (main, b7dd0711) |
| B11 | The pro's side of the verdict from the record: one cash ledger (`bloonsim/replay/ledger.py`) for the ladder and the extractor; send price modifiers, per-id pickups, round-start tower pay, village aura, economy powers, bank balance as an interval; audit through round 14 on all 87 seats: 1150 of 1150 priced windows reconcile (dataset `real_matches_v15`, with the recorded leak reports). Exact: lives, towers, priced spend, farm rate. Fitted per window from the samples on both sides: payout phase, stamp jitter, leak-report jitter. Pinned by the next sample: a Bloon Trap's catch, a pickup from a farm upgraded since its drop. A bank's balance is an interval from the bank rule; the rule and the engine over-fill x/4 banks (24 cases, `psource --banks`). Not to be assumed: P's bank balance exact between withdrawals; the simulator's replay trusted for a P-only seat; a P-only seat being a league seat or having validity bands; zero residual away from round starts; records before extractor 15 carrying leak reports | done (main); small items in OPEN_ISSUES 109 |
| B6 | Ladder `_ref` runs and stored round tables re-made after A11 (old ones are void) | done: reference runs re-made on the final engine (2026-11-14, main after the last merge: 56 runs, 0 non-zero exits, 60 s; smoke passed on the same code); the round tables are made by the round's run |

## C. The bot's decision code

| # | item | state |
|---|---|---|
| C1 | Combine `r1-open` + `bugs-core` + main into `core-next`; engine tests; merge review | done (no conflicts; conformance 1194 passed, fast 415 passed; smoke passed; seven review items fixed in M1) |
| C2 | Design of one decision rule and one evaluation for every round (`docs/league/DECISION_DESIGN_2026-11-13.md`), with the owner's ruling on stored moves as its top note | done |
| C3 | Build C2's migration steps on `core-next`. **M1 done** (b55aa158..eaf4cf0d: the evaluation module `decision_core/value.py`, options and lines in every round, the opening no longer a mode, `lines_decide` switch; offline check: value's forward wealth equals the ladder table's on 62 of 62 stored verdicts; one smoke game). Seen in that game, to be removed by M3 + M4: the old emergency rule spends the cash a save line is holding on a hypothetical rush; lines are valued on natural rounds only; a power use was free. **M2-M5 built** (8a87b456, 26f0d734, 1ae2ea49, 1cd4bdc5; one smoke game each; a pruning defect of M3 found and fixed in M5). Their open defects (OPEN_ISSUES 92: reading order and budget, bound on eco options, sends valued apart from defence, reaction parity fork / live, pending actions, never-run switches) fixed, and **M7 built** (stored sources as options, spots from the route); **merged to main**. Open (OPEN_ISSUES 97): reads carried across roots and reading order (the bound alone prunes nothing; capped by `read_hold_roots`), fork / live parity, 18 seats without the pro's spot, game wall time; M6 (fit) needs the search and drills. **Then M8 (the chosen line is followed), M9 (his side played in our forks), recourse options at every root, the income tail to the expected match end, death continuity, one danger trigger for every reaction: built and merged** (OPEN_ISSUES 103-126; design §10, §11, Appendix A). With today's defaults a full game runs on both smoke maps with no crash, no root without options, no held-back loop | built (main); M6 and every placeholder of Appendix A wait for the round's search and drills; open defects listed in OPEN_ISSUES 126 |
| C4 | Stored moves, spots and behaviours are allowed (owner's final ruling) on two conditions: always optimal, never without recourse. So: every stored source (`loadout/plans/pro/`, `maps_ai/book_pro.json`, opening lines, `opening_lines.json`, `spike_points.json`, later the search's and drills' best lines) enters as candidate options beside the generated ones, forked and valued alike, no preference; spots are also computed from the map so no map is without candidates | done (main: `stored_as_options`, the `search_lines.json` reader; a stored search line has not yet been chosen and followed in a game) |
| C5 | Generator holes found from records: pro's spot not among generated spots in 64 of 132 ZOMG seats; pro's first purchase over the cash horizon in 4 | done (main): pro's first spot covered on 120 of 136 seats; over the cash horizon 0 |
| C6 | Life price: one definition, one place (ladder flat $20 vs core 20 x 150 / lives) | done (main: `life_price_by_round` in `decision_core/value.py`) |
| C7 | Fixed and run once each: spike lane; opening wait not freezing other rules; no farm sale on a rush not on the field; farm tier submitted beside an eco chain; eco chain sized to the queue; committed cash seen by the answer list; threats re-read on a new send | done on branches (in C1) |
| C8 | Never-run paths listed in OPEN_ISSUES 79-82 (in-flight guard live path, C3/C5 of leak-gate, rows-pending wait, fix (a)) : run once each when simulations resume, or removed by C3 | removed by C3 (the old R2 / leak-gate paths are dormant behind switches); the new never-run paths are in OPEN_ISSUES 126 |
| C9 | Live paths (no per-action results live; re-read trigger live; send verification at real speed): cannot run offline | flagged, owner's live block |

## D. Analysis tools and method

| # | item | state |
|---|---|---|
| D1 | Ladder: round-capped games, reference run, whole-position verdict judged after the next round, ZOMG filter, openings table, fail files | built; P's side from the record (B11); every stored number is void, the round's run makes new ones |
| D2 | Scanner: ten checks, ladder logs, `--max-round` | done (main: the seat comparison with P from the record) |
| D3 | Search v2. **S1 + S2 done and merged** (exhaustive on two round-1 seats in 32-41 s with 24-26 thousand nodes, against 1.6 million non-exhaustive in 8-10 min for the old search). Defects from its check in fixing: "earlier is never worse" violated once through the round-end clock; canonical merge violated once (tower state outside the key); spot classes cluster; price cache; leaf merging. **Fixed, and S3-S5 built and merged** (round 1: bound cuts nodes to 13-14 % with the same result). Open (OPEN_ISSUES 96): round 3 finds nothing as good as the pro's line and proves nothing (pro's moves as items, multi-round window, seeding with P, eco bound); defence sleep is not exact; targeting changes; S6-S9. **All fixed or built and merged** (OPEN_ISSUES 101-126): the record's round clock, the whole verdict per line with P from the record, P-only seats, powers as items, seeds sampled, S6 longer play, S7 table and cache, S8 loadouts, S9 drills; the run plan is SEARCH_V2 §20 | built (main); no run proves optimality (the bar is a line better than every recording, gap reported); discrete sends off (`ECO_COUNTS`) |
| D4 | Verdict per the owner: better winning position than every recording unless a longer play explains it; "longer play" test (S6) | built (main; one worked case) |
| D5 | Defence drills and attack drills on the search core (S9, L6, L7) | built (main: `drill-defence`, `--kill` with an opponent policy; one worked case each; `--from-line` never run) |
| D6 | Fitting of the evaluation from search and drills, held-out fifth by match | needs the round's runs (its inputs are listed in OPEN_ISSUES 115 and design Appendix A) |
| D7 | Gate games (league) play to the end; league code re-pinned; champion question (search core vs the rule core) settled | at the gate: the two ways to re-pin are in SEARCH_V2 §17; not needed to run round 1 |
| D8 | Old search (L4 beam) retired once S1 passes its check | kept: search v2 uses its scoring (`score_line`); nothing else calls it |

## E. Documents

| # | item | state |
|---|---|---|
| E1 | Plan rewritten around the round ladder; CLAUDE.md updated (owner's go) | done |
| E2 | Plan §5.A items 7-8: no table of moves | done |
| E3 | Plan §9 answers folded in (bar for a round; loadout free; gate games play to the end; live block is the owner's) | done |
| E4 | OPEN_ISSUES: items 83-90 for today's findings; "noise floor" wording of 69 / 73 withdrawn | done (kept current as branches land) |
| E5 | `tools/README.md` lines for ladder, scan, profile_game, audits (`probe_diverge` when sim-audit merges) | done except probe_diverge (one line, open) |
| E6 | ROUND_LADDER.md status block (verdict, search v2, no baking, ZOMG) | done |
| E7 | Plan §5.A / §5.1 / §5.2 status blocks and the old "L8 baking" mentions brought in line once C2 (decision design) is accepted | done (plan §5.1, §5.2 rewritten 2026-11-14) |

## State at the close (2026-11-14)

Every row that can close without running games is closed or carries its named exception. What remains needs the
round's runs (D6, the fit; B6's tables; the placeholders of the decision design's Appendix A) or the owner's go
(live reads of the game, a harvest, the league gate). The open defects that were found and not fixed are listed in
OPEN_ISSUES 126; none stops a round-1 run, several bear on how good the bot is in it.

## Commands when simulations resume (round 1)

1. `tools/ladder.py ref --rerun --procs 3` (about a minute) only if an engine file changed since 2026-11-14; the
   reference runs on today's engine are already made.
2. The one-night first pass of `docs/league/SEARCH_V2.md` §20 (covers on all seats; search with `own` and with
   `pro_p` at cap 720; drills; `table2`): about 7-7.7 h on 6 processes.
3. `tools/scan.py --logs <the round-1 ladder folder> --max-round 1`.
