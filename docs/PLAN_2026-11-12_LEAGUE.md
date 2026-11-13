# Plan 2026-11-12: the league, an automated improvement loop on one laptop

This is the current plan. It replaces `PLAN_2026-11-07_PRUNE_AND_TABLES.md` (finished: the prune and the table
stack are built) and the proof / test rules of `PLAN.md` §4 and §8. `PLAN.md` §2 stays as the statement of the
goal. The reasons are in `REPORT_2026-11-12_STATE_AND_BLOCKERS.md`.

Owner's direction, 2026-11-12: engineer an automated training / improvement system on one laptop; spend time only
on changing code and running improvement simulations; no rigorous test suites as long as the bot works; be able
to see at any time how the bot behaves and whether it is getting better on the real maps.

Numbers marked (estimate) are not measured; step M0 measures them.

---

## 1. The five open decisions, answered for the goal

| # | question | answer |
|---|---|---|
| 1 | Allow a long strength run before a default-core change? | Yes, and more: the "one 10-minute burst" model is retired. Strength is measured by a league that runs continuously in the background on the cores the agents are not using. Nobody waits for it. |
| 2 | Revive the archived evaluation harness? | Yes. It becomes the league: its statistics, paired seeds and the pro-replay opponent come back from `archive/eval_harness/`, pointed at the table player. Its invented opponents (best-response rusher, exploiters, scripts) stay archived: the pool is pro replays only (§3.1). |
| 3 | Do the doctrine's absolutes become prices plus declared rules? | Yes, and one step further: every constant and ordering in the core becomes a named parameter, and the league, not an opinion, sets its value. The doctrine supplies the starting values. |
| 4 | The uncommitted spike-timing diff? | Keep it, seeded from the player's seed so games replay. It is human-likeness for the account, not strategy. Done in M0. |
| 5 | Which core plays the next live match? | The league champion. No live match until the league has one. The first league run plays table core V2 (with the three action-rate defects fixed) and the search core on the same pro-replay games; the one that does better is champion 0. |

---

## 2. The idea in plain words

A **league** is a folder of opponents and a program that plays the bot against them, all day, in the simulator, on
the game's real maps. It keeps one **champion** (the version that plays live). Anything new, whether a changed
number or changed code, is a **challenger**. A challenger plays the same games as the champion (same maps, sides,
seeds, opponents); when the results say with enough confidence that it is better, it becomes the champion; when
they say it is not, it is dropped. Both verdicts come as early as the results allow, so a bad idea costs minutes.

Three things feed challengers into the league, none of them needing the owner:

1. **The tuner.** A program that changes the core's numbers and submits the variants. Runs without any Claude
   session.
2. **The recalibrator.** Every league game records what the bot predicted and what then happened. The table that
   turns a simulated outcome into a probability is refitted from the bot's own games against the pro seats (today
   it describes how pros fare, not how this bot fares). Also needs no session.
3. **Agents.** The league report names the commonest way the champion loses. An agent changes code to fix that one
   thing in a worktree; the worktree is submitted as a challenger.

The league is also the test suite. "The bot works" means: it imports, starts, and finishes one headless game.
Everything beyond that is judged by league results.

---

## 3. The league

### 3.1 Opponent pool (`game_data/league/pool/`): pro replays only

Owner, 2026-11-12: the opponents must be good and must behave like real players; everything comes from what wins
in the pro replays; the high arenas are the behaviour to match, played optimally. So no invented opponent decides
anything. (Two words used in this file: an **opponent** is who the bot plays against; a **challenger** is a new
version of the bot.)

Source: the 285 replays from ZOMG (98), BFB Club (92), BFB (86) and tournament rooms, both players' full inputs,
the result known. The dataset has no player rank, so "good" is defined by the room and the result.

| kind | what it is | what it measures |
|---|---|---|
| pro seat, reacting (the opponent for win and loss) | one player's recorded economy, build and sends on the recorded map and side, plus a defence that reacts to what is on his own field: at a delay and budget fitted on the recorded rushes, he brings forward his own recorded defence purchases until a simulated reading of his field holds. Winners' seats count double; losers' seats stay in because a losing ZOMG-room player is still a strong opponent and his rushes are real. | Wins and losses. A kill counts only in round bands where this seat reproduced its own recorded match, and only after it is repeated against the same seat at its fastest and most committed. |
| pro seat, as recorded (survival and economy) | the same inputs replayed with no reaction (`players/pro.py`); his lives cannot end the game. | Whether we survive his real sends to his last input, the lives we lose, and our income against the winners' range. Never a win. |
| pro positions | a recorded position (both boards rebuilt by `trace/propos.replay_record`, high-fidelity positions only); the bot takes one seat, the other seat plays its recorded inputs. Both seats, winners' and losers'. | Whether the bot does at least as well as the pro did from the same spot (§3.3). |

Not opponents, and never part of a verdict:

- The idle player, the hand scripts in `players/opponents/`, the archived best-response rusher and the archived
  exploiters: invented behaviour. They leave the league. The harness code that pairs games and computes the
  statistics is what comes back from the archive, not its opponents.
- Earlier versions of the bot: a challenger is already compared with the champion on the same games; bot-against-bot
  games teach bot habits.
- Humans met live (Ceramic rooms so far): kept as positions for reproducing a live loss, shown in the report as
  their own line, not counted.

Why two kinds (found in the first league game, 2026-11-12): a seat that only replays its inputs defends against
the human it really played, not against us. A ZOMG-room winner holding $511 of defence died in round 5 to the bot's
Blue eco sends, which the real player would have answered within seconds. Counting that as a win would tune the bot
to rush opponents who cannot react.

The opponent itself is checked on real data before any win is trusted: every recorded match is replayed with one
seat reacting and the other as recorded (pro against pro, no bot), and the reacting seat must end where the real
player ended (survive what he survived, die where he died, similar lives and spend), by round band. Bands and seats
that fail are used for survival games only. Design: `docs/league/DESIGN_OPPONENT.md`. More replays widen the pool,
the reaction fit and this check.

### 3.2 Three kinds of run, cheapest first

| run | what | cost (estimate) | used for |
|---|---|---|---|
| position | start from a recorded pro position with the bot in one seat and the other seat's recorded inputs, play 1-3 rounds, compare lives, economy and board with what the pro did (seat takeover, §3.3). | seconds | first filter for every challenger |
| fast game | a full game with the labs on a reduced fork budget, fixed and counted in forks so the result does not depend on how busy the machine is. | 1-2 minutes on 2 cores | tuning; first verdict on code changes |
| full game | a full game at the live fork budget. | 5-10 minutes on 4 cores | promotion to champion only |

A challenger must not lose on positions to reach fast games, and must win on fast games to reach full games.
Fork budgets are counted, never timed, so a game replays exactly from its seed.

### 3.3 Verdicts

- Every challenger game is paired with a champion game: same map, side, seed, opponent.
- The verdict is a sequential test on the paired results (the archived `eval/stats.py` has SPRT, Wilson
  intervals, Elo). It stops as soon as "better" or "not better" is settled, with a cap on games.
- What is scored, all against the replays:
  1. **Wins against reacting pro seats**, the promotion criterion. A kill counts when the seat is trusted in that
     round band and the kill is confirmed against the strongest reaction; otherwise the game counts half.
     **Survival games** against recorded seats are a gate: a challenger that survives less, or keeps fewer lives
     and less income than the champion on the same fixtures, is dropped.
  2. **Seat takeover.** From a recorded position the bot plays the winner's seat against the loser's recorded
     inputs: it must not do worse than the winner did (lives, income, board value at the end of the window, and it
     must not die where he lived). From the loser's seat against the winner's inputs: does it survive what killed
     him. A challenger that loses ground here is dropped before any full game.
  3. **The pro scorecard** (§4.2): economy, farms, defence and play compared with the winners round by round.
     Reported for every version; a challenger may not be promoted while a scorecard line moves further outside the
     winners' range than the champion's.
- Winning decides, matching does not: the winners' numbers are the reference for what good play looks like, and a
  version that wins more while sitting inside or above their range is better. A version that copies their curves
  and loses is not.
- Promotion writes the champion's commit and parameter file to `game_data/league/champion.json`.

### 3.4 Compute on one laptop

- The league takes the cores that are free: all but four while agents are editing, all of them overnight, none
  during a live match (the live bot uses every core).
- One long-lived process, `tools/league.py run`, at low priority. It reads a queue folder and writes results;
  it never needs a prompt.
- Throughput decides everything else, so it is measured first (M0): games per hour for fast and full games, and
  how many fast-game pairs a typical verdict needs.

### 3.5 What is recorded per game (`game_data/league/games/`)

One compact row per game: versions, map, side, seed, opponent, result, round, both sides' lives / cash / income
per round, every action taken, held-back decisions, refused actions; and for each decision the bot's forecast
(probability of dying, the kill reading of any rush sent) so it can be checked against what happened. A full
decision log is kept only for losses.

---

## 4. Seeing how the bot plays and whether it is improving

`tools/league.py report` rewrites `game_data/league/REPORT.md` (and prints it). It is the only thing anyone needs
to read. It has two parts: results (§4.1) and the comparison with the pros (§4.2).

### 4.1 Results

1. **Strength over time.** The champion's rating and win rate against the fixed pool after each promotion, with
   the interval. This is the "is it improving" line.
2. **By map, side and opponent kind.** Win rate and round reached, so a weak map is visible.
3. **How it loses.** Every loss is labelled by a simple reader of the game row: drained (lives lost over several
   rounds while the forecast said safe), rushed (one send took most of the lives), natural round, starved (income
   below the pro median for N rounds), idle (large cash unspent at death), failed attack (cash spent on rushes
   that took no lives). The table shows the share of each, and the three commonest with example games.
4. **Seat takeover.** Share of pro positions where the bot did at least as well as the winner, by round band.
5. **Forecast honesty.** Predicted chance of dying against how often the bot died; predicted kill against real
   kills. A widening gap means the recalibrator or the self-model is off.
6. **Action health.** Share of decisions held back, refused actions, sells and re-buys per game.
7. **Sim against live.** The live ledger (`docs/RESULTS.md`: session, champion, map, result, round, loss label)
   beside the league's prediction for that champion. If the league says better and live says worse twice running,
   the replay opponents are not standing in for real ones, and the next work is the pool (more replays, the
   reacting seat), not the bot.

### 4.2 The pro scorecard: the bot beside the winners

Reference: the winning seats of the 285 replays, per round, as a range (25th to 75th percentile) and a median,
split by map where a map has enough matches and by loadout family. Built once by `tools/league.py reference` from
the dataset and rebuilt when replays are added. The bot's league games are measured the same way and each line is
shown as: bot value, winners' range, inside / below / above.

| area | lines, per round |
|---|---|
| economy | income; total cash earned; eco-send spend and the income it bought; cash sitting unspent; the round eco sending stops |
| farms | tick of the first farm; farm count; farm tier sum; payback time of each purchase; banks and their withdrawals; farm sales and re-buys; share of bananas collected and the delay to collect |
| defence | defence spend and board value; number of towers against upgrades per tower; tower types and paths against the winners' for the same loadout and map; lives lost per round; spend made before a rush lands against after |
| attack | rushes sent by round, family and size relative to income; boost use; lives taken per dollar sent; share of rushes that kill |
| play | at recorded positions: how often the bot's choice is the same kind of move the winner made (farm, upgrade, tower, send, hold), and, where it differs, whether the bot's move did better or worse than the winner's when both are played out in the simulator |

The last line is the measure of "optimal against the pros": disagreement is fine when the played-out result is
better, and is a defect when it is worse. The report lists the positions where the bot's move was clearly worse
than the winner's; those are the agents' work list beside the loss labels.

Live matches stay the final verdict and need the owner's go. Each one is read by the same loss reader and the
same scorecard as league games and added to the ledger; its positions are kept for reproducing a loss.

---

## 5. The improvement loop

### 5.A The central idea: perfect one round at a time, from round 1 (2026-11-13, the owner's instruction)

**ZOMG arena only (the owner, 2026-11-13).** From now on the pool, the pro in the seat, the winners' ranges, the
drills' rushes and every baked table use matches recorded in ZOMG-arena rooms only (`paths.POOL_ROOMS`). The BFB
and BFB Club rooms are out: the records carry the room but no player rank, and their openings did not look like
top play. Every result states the seat count after this filter.

This replaces "play whole games and read the deaths" as the order of work. A bad early game causes the later
death, so the early game is made perfect first and nothing later is tuned until it is.

1. **The ladder.** Work is on one round at a time, starting at round 1. Round k is worked on only when rounds
   1..k-1 are perfect. Games in this work stop at the end of round k (seconds to a minute each, and inside the
   rounds where the simulator agrees with the records).
2. **Perfect, measured against the pros.** For every pool fixture, at the end of round k the bot's position is put
   beside the recorded pro's who sat in that seat against the same opponent, and beside the winners' range for that
   map and round: lives, income, cash, farm value, defence value, and whether the position holds the opponent's
   recorded sends of round k+1. Round k is perfect when the bot is at least level with the winning pros on these in
   every fixture, or the difference is explained and accepted in writing.
3. **Extremely detailed forking per round.** For each fixture and round, an offline search with no time limit forks
   the bot's own start-of-round position over every option it has inside that round (every placement spot and
   upgrade it can afford, every eco send timing, every farm move, and the pro's own recorded actions of that round
   as candidates) and keeps the best end-of-round position. That is the reference the real-time bot is scored
   against: where the bot's choice is worse than the search's or the pro's, that decision is a defect, named by the
   scanner (§5.0) and fixed.
4. **Order.** Fix the worst gap of round k; re-run round k on all fixtures (minutes); check rounds 1..k-1 did not
   move; when round k is perfect, go to k+1. The long league (§3) runs only as the last gate when a block of
   rounds is perfect (after 5, 10, 15, 20).
5. The scanner of §5.0 and the positions-from-deaths set serve this ladder: the scanner is run on rounds 1..k only.
   **Lives can be traded for economy (the owner, 2026-11-13):** some lives lost for more farm upgrades is fine.
   So lives alone never fail a round. The bot must beat every pro in the same situation on the whole position:
   where it has fewer lives than the pro it must be ahead on economy by more than those lives are worth (one
   price of a life by round, fitted, a named parameter), still hold the next round's sends, and never be behind
   on both.
6. **Each round has three parts, all run before the next round is started** (the owner, 2026-11-13):
   - (a) **Position:** defence, eco, farms, cash and lives beside the pro opponent and the pro in the seat (2-3
     above).
   - (b) **Defence drills:** from the bot's end-of-round-k positions, every rush that could come is simulated: each
     rush a pro sent at that round anywhere in the records, moved onto this position, and every send the
     opponent's cash and income at that point can pay for. For each, a search with no time limit finds the
     cheapest defence that holds (or shows none does, which is a position defect of part (a)); the real-time bot's
     answer is scored against it.
   - (c) **Attack drills:** from the same positions, a search over the bot's own sends (with boosts and powers)
     finds whether the opponent, playing his recorded defence and his recorded answers, can be killed, and the
     cheapest send that does it; the real-time bot's attack decision is scored against it (a kill missed, or a send
     that did not kill, is a defect).
   Tons of forks per round are intended: this is offline, on all cores, per fixture.
7. **What is learned is baked into the decision core.** The result of a round's drills is not a log: it becomes
   the core's tables for that round (which answer for which rush from which kind of position, which send kills
   which defence, how much defence the position needs before eco is safe), and the values of the named parameters
   for that round. The real-time bot then looks the behaviour up and uses its forks to confirm, not to discover.
   Drills train and score the bot; the verdict games of §3 stay pro seats only.
8. **Baked is never hard-coded** (the owner, 2026-11-13): the bot must produce the best decision in any situation,
   seen in drills or not, and stay reactive. So what is baked is knowledge that makes the live decision better,
   never a script that replaces it:
   - the live decision is always made on the real position in front of the bot, by forking it; nothing is played
     from a table without the live forecast agreeing;
   - a baked entry is a candidate put first in the queue (the answer or send the drills found best for the nearest
     drilled position), so the bot's limited real-time forks are spent on the likely best options instead of
     cheapest-first guesses; the other candidates are still enumerated and a better one wins;
   - what generalises is baked as prices and parameter values fitted on the drills (what a life is worth, how much
     defence a position needs before eco is safe, when a send kills), which apply to every position, not as a list
     of positions;
   - where the position is far from anything drilled, or the forecast contradicts the entry, the bot falls back to
     its full search and the case is recorded as a position to drill;
   - the test of round k is therefore on positions and rushes held out of the drills as well as on the drilled
     ones: the bot's live decision must match the unlimited search there too.

### 5.0 Scan first, league last (2026-11-13, the owner's instruction: the many-games loop does not scale)

What went wrong with the first loop: a version with known defects was sent through 90+ paired games (hours) to
learn it was level with the champion, while two readings of single games found about ten defects. Reading by an
agent does not scale either: it is manual, it sees three rows a decision, and each defect class is found by hand
again in the next game. The loop is replaced by this one; the league of §3 stays, as the last gate only.

1. **The scanner (`tools/scan.py`).** A program, not an agent, reads a game's decision log and its per-tick rows
   and reports every decision that breaks a named check, with the lives and cash it cost. Each defect class a
   reading ever finds becomes a check, so it is found by machine in every later game. First checks, from the
   readings of 2026-11-13: lives lost while the hold passed; cash idle while the hold fails; eco or farm spend
   while the hold's expected leak is high; a passing row on the table and not bought (with the refusing rule); a
   sale whose purchase never landed; the same row chosen twice; a row bought that did not lower the forecast; the
   forecast first failing less than N ticks before the lives fell (late forecast); an opening step taken while
   tiers were owed; defence value and farm count against the recorded pro in that seat at the same tick. Output:
   one table per game and one ranked table over many games (class, games hit, lives lost, example ticks).
2. **Fix by class, verify in minutes.** The worst class is fixed (Fable brief, Opus build), then checked on (a)
   the games that showed it, re-scanned: the class's count must fall and no other class rise; (b) the fixed
   positions (takeover, about 10 minutes). No long run in this step.
3. **Every death becomes a position.** A game the bot loses adds a start point 1,000 ticks before the first life
   lost to the position set, so the next version is tried on it in seconds, not in a whole game.
4. **The league runs only on a clean scan.** A version goes to the paired games when the scanner finds nothing
   above its noise on the scan set (the three early deaths, the six takeover deaths, then a fixed 16 fixtures).
   Several such versions are never queued one behind another: the newest replaces the older ones.
5. **Speed.** One slow game is profiled; what the profile shows (row reuse between decisions with an unchanged
   board, early end of a settled fork, per-fork Python overhead) is built as engine-neutral changes checked by
   identical decision records.

### 5.1 The tuner (no session needed)

- The core's numbers are already fields of one dataclass (`RuleCoreV2`: floor on the chance of dying, kill
  fraction, defence share, reserve share, attack rounds, staleness, and so on, about twenty). They move to a
  parameter file per version; the lab settings that shape forecasts (threat count, horizons, the lives price of
  M2) join them.
- Starting values and the allowed range of each number come from the winners' data where the number has a
  counterpart there (reserve kept, defence value by round, the rounds and sizes of rushes, when eco sending
  stops). The tuner then moves inside that range.
- The tuner proposes variants around the champion (a simple evolution step: perturb a few numbers, keep what
  wins), races them on pro positions and fast games against pro seats with early stopping, and sends the survivor
  to the full-game verdict.
- A number that the league keeps pushing to an extreme is a finding for an agent: the rule it belongs to is wrong
  in shape, not in value.

### 5.2 The recalibrator (no session needed)

- After each batch, refit the table that turns a simulated outcome into a probability, from the champion's own
  league games. This replaces the table fitted on pros, which calls a certain simulated death 2-15 %.
- The refit table is a challenger like any other: it ships only if it wins.

### 5.3 More replays (no session needed)

- The pool only gets harder and wider by adding real matches. On the owner's go (the harvest opens the game
  client), the headless harvester runs overnight; new top-room
  replays are extracted, checked for fidelity and added to the pool, the reference ranges and the reaction fit.
  No tuned or invented rusher is added.
- If the recorder's room fields are confirmed on a real replay, the pool is weighted toward the highest rooms.

### 5.4 Agents (in a session, driven by the report)

- One item of the work list at a time per worktree (a line of §5.5, the commonest loss label, or the commonest
  kind of position where the bot's move was worse than the winner's), in two hands:
  1. A **Fable** agent reads the report and three examples, decides the change and writes the brief: what to
     build, in which files, and which report line should move.
  2. An **Opus** agent builds it in a worktree, runs the smoke check and reports. The Fable agent reads the diff
     and hands the worktree to the league queue.
- Nobody judges their own change: the league does. The coordinator (Fable) merges what the league promotes and
  drops what it does not.
- The work itself is the complete list of §5.5, taken in its order; each line is one or more challengers.

### 5.5 The complete list: everything the bot must do well

Owner, 2026-11-12: the plan ends with an optimal bot; everything is considered. This is the whole list of
behaviours, in the order they are worked. Nothing is left to "later" outside it; a behaviour found missing is
added here.

Each line says where its answer comes from:

- **math**: exact arithmetic the simulator or a closed form computes; built once, not tuned.
- **winners**: a number or pattern taken from the winning seats of the replays, as a starting value and range the
  tuner moves inside.
- **sim**: decided at the moment by simulating the options on the current boards.

"Today" is the state at c1545251 as read for the report: **no** = absent, **partly**, **yes**, **unchecked** = not
verified either way.

**A. Economy and farms (first, because every other choice is priced against it)**

| # | behaviour | source | today |
|---|---|---|---|
| A1 | First farm in round 1 at the earliest tick the cash allows; the opening never blocks economy while it waits for something else. | math | partly |
| A2 | Every economy purchase ranked by payback time; bought only if it pays back before the game is likely to end. Game length is a distribution from the winners' games, shortened when either side is low on lives, not one fixed number. | math + winners | partly (total gain to one fixed length) |
| A3 | Farms, eco sends and keeping the cash compared on the same return figure; no fixed order between them. | math | no |
| A4 | Eco sends: the bloon with the best income per dollar that is unlocked, sent without stalling the queue; when to stop before cash is needed. | math + winners | partly (no value test, no stop) |
| A5 | The bank line: when to go bank, when to withdraw (before the cap, and before a planned spend), when to go to the top bank tier. | math + winners | no (withdraws only in an emergency) |
| A6 | Sell-and-rebuy at an upgrade when the arithmetic favours it. | math | no (sales forbidden) |
| A7 | Bananas collected the moment they land. | math | unchecked |
| A8 | Farms as the reserve: when a rush needs more than cash, sell plantations first, never the top bank; rebuy when the rush is dealt with. | sim | partly (sale only when nothing else passes; no rebuy plan) |
| A9 | How much cash to hold back by round. | winners + sim | no (reserve is $0) |
| A10 | Farm spots: clustered, clear of the HUD, never a spot the game refused. | math | partly |

**B. Defence**

| # | behaviour | source | today |
|---|---|---|---|
| B1 | The simulated "us" inside every forecast plays by the live bot's real limits and speed. | math | no |
| B2 | Lives priced: expected lives lost over the coming rounds counts in every comparison, at a price that rises as lives fall; the death floor stays as the hard limit. Ends drain losses and replaces the "half the pros' defence" rule. | sim + winners | no |
| B3 | Natural rounds never leak: the coming rounds are simulated ahead and covered before they arrive (camo, lead, regrow, ceramic, blimp rounds). | sim | no (park was lost to natural rounds 20-21) |
| B4 | The cheapest answer that works: upgrade against new tower, which path, which spot, by simulated result per dollar; winners' builds for the loadout and map as the candidate order. | sim + winners | partly (cheapest passing, effect not compared) |
| B5 | Targeting changes, abilities, and ability sell-rebuy used when they are the best answer. | sim | partly |
| B6 | Tower Boost and Red Hot Spikes: used when they save more than their remaining uses are worth. | sim + winners | partly |
| B7 | A rush appearing on our field triggers an immediate re-simulation and answer; two answers in a row are possible. | math | no |
| B8 | What he can send includes his bank and his farm sales; his sending habits are learned during the match. | math + sim | no |
| B9 | Late game: stall tower, blimp answers, and the long blimp crossing simulated to its end (no silent cut at 4,800 ticks). | sim + winners | unchecked |
| B10 | Never choose an answer we cannot pay for; an action that did not land is retried or replaced, not remembered as done. | math | no |
| B11 | A forecast in which we die reads as a death (a dead fork read P(death) 0.152, so an empty board read "holds"); the survive table is refitted on the bot's own league rows. From `docs/league/LOSS_READING_2026-11-12_TABLES_V2.md` (F1). | sim | no |
| B12 | The emergency may sell a farm it has just placed or tiered when that is the only answer that survives (F4). | sim | no |
| B13 | No answer the engine refuses is offered (a locked power, F7); a defence answer of any rule goes ahead of a queued eco chain (F8). | math | no |

**C. Attack**

| # | behaviour | source | today |
|---|---|---|---|
| C1 | Send a rush when the simulated share of his plausible reactions in which he dies, weighed with its cost and what it forces him to spend, is worth more than keeping the cash; not only when every reaction dies. | sim | no |
| C2 | Rush shapes: family, size, spacing, camo / regrow, by round, from the winners' rushes that killed; every size from the full dump down is considered. | winners + sim | partly |
| C3 | Boost order: bait unboosted, wait out his Tower Boost, then boost and send. | winners + sim | partly |
| C4 | Farm-sale all-in when it kills and failing it does not lose the game. | sim | partly (all-reactions gate) |
| C5 | Finishing: when he is low on lives, the cheapest send that takes the rest goes at once. | sim | no (ying_yang: he sat at 32 lives for two rounds) |
| C6 | Pressure sends that cost him more than us, only where the simulator shows the forced spend; never a fixed list of rounds. | sim | partly (fixed rounds 8 / 13 / 18 / 20 / 23) |
| C7 | Send timing not predictable from one game to the next. | math | no |

**D. Before the first decision**

| # | behaviour | source | today |
|---|---|---|---|
| D1 | Loadout per map from the winners' results, within the towers the bot may use live (no manual-aim towers). | winners | unchecked |
| D2 | An opening for every map and side from the winners' first two rounds; a sound default where the replays have none. | winners | partly |
| D3 | Tower spots from the winners' placements, correct on the mirrored side. | winners | partly |

**E. Machinery the behaviours stand on**

| # | item | today |
|---|---|---|
| E1 | The bot acts at full rate: no refusal to decide after its own action, most of all while lives fall. | no |
| E2 | Background simulations in the right order: rows never computed before rows being refreshed; answers before rushes when lives fall. | no |
| E3 | Answers read together were all computed on the same board. | no |
| E4 | A failed simulation is retried, not left as a missing row. | no |
| E5 | Forecast probabilities fitted on this bot's own games against pro seats (the recalibrator), read with the right key. | no |
| E6 | The send table's late-round cells rebuilt (dollars are mixed into a ratio column from round 26). | no |
| E7 | Sends that fail verification (8-11 %): found out whether they were paid for, and fixed. | unchecked |
| E8 | The loss-study tools read the live core. | no |

Every line has a scorecard or results line in §4 that shows whether it holds; a line with no measure gets one
when it is worked.

### 5.6 What is not in the loop

No neural network, no learning from scratch: one laptop cannot pay for it, and the report's finding is that the
errors are in a handful of numbers, the self-model and the missing price on lives, all of which the loop above
reaches. A small learned value is a later challenger, admitted the same way as anything else.

---

## 6. Testing, cut to the minimum

- **Smoke check, the only required check for a change:** the package imports; one headless fast game runs to its
  end without an exception; the live loop's replay mode starts on a recorded session. About a minute.
- **Engine checks** (`tests/conformance`, `tests/fast`, the trace comparisons) run only when a file under
  `engine/`, `cpp/`, `fast/` or `match/` changes. The engine's exactness is the one asset testing protects.
- **Everything else in `tests/` is frozen:** not extended, not required to pass, not run by agents. A test that
  blocks a change the league promotes is deleted with the change. `tools/ci_local.py` is reduced to the smoke
  check plus the conditional engine checks.
- **Retired:** the identical-decision-records gate (it guards the search core, which is no longer the live default), the
  proof reports as acceptance criteria (they remain as tools the recalibrator reuses), per-wave verification
  bursts.
- A crash in a league game is a loss for that version and is listed in the report; that is the bug tracker.

---

## 7. Steps

Each step ends with something running, not with a document.

| step | what | done when |
|---|---|---|
| M0 | Make the bot playable and measurable: fix the three action-rate defects (decisions refused after our own action even while lives fall; the reserve that is always $0; live actions remembered as done when they never ran); filter the emergency by what we can pay; seed the spike timing; point `replay_session --core tables` at the live core. Bring back `eval/stats.py`, the pairing code and the pro opponent; pro seats (winners double) selectable as league opponents on their recorded map and side, in two kinds, reacting and recorded; the opponent validity run (pro against pro) and its table. `tools/league.py run / submit / status / report / reference / validity`; the winners' reference ranges (§4.2) built from the dataset. Measure games per hour. | the validity table exists and names the trusted round bands; table V2 and the search core have each played the same 40 fixtures (24 reacting, 16 survival); `REPORT.md` exists; champion 0 is named on trusted wins, or on survival scores if bands 1-15 are not yet trusted; throughput is written into this file |
| M1 | Seat takeover on the high-fidelity pro positions; the pro scorecard (economy, farms, defence, attack, play) for the champion; the loss reader; the live ledger with all 31 sessions backfilled; the fatal moments of the three latest live losses kept as positions (not counted). | the report shows the champion beside the winners on every scorecard line, the "how it loses" table is filled from at least 200 games, and the report shows the opponent validity table and the kills table |
| M2 | Parameter file, tuner, recalibrator, running unattended. | one promotion made by the tuner or the recalibrator with no session open |
| M3 | List A (economy and farms) and the rest of list E, one worktree per line or small group, judged by the league. | every A line reads "yes"; the farm and economy scorecard lines sit inside or above the winners' range |
| M3b | List B (defence). | every B line reads "yes"; no drain or natural-round losses among the commonest loss labels; seat takeover from losers' seats improved and reported |
| M4 | Whatever the validity table shows the reacting seat lacks (a searched best response, reactions fitted per map); on the owner's go, the overnight harvest feeding new top-room replays into the pool and the reference; lists C (attack) and D (loadout, openings, spots). | every round band is trusted; every C and D line reads "yes"; pool size grown and reported |
| M5 | Live block on the owner's go: the champion plays a set of real matches; ledger updated from them; sim-against-live compared. | the report's section 7 has both columns |

M0 also fixes the E and B lines that stop the bot acting (E1, E8, B10, the $0 reserve of A9) before anything is
measured.

### 7.1 When the plan is finished

"Optimal" cannot be proved for a game against humans; it is pinned to things that can be read off the report:

1. Every line of §5.5 reads "yes".
2. Every scorecard line (§4.2) sits inside the winners' range or on its better side.
3. Seat takeover: from winners' seats the bot does at least as well as the winner in at least 90 % of positions
   in every round band; from losers' seats it survives most of what killed them.
4. Where the bot's move differs from the winner's, the played-out result is better or equal far more often than
   worse, and the list of clearly-worse positions is empty of repeats.
5. The champion wins a clear majority against reacting winners' seats, kills confirmed, with no map below half,
   and survives at least as often as the winners did against the recorded seats.
6. Live, on the owner's go: a sustained winning record in the highest arena the account can enter, with the loss
   reader showing no repeated cause.

Until all six hold, the loop keeps running: league runs; report names the top loss and the worst scorecard line;
tuner, recalibrator and agents submit; champion changes; a live block checks it. Climbing arenas is repeating this with a pool of more, and higher-room, replays.

---

## 8. Rules of work under this plan

The rules are in the repo root `CLAUDE.md`, changed on the owner's go 2026-11-12 to match this plan. In short:

- **Offline until the owner says otherwise.** M0-M4 run in the simulator only. A real match (M5) and the replay
  harvest (part of M4) both open the game and both wait for the owner's go.
- **Who does what.**

  | work | model |
  |---|---|
  | Coordination of the whole plan; merging what the league promotes | Fable (the coordinator) |
  | Reading the league report and losses; choosing the next line of §5.5; designing the change; writing the brief | Fable agent |
  | Reading an implementer's diff before it is submitted; the verdict on a promoted or dropped challenger; post-match analysis of a live block | Fable agent |
  | Building to a brief: the league tool, the scorecard, a behaviour of §5.5 once designed, wiring, moves | Opus agent |
  | Long-context tasks with no analysis: bringing the harness back from the archive, bulk reads that return facts, backfilling the ledger | Opus agent |

  A Fable agent that owns a piece of work may start Opus agents for it. Opus agents start no agents. An Opus agent
  that meets a design decision stops and hands it back.
- **Checks.** The smoke check only; engine checks when engine files change; no new tests; the rest of `tests/` is
  frozen.
- **Acceptance.** Agents run no games and judge no change; the league promotes or drops. The identical-records
  gate applies only to a pure file move.
- **Standing rules.** Pro replays only as opponents and reference; no new decision architecture; every live match
  into `docs/RESULTS.md`; a missing behaviour is added to §5.5; a rule only as a named parameter the league can
  tune or switch off.
- **Unchanged.** Command shapes, one agent per task, archive instead of delete, input only through the dylib ring,
  no manual-aim towers, every real match needs the owner's go.
