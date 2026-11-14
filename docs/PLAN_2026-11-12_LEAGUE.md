# Plan: the round ladder (perfect one round at a time; the league is the last gate)

This is the current plan. The file keeps its name because `CLAUDE.md` and other docs point at it. `PLAN.md` §2
stays as the statement of the goal and the doctrine. Design and briefs: `docs/league/ROUND_LADDER.md`. Bugs:
`docs/league/OPEN_ISSUES.md`.

**What changed and why (rewritten 2026-11-13).**
1. Before: a league of whole games judged every change, and work went topic by topic (economy, defence, attack).
2. That did not scale: 90+ paired games to learn a version was level, while a bad early game caused the later death.
3. Now: the bot is made perfect one round at a time from round 1, against the pro in the same seat, by search and
   drills; the league only checks a finished block of rounds.

Marks: **[M]** measured, **[E]** estimate, **[TBD]** a number still to be set.

---

## 1. The owner's instructions (binding; the quotes are the owner's words)

1. "just start from early game and perfectly optimize it, then when it plays perfectly, start tuning behavior past
   those rounds. this should be the new plan central idea. perfect rounds one at a time with extremely detailed
   forking for each, based on pro behavior."
2. "each round should: compare existing defence, eco, farms, etc to pro opponent, and then simulate rushes to train
   the bot how to defend from that state, as well as train the bot on how to rush from that state and send attacks
   that will kill opponent if possible. each round runs tons and tons of forks perfecting the behavior and then once
   everything has been run through you can move to the next round. The learned behaviors for each round are then
   baked into the decision core of the bot."
3. "behavior cant ONLY be hardcoded, it must generate optimal decisions but still be reactive to any situation and
   still remain optimal."
4. "some lives lost is ok for more farm upgrades, but yeah make sure you beat all pros in the same situation." The
   bot is compared with the pro who sat in the same seat receiving the same sends.
5. "only use zomg arena from now on." Pool, reference, drills and stored tables use ZOMG-room matches only (§5.3).
6. Minor placement offsets are ignored: no offset handling in search or drills (§5.A item 10).
7. "any time you hit an issue like this you need to immediately fix it ... always immediately fix issues." A fix is
   started in the same turn a bug is found; nothing is reported as known and open without an owner of the fix.
8. On the old loop: "why not run just one with super in depth behavior scanning and fix all the issues, only when
   you cant find issues do you run the larger league"; "you need a better system this is not scalable". The
   five-step scan-first loop (§5.0) was accepted as "good enough" and now serves the ladder.
9. Still in force: everything offline until the owner says otherwise (a real match and the replay harvest both open
   the game and both need the owner's go); opponents and reference only from pro replays; the plan ends with a
   perfectly optimal bot that wins the Battle Arena ladder; Fable agents analyse, plan and orchestrate, Opus agents
   implement; minimal testing (smoke only, engine checks when engine files change).
10. The simulator standard: "randomness and fp errors are fine, but actual gameplay affecting differences are
    not." (§5.7; the entry condition of every round block.)

---

## 2. The idea

The **round ladder** is the plan. For round k, starting at k = 1: put the bot's position beside the pro's in the
same seat; find the best play of the round by an offline search with no time limit; drill every rush that could
come and every attack the bot could send from that position; bake what was learned into the decision core as
first-in-queue candidates and fitted prices, never as a script; test it on positions held out of the drills. Only
when round k passes its exit numbers does work start on round k+1. Rounds 1..k-1 must not move. The **league** (§3)
plays whole games against pro seats and is run only when a block of rounds is finished (after 5, 10, 15, 20): it is
the last gate, not the judge of each change.

---

## 3. The league: the last gate of each block

What it still does: (a) the gate after each finished block of rounds (§7); (b) the champion / challenger
bookkeeping: `game_data/league/champion.json` names the version that would play live; a block's version becomes
champion only by winning the gate. A version with open scanner findings (§5.0) is never queued, and versions are
never queued one behind another: the newest replaces the older ones. Only the coordinator runs it (§8).

### 3.1 Opponent pool (`game_data/league/pool/`): ZOMG-room pro replays only

No invented opponent decides anything. Two words: an **opponent** is who the bot plays; a **challenger** is a new
version of the bot. The pool is the records that pass `paths.POOL_ROOMS = ("ZOMG",)` and the pool's other filters
(fidelity, `POOL_EXCLUDE_TOWERS`): 31 records, 62 seats today (§5.3).

| kind | what it is | what it measures |
|---|---|---|
| pro seat, reacting | one player's recorded economy, build and sends on the recorded map and side, plus a defence that reacts to his own field at a delay and budget fitted on recorded rushes. Winners' seats count double; losers' seats stay in. | Wins and losses. A kill counts only in round bands where this seat reproduced its own recorded match (validity), and only when repeated against the same seat at its strongest. |
| pro seat, as recorded | the same inputs with no reaction (`players/pro.py`); his lives cannot end the game. | Survival, lives lost, income. Never a win. This is also the ladder's fixture (`<seat>~s`). |
| pro positions | a recorded position, the bot in one seat, the other seat's recorded inputs. | Seat takeover: does the bot do at least as well as the pro from the same spot. |

Never opponents and never in a verdict: the idle player, the hand scripts, the archived rusher and exploiters,
earlier versions of the bot, humans met live (kept as positions for reproducing a loss). Why a recorded seat is not
enough for wins: it defends against the human it played, not against us (a ZOMG winner with $511 of defence died in
round 5 to Blue eco sends the real player would have answered). The reacting seat is itself checked: every recorded
match is replayed pro against pro with one seat reacting, and bands where it does not end as the real player ended
are used for survival only. Design: `docs/league/DESIGN_OPPONENT.md`. Trusted bands today: rounds 1-5 only
(OPEN_ISSUES 75), measured on the pool before the ZOMG filter.

### 3.2 Runs, cheapest first

| run | what | used for |
|---|---|---|
| position | from a recorded pro position, 1-3 rounds, compared with the pro (seat takeover) | first filter |
| fast game | a full game on a reduced fork budget, counted in forks so it replays exactly from its seed | second filter |
| full game | a full game at the live fork budget | the gate itself |

A version must not lose on positions to reach fast games, and must win on fast games to reach full games.

### 3.3 The gate's verdict

1. Every game is paired with a champion game: same map, side, seed, opponent. The verdict is a sequential test on
   the pairs (`eval/stats.py`: SPRT, Wilson intervals, Elo), stopped as soon as it is settled, with a cap.
2. Scored: wins against reacting seats in trusted bands (a kill confirmed against the strongest reaction, otherwise
   half); survival games as a gate (survives less, or keeps fewer lives and less income than the champion on the
   same fixtures: dropped); seat takeover (loses ground: dropped before any full game).
3. The pro scorecard (§4.2) is printed for every version. A line outside the winners' range is a finding for the
   ladder; lives lost alone never blocks (instruction 4): the whole-position verdict of §5.A item 2 decides.
4. Winning decides, matching does not: a version that copies the winners' curves and loses is not better.
5. Games are cut at the end of the block's last trusted round where the simulator is not trusted beyond it (§7).

### 3.4 Compute

One laptop. A ladder run or search uses at most 6 processes; the league gate uses the free cores and runs alone;
nothing runs during a live match (the live bot uses every core).

### 3.5 What is recorded per game (`game_data/league/games/`)

One row per game: versions, map, side, seed, opponent, result, round, both sides' lives / cash / income per round,
every action, held-back and refused decisions, and each decision's forecast. A full decision log for losses; every
ladder game keeps its decision log.

---

## 4. Seeing how the bot plays

Two things are read. For the round in work: the ladder's `TABLE_r<K>.md` and its `fail/` files (§5.1). For a
gate: `tools/league.py report` -> `game_data/league/REPORT.md`.

### 4.1 The league report (at a gate)

Strength over time; results by map, side and opponent kind; how it loses (drained, rushed, natural round, starved,
idle, failed attack); seat takeover by round band; forecast honesty (predicted against real deaths and kills);
action health (held back, refused, sells and re-buys); sim against live (the ledger `docs/RESULTS.md` beside the
league's prediction: if the league says better and live says worse twice running, the next work is the pool).

### 4.2 The pro scorecard: the bot beside the winners

Reference: the winning seats of the pool, per round, as p25 / p50 / p75, by map where a map has enough matches and
by loadout family (`tools/league.py reference` -> `reference.json`; follows the pool after a rebuild, so it is
ZOMG-only). The ladder table prints the same lines per round beside the pro in the seat.

| area | lines, per round |
|---|---|
| economy | income; cash earned; eco-send spend and the income it bought; cash unspent; the round eco sending stops |
| farms | tick of the first farm; farm count; tier sum; payback time; banks; farm sales and re-buys; bananas collected |
| defence | defence spend and board value; towers against upgrades per tower; tower types and paths for the same loadout and map; lives lost per round; spend before a rush lands against after |
| attack | rushes by round, family and size relative to income; boost use; lives taken per dollar; share that kill |
| play | at recorded positions: is the bot's move the same kind as the winner's, and where it differs, which did better when both are played out |

Disagreement with the winner is fine when the played-out result is better and a defect when it is worse. Live
matches stay the final verdict, need the owner's go, and are read by the same tools.

---

## 5. The round loop

### 5.A The ladder: what is done for round k (the spine of the plan)

Words: **seat** = one recorded pro, the bot's opponent in a fixture. **P** = the pro whose chair the bot takes
(the other player of that match), who received the same sends. **T(r)** = the tick round r starts in a run.

1. **One round at a time, from round 1.** Round k is worked on only when rounds 1..k-1 have passed their exit
   numbers (item 9). Ladder games are the survival fixtures `<seat>~s`, played through round k+1 and stopped at
   T(k+2).
2. **(a) Position against the pro in the seat.** Printed per seat and round: lives, income, cash, liquid (cash +
   sell value), farm rate, farms, defence value, beside P (from the reference run of the same match with both seats
   as recorded, and from the record) and beside the winners' range for the map. The verdict on round k is read
   **after the bot has played round k+1 itself**, at T(k+2), for the bot and for P alike. It is a whole-position
   verdict, with `W = FW + LIFE_PRICE(k) x lives` (FW = forward wealth: liquid + income and farm payouts to a near
   and a far horizon, clock-corrected; ROUND_LADDER §2.2, ROUND1_READING §4a):
   - V1: fail when `W_bot < W_P - W_EPS` at both horizons;
   - V2: fail when the bot is behind on lives **and** on FW (never behind on both), even if V1 passes;
   - V3: fail when the bot is dead where P lived.
   The frozen hold (the position left alone against round k+1's recorded sends) is a reported column only, with its
   natural / sent split. Also reported, not a fail: the best recorded pro on the same map with the same opening
   class; any line outside the winners' range. A seat where the reference run disagrees with the record beyond the
   fidelity tolerances (`sim_off`) or has no reference run is left out of the count and listed. A reported gap is
   explained in writing or fixed before the round is called perfect.
3. **(b) The per-round search, no time limit: the reference.** For each seat and round, from the bot's own
   start-of-round position, an offline search forks every option inside the round (every placement at the pros'
   spots and the coverage spots, every upgrade, every eco send and its timing, every farm move, sells, free moves,
   P's own recorded actions as candidates and as one forced line, the bot's own line as a forced line) with the
   opponent doing what he did, and keeps the best end position by the verdict of item 2. Where the real-time bot's
   choice is worse than the search's or P's, that decision is a defect: the scanner (§5.0) names its class, the
   search says what the right move was, P shows what a human did. The output says whether the search was
   exhaustive; when it was not, its best is a lower bound.
4. **Order.** Fix the worst gap of round k; re-run round k on all seats (minutes); `ladder.py diff` shows rounds
   1..k-1 did not move; when round k passes item 9, go to k+1. The league (§3) runs only as the last gate of a
   block.
5. **Lives can be traded for economy** (instruction 4). Lives alone never fail a round. Where the bot has fewer
   lives than P it must be ahead on economy by more than those lives are worth. One price of a life by round,
   fitted and named (`LIFE_PRICE_BY_ROUND` in the ladder = `life_price_by_round` in the core, so the bot is judged
   by the price it plays by): fitted first from the search (pairs of final lines that differ in lives), then from
   the defence drills (dollars of the cheapest holding defence per life saved), with the records as a cross-check.
   Until fitted it is the core's $20 (scaled), marked "unfitted", and counts are shown beside the price at which
   they flip. The scanner is run on rounds 1..k only.
6. **Three parts per round, all run before the next round is started** (instruction 2):
   - (a) **Position**: items 2-3.
   - (b) **Defence drills.** From the bot's end-of-round-k positions, every rush that could come: each rush or send
     stream a pool pro sent in round k+1, moved onto this position, and every send the opponent's cash, income and
     farm sales at that point can pay for. For each, a search finds the cheapest defence that holds, bought before
     the rush is visible and bought in reaction; none holding is a position defect of part (a). The real-time bot
     plays the same drill and is scored: ok / missed / overpaid / late. A rush he could not pay for is "stress":
     reported, never a defect, never stored.
   - (c) **Attack drills.** From the same positions, a search over the bot's own sends (boosts and powers, every
     funding tier) finds whether the opponent can be killed and the cheapest send that does it. A send is a kill
     only when he dies under the reacting seat and under its strongest form; dead under his recorded inputs only is
     listed and never stored. The real-time bot is scored: ok / kill missed / failed send. Kills are trusted only in
     the round bands validity trusts.
   Tons of forks per round are intended: offline, per seat.
7. **(e) What is learned goes into the bot; moves and behaviours may be stored, on two conditions** (the owner,
   2026-11-13, his final word on this after "the new method shouldnt be a table ... learn optimal strategies per
   round but its still reactive": "actually you can store moves and behaviors. conditions are 1 you are always
   playing optimally and 2 the bot can react to anything in realtime, there are no surprises where it has no
   recourse").
   - **Condition 1, always optimal.** A stored move or behaviour (an opening line, a spot, an answer to a rush
     class, a killing send) is one the per-round search or the drills found best for a described situation. It is
     used only where the live forks confirm it is still at least as good as the bot's own generated options; a
     stored move that the live position has made worse is not played.
   - **Condition 2, never without recourse.** Storing never replaces deciding: in every position, seen or not, the
     bot reads the real state, generates its own options, forks them beside any stored one in real time, and takes
     the better. No situation exists in which the only thing the bot can do is look something up and find nothing.
   What cannot be stored (everything unseen) is carried by what the round's work fits in the decision code:
   - **the evaluation**: how the bot values a position it reaches in a fork (what a life is worth by round, what
     income and farms are worth forward, how much defence a board needs against what the opponent can afford, when
     a send kills), fitted so that the live bot's choice agrees with the unlimited search;
   - **the generation of options**: the live bot lists its options from the real position (every affordable
     purchase, upgrade, sale, send, power, on the spots that matter); where the unlimited search or a pro found a
     move the live bot never generated, the generator is fixed so it does;
   - **the search itself**: where the best move was generated but not reached in the real-time fork budget, the
     order and depth of the live search are fixed.
8. **Reactive in every position** (instruction 3). The live decision is always made by forking the real position
   in front of the bot:
   - stored moves (the search's, the drills', and ZOMG pros' where the search confirms them) enter as candidates
     beside the generated ones; if a generated option beats a stored one, the stored one is wrong for that
     situation and is corrected; if a stored or pro move beats everything the bot generated, that shows a hole in
     the generation, the evaluation or the search, which is fixed as well;
   - the test of round k is on positions and rushes the stored material and the fitting never saw as well: one
     fifth of the matches (split by match) is held out, and the live bot must match the unlimited search there
     too. A gap between seen and held-out positions means the bot leans on memory where it has none, and the fix is
     in the evaluation, the generation or the search.
   Stored lists (`decision_core/opening_lines.json`, `spike_points.json`, the stored spot tables and opening lines)
   are allowed as candidate sources under these two conditions, built from ZOMG records and search results only.
9. **(f) Exit numbers of round k.** All measured at the live fork budget (the full tier) on the ZOMG pool.

   | # | criterion | number |
   |---|---|---|
   | X1 | counted seats passing the verdict of item 2 | [TBD]; starting rule: all, each exception explained and accepted in writing |
   | X2 | seats where the bot's round is no worse than the search reference (item 3) | [TBD] |
   | X3 | defence drills the live bot matches (no "missed", no "late"; "overpaid" not up) | [TBD] |
   | X4 | attack drills the live bot matches (no "kill missed" in trusted bands, no "failed send") | [TBD] |
   | X5 | held-out sets: defect rate above the drilled sets' by at most | [TBD]; starting value 5 points (`HOLDOUT_SLACK`), and no held-out "missed" where an affordable defence held |
   | X6 | seats of rounds 1..k-1 whose verdict or measure got worse (`ladder.py diff`) | 0 |
   | X7 | scanner classes above its noise on rounds 1..k | 0 |
   | X8 | stored lines (`search_lines.json`) on against off: seats worse on the verdict | 0 |

   Then k+1.
10. **Minor placement offsets are ignored** (instruction 6). Search and drills use the pros' recorded spots and the
    coverage spots as they are; spots a few pixels apart are one candidate; no search over small offsets and no
    jitter variants. A live-side jitter for human shape is a matter for the live block.

### 5.0 Scan first, league last (the working loop inside a round)

1. **The scanner (`tools/scan.py`)**: a program, not an agent, reads a game's decision log and reports every
   decision that breaks a named check, with the lives and cash it cost. Every defect class a reading finds becomes a
   check. Checks today: lives lost while the hold passed; cash idle while the hold fails; eco or farm spend while
   the expected leak is high; a passing row not bought (with the refusing rule); a sale whose purchase never
   landed; the same row chosen twice; a row bought that did not lower the forecast; a late forecast; an opening
   step taken while tiers were owed.
2. **Fix by class, verify in minutes**: Fable brief, Opus build; then the games that showed the class are re-run
   on the ladder and re-scanned: the class's count must fall and no other class rise.
3. **Every death becomes a position**: a game the bot loses adds a start point 1,000 ticks before the first life
   lost to the position set.
4. **The league runs only on a clean scan** (§3).
5. **Speed**: one slow game is profiled (`tools/profile_game.py`); what the profile shows is built as
   engine-neutral changes checked by identical decision records.

### 5.1 The tools and their state (2026-11-14, at the close of the preparation goal)

| tool | state |
|---|---|
| `tools/ladder.py` + `tools/ladder_lib/` | built: `one`, `run`, `ref`, `table`, `diff` (round-capped games, the whole-position verdict, ZOMG filter); `psource` (the pro's side of the verdict from the record, `P_SOURCE` "record"; cash reconciles on 1150 of 1150 seat-rounds through round 14); search v2 (`search2`, `search2-one`, `search2-covers`, `search2-show`, `table2`, `loadouts2`, `frontier-one`: `docs/league/SEARCH_V2.md`, the record's round clock, powers as items, seeds sampled; discrete sends built and off, `ECO_COUNTS`); drills (`drill-defence`, with `--kill`). The round's best lines are written to `search_lines.json`, which the decision core reads as stored options (no baking step: design §10, the chosen line is followed). The run plan for round 1 is SEARCH_V2 §20. Never run: drills from a searched line (`--from-line`). |
| `tools/scan.py` | built: ladder folders, `--max-round`, the seat comparison with P from the record. |
| `tools/profile_game.py` | built (profile of one game). |
| `tools/probe_diverge.py` | built: records against the simulator (`run`, `report`, `--shift`, `classbias`). |
| `tools/league.py` | built: `run`, `submit`, `status`, `report`, `reference`, `validity`, `pool`, takeover. The league still pins an old engine build; the two ways to re-pin at the gate are in SEARCH_V2 §17. |

Measured [M]: a round-1 ladder game takes about 11 s; a smoke game of the decision core takes about 280 s; the
one-night first pass of round 1 (covers, search with the bot's loadout and the pro's at cap 720, drills, table) is
about 7-7.7 h on 6 processes. Not measured [E]: later rounds, the loadout sweep (about 22 h for round 1).

### 5.2 Where round 1 stands (status block, replace when it changes)

**2026-11-14.** Round 1 has not been run on today's code. Every round-1 count made before 2026-11-13 (102 / 109 of
214 and later) is void: it was measured before the simulator, record and verdict fixes (`docs/league/READINESS.md`,
`docs/league/OPEN_ISSUES.md` items 84-126).

1. Ready: the pool (31 ZOMG records / 62 seats, plus 25 ladder-only seats judged from the record); the verdict
   with the pro's side from the record; the decision core on main (design M1-M5, M7-M9: lines with one value in
   every round, the chosen line followed, his side played in forks, recourse options at every root); search v2 and
   the drills; the run plan (SEARCH_V2 §20).
2. First step when simulations resume: the ladder's reference runs re-made on the final engine, then the one-night
   first pass of SEARCH_V2 §20.
3. Known and open going in (not blocking the run, listed in OPEN_ISSUES 126): the decision core's placeholders
   wait for the fit (design Appendix A; M6 needs the search's and drills' output); its reaction fires 0.1-2.3 s
   before a leak (the drills set its thresholds); a smoke game on baggage_claim is a loss in round 13; discrete
   sends are off in the search; the simulator's named exceptions (READINESS A11).

### 5.3 Data: ZOMG arena only

1. Only matches recorded in ZOMG-arena rooms (`paths.POOL_ROOMS = ("ZOMG",)`, exact room name; a record with no
   room is left out). BFB, BFB Club and tournament rooms are out.
2. Count today: **31 records, 62 seats** after the pool's other filters. Every result states the seat count.
3. **Open owner decision (§9.1):** 40 more ZOMG matches are excluded because a Dartling Gun or Mortar is in a
   loadout; whether to admit those where only the opponent holds it, or to harvest more (needs the owner's go).
4. Follows the pool after a rebuild, no code change: `reference.json` (winners' ranges) and validity (trusted
   bands). Both must be rebuilt and re-read on the ZOMG pool before any number from them is used.
5. Needs a code change and a data rebuild (they still select by `PRO_ROOM_WORDS`, every pro room):
   `bloonsim/trace/dataset_tables.py` (pro tables), `tools/build_dataset.py`, `loadout/loadouts.py` (loadouts and
   stored pro lines), `opponent/cash_model.py` (the cash model's priors), `rush/profiles.py` (rush tables), and the
   callers of `trace/propos.py` (pro positions, takeover set, the reacting seat's fit).
6. More replays: on the owner's go the headless harvester runs overnight; new ZOMG replays are checked for fidelity
   and added to the pool, the reference, the reaction fit and the drills' rush library. No invented rusher is added.

### 5.4 The tuner and the recalibrator: after the search and drills, not before

1. Parameter values come first from the per-round search and drills: the life price by round, the defence a
   position needs by round, when a send kills, the first round to attack, the reserve. They are written to the
   version's parameter file by the bake.
2. Every constant and ordering in the core stays a named parameter with an off value (`RuleCoreV2` fields read from
   `params["core"]`). A rule with no trustworthy price is allowed only in that form.
3. The **league tuner** (perturb a few numbers around the champion, race them on positions and fast games) is a
   later refinement: run at a gate, on a block that already passed the ladder, never as the way a round is fixed. A
   number the tuner keeps pushing to an extreme is a finding: the rule is wrong in shape.
4. The **recalibrator** (the table that turns a simulated outcome into a probability, refitted on the bot's own
   games; the pro-fitted table calls a certain simulated death 2-15 %) is fitted per round block from ladder and
   drill games, where the true outcome is known, and checked on the held-out fold. It ships only if the ladder
   does not get worse.
5. Neither is known to be built today (not seen in the docs read for this rewrite).

### 5.5 The work list: every behaviour, by the round block where it is first exercised

Nothing of the old list is dropped; ids are unchanged. A behaviour found missing is added here. A line is done in
its block and must stay done in every later block. Source: **math** = exact arithmetic, built once; **winners** =
from the winning seats, as candidates and starting values; **sim** = decided by forking the current boards. State
is the old column (read at c1545251, mostly stale): **no / partly / yes / unchecked**; it is re-read per block from
the ladder table and the drills. The block column is this rewrite's assignment.

| block | id | behaviour | source | state |
|---|---|---|---|---|
| R1 | D1 | Loadout per map from the winners' results, within the towers the bot may use live. | winners | unchecked |
| R1 | D2 | An opening for every map and side; the pros' first two rounds are candidates, the choice is by fork. | winners + sim | partly (was a script; in build) |
| R1 | D3 | Tower spots from the winners' placements, correct on the mirrored side. | winners | partly |
| R1 | A1 | The opening never blocks economy while it waits; the first farm at the tick the forks say (was: "at the earliest tick the cash allows", see §10). | math + sim | partly |
| R1 | A7 | Bananas collected the moment they land. | math | unchecked |
| R1 | A10 | Farm spots: clustered, clear of the HUD, never a refused spot. | math | partly (OPEN_ISSUES 26, 27 closed) |
| R1 | B3 | Natural rounds never leak: simulated ahead and covered (later: camo, lead, regrow, ceramic, blimp rounds). | sim | no |
| R1 | B6 | Red Hot Spikes and Tower Boost used when they save more than their remaining uses are worth; spot and tick by fork. | sim + winners | partly |
| R1 | B10 | Never an answer we cannot pay for; an action that did not land is retried or replaced. | math | no |
| R1 | B13 | No answer the engine refuses is offered; a defence answer goes ahead of a queued eco chain. | math | no |
| R1 | E1 | The bot acts at full rate, most of all while lives fall. | - | no |
| R1 | E2 | Background simulations in the right order (answers before rushes when lives fall). | - | no |
| R1 | E3 | Answers read together were computed on the same board. | - | no |
| R1 | E4 | A failed simulation is retried. | - | no |
| R1 | E8 | The loss-study tools read the live core. | - | no (`match_reading.py` not) |
| R2-5 | A2 | Economy purchases ranked by payback; bought only if they pay back before the game is likely to end (length as a distribution; a farm priced to the tick its sale is forced). | math + winners | partly |
| R2-5 | A3 | Farms, eco sends and keeping cash compared on one return figure. | math | no |
| R2-5 | A4 | Eco sends: best income per dollar unlocked, no queue stall, when to stop. | math + winners | partly |
| R2-5 | A8 | Farms as the reserve: sell to defend a rush that is on the field (not a hypothetical one), never the top bank; rebuy after. | sim | partly |
| R2-5 | A9 | How much cash to hold back by round. | winners + sim | no |
| R2-5 | B1 | The simulated "us" in every forecast plays by the live bot's real limits and speed. | math | no |
| R2-5 | B2 | Lives priced by round in every comparison; the death floor stays the hard limit. | sim + winners | no (in build as `life_price_by_round`) |
| R2-5 | B4 | The cheapest answer that works: upgrade against tower, path, spot, by simulated result per dollar. | sim + winners | partly |
| R2-5 | B5 | Targeting changes, abilities, ability sell-rebuy when they are the best answer. | sim | partly |
| R2-5 | B7 | A rush appearing on our field triggers an immediate re-simulation; two answers in a row possible. | math | no |
| R2-5 | B8 | What he can send includes his bank and farm sales; his habits learned in the match. | math + sim | no |
| R2-5 | B11 | A forecast in which we die reads as a death; the survive table refitted on the bot's own rows. | sim | no |
| R2-5 | B12 | The emergency may sell a farm just placed when that is the only answer that survives. | sim | no |
| R2-5 | C1 | Send a rush when the share of his plausible reactions in which he dies, with its cost and his forced spend, is worth more than the cash. | sim | no (attack drills price `min_attack_round` first) |
| R2-5 | C2 | Rush shapes by round from the winners' rushes that killed; every size considered. | winners + sim | partly |
| R2-5 | C3 | Boost order: bait unboosted, wait out his boost, then boost and send. | winners + sim | partly |
| R2-5 | C5 | Finishing: when he is low, the cheapest send that takes the rest goes at once. | sim | no |
| R2-5 | C7 | Send timing not predictable from game to game. | math | no |
| R2-5 | E5 | Forecast probabilities fitted on this bot's own games, read with the right key. | - | no |
| R6-10 | A6 | Sell-and-rebuy at an upgrade when the arithmetic favours it. | math | shown only when forced (OPEN_ISSUES 20, 21) |
| R6-10 | C4 | Farm-sale all-in when it kills and failing it does not lose the game. | sim | partly |
| R6-10 | C6 | Pressure sends that cost him more than us, where the simulator shows the forced spend; never fixed rounds. | sim | partly (fixed rounds 8 / 13 / 18 / 20 / 23) |
| R11-15 | A5 | The bank line: when to bank, withdraw, go to the top tier. | math + winners | no |
| R16-20 and after | B9 | Late game: stall tower, blimp answers, the long blimp crossing simulated to its end. | sim + winners | unchecked |
| R16-20 and after | E6 | The send table's late-round cells rebuilt (corrupt from round 26). | - | no |
| live block | E7 | Sends that fail verification live. | - | fixed offline (OPEN_ISSUES 32); the rest needs a real client |

### 5.6 What is not in the loop

No neural network and no learning from scratch: one laptop cannot pay for it. A small learned value is a later
challenger, admitted through the same ladder and gate. No new decision architecture: every change is a change to
the table stack.

### 5.7 The simulator standard (the entry condition of every round block)

The owner, 2026-11-13: "randomness and fp errors are fine, but actual gameplay affecting differences are not."

1. A Battles replay is an input recording of a deterministic game. So every departure of the simulator from a
   recorded ZOMG match has a cause, and each is put in one of two classes:
   - **(A) randomness / floating point**: tolerated, within a tolerance measured from data (not chosen);
   - **(B) gameplay-affecting**: an action refused or accepted wrongly, an input missing or mistimed, a wrong rule,
     price, effect, round end, income or collection. A (B) departure is a bug, fixed at once (§8 item 5).
2. **A round block is opened only when no (B) departure remains in it on the ZOMG records.** A percentage of
   agreement is not a pass.
3. The audit in progress writes `docs/league/SIM_AUDIT_2026-11-13.md`: the first departure per record, its class,
   and the briefs for the fixes. (Not yet in the repo when this section was written.) §7's "blocks it" column is
   the list known before the audit; the audit replaces it.
4. Correction of an earlier framing (OPEN_ISSUES 69, 73): the survive / die agreement of the simulator with the
   records, about 0.97 / 0.94 / 0.86 in rounds 6-10 / 11-15 / 16-20, is a **measurement**, not a noise floor. The
   seats behind the missing share each have a first departure, to be classed (A) or (B) like any other; the
   decision "stop the ceiling work here" is withdrawn.

---

## 6. Testing, cut to the minimum

1. **Smoke check, the only required check for a change:** `tools/smoke.py` (imports; one short headless game to its
   end; the live loop's replay mode starts).
2. **Engine checks** (`tests/conformance`, `tests/fast`) only when a file under `engine/`, `cpp/`, `fast/` or
   `match/` changed.
3. The rest of `tests/` is frozen: not extended, not required to pass. A test that blocks an accepted change is
   removed with it.
4. The identical-decision-records gate (`tools/prune_gate.py`) applies only to a pure file move and to the speed
   changes of §5.0 item 5.
5. A crash in a ladder or league game is a bug: fixed at once (§8).

---

## 7. Milestones, keyed to the ladder

Each ends with the exit numbers of §5.A item 9 read from the table, not with a document. **Entry condition of
every block (§5.7): no gameplay-affecting (B) departure of the simulator from the ZOMG records remains in the
block's rounds** (`docs/league/SIM_AUDIT_2026-11-13.md`); an agreement percentage is not a pass. Separately, kills
against the reacting seat count only in bands where that seat ends as the real player ended (§3.1).

| step | what | simulator work known to block it (OPEN_ISSUES; superseded by the audit) | done when |
|---|---|---|---|
| R1 | Round 1 perfect: position, search over all seats (L5), drills (L6, L7), the best lines stored and followed (`search_lines.json`; no baking step). | None open that stops the run (2026-11-14: engine fixes merged, tables rebuilt ZOMG-only; defects found and not fixed are in OPEN_ISSUES 126). First commands: READINESS, "Commands when simulations resume". | X1-X8 of round 1 |
| R2-5 | Rounds 2, 3, 4, 5, one at a time. The block where the simulator agreed best with the records so far. | Send timing in bot games (61, 69: the bot's own sends are not lagged). | X1-X8 of each round |
| G5 | League gate on rounds 1-5 (games cut after round 5 or played out, §9.6). | The reacting seat's band 1-5 re-measured on the ZOMG pool. | the block's version beats the champion; scan clean |
| R6-10, G10 | Rounds 6-10, then the gate. | 75: in 6-10 the reacting seat survives two of ten recorded deaths (trust hangs on one seat); 72 / 73: Knock Out has no effect on a Monkey Ace; early deaths in the band not read. | as above |
| R11-15, G15 | Rounds 11-15, then the gate. | 71 / 72: the simulator itself survives 7 of 19 recorded deaths (death agreement about 0.65; defence over-popping grouped rushes suspected, unverified); 75: reacting seat over-defends (7 of 16); 37: bank withdrawals are inferred, large bank-sale errors remain; 36: withdrawal timing against the engine's interest rule. | as above |
| R16-20, G20 | Rounds 16-20, then the gate. | 30 / 73: measured survive agreement 0.86, each missing seat's first departure to be classed; 63: simulated fields clear 130-420 ticks before the record's, cause not traced; 65 / 72: lives lost with cash matching (Village + Heli seats); 56: crate income lag; 25, 39. | as above |
| R21+ | Rounds 21 and later in blocks of five by the same rule (§9.7). | E6 (send table from round 26); 69: card-wave event not parsed. | as above |
| Live | On the owner's go only: the champion plays a set of real matches; each entered in `docs/RESULTS.md`; its positions kept; sim against live compared. | Live-only items: 31 (spots under the power buttons), 32 (send verification at real speed), 61 (send lag live), HUD zones for unmet widgets. | the report's sim-against-live line has both columns |

Already done under the old steps: M0 and M1 (the league tool, pool, validity, reference, takeover, report, scanner;
champion `search-a6eecfb`). Old M2 (tuner, recalibrator) moved to §5.4; old M3 / M3b / M4 (lists A, B, C, D) are
§5.5 by round; old M5 is "Live".

### 7.1 When the plan is finished

"Optimal" cannot be proved against humans; it is pinned to what can be read:

1. Every round up to the last round the pool reaches has passed X1-X8, and every block its gate; no (B) departure
   of the simulator from the ZOMG records is open (§5.7).
2. Every line of §5.5 reads "yes".
3. In every round the bot beats the pro in the same seat on the whole position (§5.A item 2) in every counted seat,
   or the exception is explained and accepted in writing.
4. Held-out positions and rushes are matched as well as drilled ones.
5. The champion wins a clear majority against reacting winners' seats, kills confirmed, no map below half.
6. Live, on the owner's go: a sustained winning record in the highest arena the account can enter, with no repeated
   loss cause. Climbing is repeating the ladder on a pool of more, and higher, replays.

---

## 8. Rules of work under this plan

The binding rules are in the repo root `CLAUDE.md`. Where §8.1 lists a line of it that no longer matches, `CLAUDE.md`
holds until the owner approves the change.

1. **Offline until the owner says otherwise.** A real match and the replay harvest both open the game and both
   wait for the owner's go.
2. **Who does what.**

   | work | model |
   |---|---|
   | Coordination; choosing the round and the gap to fix; running the league gate; merging | Fable (the coordinator) |
   | Reading the ladder table, fail files, scanner and search output; designing the fix; the brief; reading the diff; saying whether a round passed | Fable agent |
   | Building to a brief: ladder tool parts, a behaviour of §5.5 once designed, engine fixes, wiring, bulk reads that return facts | Opus agent |

   A Fable agent that owns a piece of work may start Opus agents for it, never another Fable agent. Opus agents
   start no agents; one that meets a design decision stops and hands it back.
3. **Agents may measure their own fix on the ladder.** An agent may run ladder rounds (`ladder.py run / one / table
   / diff`) and searches (`ladder.py search`) on the round and seats its brief names, as the measurement of its
   fix. Bounds: one run at a time, at most 6 processes. Agents do not run the league, whole games beyond the
   ladder's cap, or anything that opens the game.
4. **The league is run only by the coordinator, as a gate**, on a version with a clean scan.
5. **Bugs are fixed at once** (instruction 7). The finder starts the fix in the same turn if it is inside its brief
   and worktree; otherwise it hands it back at once and the coordinator starts the fix in that turn. Every row of
   `docs/league/OPEN_ISSUES.md` names the owner of its fix. An issue closes only when the fix has run and its
   output was read. No step is built on while a bug blocking it is open.
6. **Checks.** §6. No new tests.
7. **Standing rules.** ZOMG pro replays only as opponents and reference; no invented opponent and no bot-against-bot
   game in a gate verdict (drills train and score, §5.A item 7); no new decision architecture; a proxy term is a
   rule in disguise, and a rule is allowed only as a named parameter that can be tuned or switched off; every live
   match into `docs/RESULTS.md`; a missing behaviour is added to §5.5; unused features are archived, not deleted;
   input only through the dylib ring; no manual-aim towers live; command shapes as `CLAUDE.md` lists them.

### 8.1 `CLAUDE.md` lines that no longer match this plan (for the owner to approve; not edited)

| # | line today | proposed wording |
|---|---|---|
| 1 | "The plan is `docs/PLAN_2026-11-12_LEAGUE.md` (the league: every change is judged by simulated games against pro replays; the work list is its §5.5)" | "The plan is `docs/PLAN_2026-11-12_LEAGUE.md` (the round ladder: the bot is made perfect one round at a time against the ZOMG pro in the same seat, by search and drills; the league is the last gate of each block of rounds; the work list is its §5.5)" |
| 2 | "Agents run no games and judge no change. A code change is handed to the league (`tools/league.py submit`) as a challenger; it is accepted when the league promotes it. The league runs in the background on the free cores and is the only thing that plays games." | "An agent may run ladder rounds and searches (`tools/ladder.py`) on the round and seats its brief names, as the measurement of its own fix: one run at a time, at most 6 processes. A change is accepted for a round when the round's exit numbers hold (plan §5.A item 9) and earlier rounds did not move. The league is run only by the coordinator, as the gate after a block of rounds, on a version with a clean scan." |
| 3 | "League opponents and reference numbers come only from the pro replays (winners' seats weighted). No invented, scripted or tuned opponent, and no bot-against-bot game, counts toward a verdict." | "Opponents and reference numbers come only from ZOMG-arena pro replays. On the ladder the bot is compared with the pro who sat in the same seat. Drills (recorded rushes moved onto the bot's position, and sends the opponent can pay for) train and score the bot and decide when a round is done; a league gate verdict uses pro seats only (winners' seats weighted). No bot-against-bot game counts anywhere." |
| 4 | "Bugs are corrected as they come up. Hand nothing back with a known defect open inside the brief; list every defect, doubt and never-run path you know of." | add: "A fix is started in the same turn a bug is found; every open issue names the owner of its fix." |
| 5 | "Where no trustworthy price exists, a rule is allowed only as a named parameter the league can tune or switch off." | "... a named parameter the ladder or the league can tune or switch off." |
| 6 | "a test that blocks a change the league promotes is removed with the change" | "a test that blocks a change the ladder accepts is removed with the change" |

---

## 9. Open questions for the owner

**Answered 2026-11-13 (these answers govern; the questions below are kept for the record):**
1. The Dartling Gun / Mortar matches: the simulator is fixed so those towers replay accurately, then the matches are
   added. A match is never left out for a simulator shortfall.
2. The bar for a round: the bot is in a better winning position than every recording, unless the recording shows a
   longer play (a later defence or rush) that explains the gap.
3. The search: a better search algorithm (`docs/league/SEARCH_V2.md`: proves its answer or states the gap), not an
   accepted lower bound.
4. Loadout: the bot uses whatever loadout it chooses.
5. The base version: "table core / table stack" in this document only names the bot's current decision code; the
   method is the one of §5.A items 7-8 (no table of moves), designed in `docs/league/DECISION_DESIGN_2026-11-13.md`.
6. Gate games are played to the end.
7. The live block is the owner testing the work; it is not a step of this plan's sequence.
8. `CLAUDE.md` was updated on the owner's go.
Also: nothing runs (ladder, search for results, drills, league) until `docs/league/READINESS.md` is closed.

1. **The 40 excluded ZOMG matches.** Admit those where only the opponent holds a Dartling Gun or Mortar (the bot
   never has to play one; the opponent's replayed aim pops less than the real game, OPEN_ISSUES 59), or harvest more
   ZOMG replays (opens the game), or both? With 31 records the held-out fifth is about 6 matches.
2. **The exit numbers X1-X5.** Is "every counted seat, exceptions accepted in writing" the bar for X1, or a share?
3. **Search that is not exhaustive.** At 1.6 million lines in 9-10 minutes a seat-round the search is a lower bound.
   Accept "the bot is no worse than the best line found" as the reference, or spend more time per seat-round?
4. **Loadout.** The bot plays its own best loadout for the map, P played his. Is "beat the pro in the same seat"
   judged in the bot's loadout, or in P's (the pro-loadout mode, L3), or both?
5. **The base version.** The league champion is the search core (`search-a6eecfb`); the ladder works on the table
   stack (`enact-fix` line), as `CLAUDE.md` says. Confirm the table stack stays the base even though it has not yet
   beaten the champion in the league.
6. **The gate's games.** At the gate after round 5, are games cut at the end of round 5, or played to the end with
   only rounds 1-5 trusted?
7. **Rounds after 20 and the live block.** Does the live block wait for rounds 21+, or come after the round-20 gate?
8. **The `CLAUDE.md` changes of §8.1.**

---

## 10. Old section -> new section

§1 (five decisions) cut; §2 -> §2; §3, §3.1-3.5 -> same numbers; §4, §4.1, §4.2 -> same; §5.A, §5.0, §5.5, §5.6 ->
same (5.A items 1-8 keep their numbers; 9-10 are new; §5.7 the simulator standard is new); old §5.1 tuner and §5.2 recalibrator -> §5.4; old §5.3 more
replays -> §5.3; old §5.4 agents -> §8; §6 -> §6; §7 steps M0-M5 -> §7 (R1, R2-5, G5, ..., Live); §7.1 -> §7.1; §8 -> §8.
A1's wording changed: "first farm at the earliest tick" is now "at the tick the forks say" (the opening is chosen
by fork, instruction 3; the records' median winner does not farm first in round 1).
