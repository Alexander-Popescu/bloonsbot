# Report 2026-11-12: what stands between this bot and winning in the top arenas

Written from a read of the plans, the history, the code of the live default path, the 31 recorded live sessions
and the git log, at `main` c1545251 plus the uncommitted three-file diff. Nothing was run: no tests, no matches.

How to read the evidence tags:

- **[checked]** I read the code or data line myself.
- **[audit]** found by one of four read-only audits of this session (decision core, labs and opponent model, live
  sessions, docs and process), with file and line; I spot-checked a sample of each audit and every sample held.
- **[derived]** arithmetic from checked code plus the repo's own measurements; not measured.

---

## 1. The short answer

1. **The bot is losing more than it was.** Live record with a result: 9 wins, 20 losses. Since the 11-05 rewrite:
   2 wins, 7 losses. The status-table core, which is the live default, is 0-2 (park, lost at round 21 to natural
   rounds with $4.4k in hand; ying_yang, lost at round 8). All of this is in Ceramic-level rooms, well below the
   top arenas. [audit, from each session's `reading.md`]
2. **The foundation is good and is not the problem.** The engine reproduces 40 of 44 real pro kills from the
   humans' inputs; the live harness reads memory and lands inputs in about 0.15 s on the table core; 285 pro
   replays are mined. None of the last three losses was caused by the engine or by input latency.
3. **The decision layer has been replaced six times in three days, and no replacement was shown to be better
   before it went live.** Rung player, v2 planner, search, rc-build, table core V1, table core V2. The two most
   recent switches: V1 became the default after losing its only comparison (2-2 against the search core's 4-0 on
   four games); V2 replaced V1 28 minutes later with zero games. [audit, git log and plan §3b]
4. **Nothing in the repository can currently measure playing strength.** The only headless opponents are an idle
   player and a script that is dead by round 3-4. The harness that had paired games, confidence intervals, a
   best-response rusher and a pro-replay opponent was archived on 11-07 and not replaced. So every change is
   judged by one live match, which cannot separate a better bot from a lucky opponent.
5. **The safety number the whole design rests on does not see what kills the bot.** In both table-core losses
   the "probability we die if we do nothing" read 0.2-3 % while 49-95 lives leaked in rounds 2-3, and 0.4 % about
   650 ticks before the fatal rush. Section 3 explains why, mechanically.
6. **The live core contradicts the project's own doctrine.** The doctrine says no rules, no schedules, no proxies:
   decisions fall out of simulation. The live core is eleven hand rules (R0-R10) with a scripted opening, fixed
   rush rounds, a "half the pros' defence value" trigger and a certainty gate on kills that the project's own
   measurements say almost never fires. The docs do not acknowledge this.

The work that moves the bot toward the goal is not a seventh decision design. It is, in order: an instrument that
measures strength, the handful of mechanical defects in section 4, and a forecast that is honest about the policy
the bot actually plays.

---

## 2. The philosophy, examined

### 2.1 What the design claims

`PLAN.md` §2: the bot cannot lose if three properties hold at every decision. P1, safety: the calibrated
probability of dying to a plausible rush, after our best response, stays under 2 %. P2, economy: among safe
moves, take the best forward economy. P3, kill: send a rush when it kills. Everything is computed by forking an
exact engine; there are no other rules.

### 2.2 Where the philosophy is sound

- Search over an exact forward model is the right family of method for this game; the survey in `PLAN.md` §1 is
  correct that nothing learned from scratch is reachable on this hardware.
- Pricing safety as a liquid reserve (farms can be sold) instead of a pile of towers matches how strong humans
  play.
- The table shape (rows computed continuously in the background, a core that reads them) is a reasonable way to
  spend 16 cores, and the two-lane pool works.

### 2.3 Where the philosophy is wrong or incomplete

1. **"The bot is cheating, it should never lose" is not true, and designing as if it were has cost the most.**
   The engine is exact about physics. It knows nothing about what the opponent will do in the next ten seconds.
   The project measured this itself: with the human's real inputs the safety forecast is right 92-94 % of the
   time; with a modelled human it is 81 % / 72-76 % (plan §3b, T8). The uncertainty in this game is the opponent,
   and it does not shrink with more forks. Every "guaranteed" gate (kill at 0.9 certainty, P1 at 2 %) asks for a
   certainty the forecast cannot supply, so the gate either never fires (kills) or passes when it should not
   (safety).
2. **P1 measures death, and the bot dies of drain.** P1 asks "will lives fall below 25 or 20 % within the
   horizon". A leak of 30 lives a round is "safe" at every decision until the round where it is not, and by then
   the cash is gone (ying_yang: $178 at the moment the hold row first failed). The history file recorded this
   lesson on 11-07 ("a slow drain over three rounds looked safe at every 12-second decision") and the table core
   re-implemented the same blind spot the same day. Lives are a resource with a price that rises steeply as they
   fall; P1 as a yes/no on death cannot express that.
3. **The forecast assumes a player the bot is not.** The hold fork ("what if we do nothing now") lets a simulated
   version of us react 15 ticks into the rush with powers, upgrades, farm sales and a new tower. The live core
   forbids sales outside an emergency, spaces powers 600 ticks apart, bans a repeated answer for 600 ticks and can
   take one action per roughly 120 ticks. So "we survive if we hold" means "a faster, freer player than us
   survives". This is the main reason the safety number is optimistic. [audit: `opponent/instant.py:358`,
   `search/evaluate.py:317-335`; core limits checked in `decision_core/rules.py`]
4. **"No pre-emptive defence" and "never lose lives early" cannot both be had from a 2 % death gate.** The
   doctrine says defence is bought only when the hold fails P1. The recorded losses in rounds 1-4 (matches 1, 3,
   8, ink_blot, park, ying_yang) are all cases where the hold passed and the field leaked. V2 patched this with a
   schedule (buy defence when below half the pros' median defence value), which is exactly the kind of rule the
   doctrine bans, and which does not read whether the purchase stops the leak.
5. **"No rules" was never achievable as stated, and pretending otherwise produces hidden rules.** Any core that
   turns tables into one action needs a way to compare a farm, a tower and a rush. The doctrine's answer is "one
   price: forward economy, with lives priced". That price was never built for defence and offence together, so
   each core fills the gap with orderings and thresholds: V2 has a fixed order (opening, kill, pre-emptive
   defence, farms, eco sends), "cheapest passing" in place of "best value", and at least fifteen constants. The
   honest statement is: one priced objective where the price is trustworthy, explicit and few rules where it is
   not, each rule written down with the measurement that would retire it.
6. **Kills.** The project's own data: pros' rushes kill about a third of the time; a rush that kills on every
   modelled branch really kills 26 % of the time; the raw branch fraction at 0.5 has precision 0.72 and recall
   0.62. `PLAN.md` §2 was corrected on 11-08 to say P3 is drain-and-kill, not a certainty gate. V2's kill rule
   then requires every branch to kill at 0.9 [checked, `rules.py:857`]. On ying_yang the opponent sat at 32 lives
   for two rounds with kill rows reading 0.85 and 0.96 and no rush was sent.

### 2.4 The gap to the stated goal

The opponents so far are Ceramic-room players. The bot has not shown a positive record there. Top-arena players
bank, withdraw and dump; farm harder; and send the round-13 / 18 / 20 / 22 rushes the survey lists. Three things
the current design cannot see at all matter more there: his bank balance is never added to what he can afford
[audit, `lab/defence.py:344`]; nothing learns how this particular opponent sends during the match
[audit, `opponent/belief.py:33`]; and the late-game send table is corrupt (section 4, item 9).

---

## 3. Why the safety number is blind (one chain, each link in the code)

1. A fork in which we die is passed through a calibration table fitted on pro players. The live default reads
   that table with the wrong key (a tuple instead of the family name), so it always lands on the pooled row, where
   a certain fork death counts as 2-15 %. [audit: `lab/defence.py:507` default `calib_family="evaluate"` checked;
   `search/calibration.py:443-447`]
2. That number is multiplied by the probability he sends that rush, from a send model fitted on players of
   unknown rank. Against a 2 % floor, a rush needs a probability above roughly 0.13 before even a certain
   simulated death fails the hold. [derived]
3. The fork itself is optimistic because of the self policy (2.3, item 3).
4. Purchases that "only add" (a farm, an eco send) inherit the hold's survival instead of being forked, although
   the hold survived by spending the same cash. [audit, `lab/defence.py:472-482, 738-740`]
5. Only 12 threat rows are kept across three horizons, by probability, and the dropped mass is charged the
   reading of the kept rows, so a rare large dump is charged like a common small rush. [audit,
   `lab/defence.py:392-397, 869-873`]
6. A rush arriving on our field does not trigger a recompute: the labs re-base on a round change, a board change,
   a 10-life step or 300 ticks of age, not on bloons appearing. [audit, `decision_core/runner.py:311`]
7. When lives are falling, the core reads only the "now" horizon and ignores the +1 / +2 payout readings.
   [checked, `rules.py:561-566`]

Each link was a reasonable local choice. Together they produce 0.002 while 49 lives leak.

---

## 4. Defects in the live default path, ranked by expected cost

| # | defect | evidence | tag |
|---|---|---|---|
| 1 | After every action the bot refuses to decide until a new hold row lands; the exemption for falling lives is checked after this hold-back, so it applies during a rush too. 34 % (park) and 42 % (ying_yang) of decisions were held back. | `player.py:238-241`, `rules.py:602` | checked |
| 2 | The "reserve" every spending rule claims to keep is the cost of the cheapest passing answer. When the hold passes, free targeting rows pass, so the reserve is $0. Eco sends and template rushes can spend all cash. | `rules.py:597` | checked |
| 3 | Live, a transaction the loop holds behind a running one is still remembered as done: the 600-tick ban on that answer and the hold-back both apply to an action that never ran. The undo (`drop`) is called only on the headless branch. | `player.py:271-273, 297-303, 312-314` | checked |
| 4 | The scheduler recomputes known rows before computing new ones, and rush rows go stale on every $50 of his cash. With a re-base about every second the rush table settles near 60 of 400 rows, and answer rows (lower priority while the hold passes) wait behind them. | `scheduler.py:99-115` checked; `offence.py:268-273, 422-426` | audit, size derived |
| 5 | Old-generation answer rows are kept by key and read beside a new hold row; nothing checks they were computed on the same board. | `lab/defence.py:640` | audit |
| 6 | The kill rule requires every branch to kill at 0.9; farm-sale kills use the same gate; no attack before round 6; non-kill rushes only on rounds 8 / 13 / 18 / 20 / 23, once. | `rules.py:857, 885, 843` | checked |
| 7 | Economy is a fixed order, farms then eco sends, never compared; eco sends have no value test; banks are withdrawn only in the emergency although the farm value assumes a withdrawal when full. The bot cannot choose to save. | `rules.py:733-778`, `economy/moves.py:29` | audit |
| 8 | The emergency pool is not filtered by what we can pay. Park: a $10,000 tier chosen twice with $2,756; the lethal answers chosen in the last 2,000 ticks were targeting flips. | `rules.py:650` checked; session log | audit |
| 9 | Send model, rounds 26+: `size_over_income` p75 = 9000 and p90 = 14000 beside p50 = 16.1. Dollar amounts are mixed into a ratio column, so late-game threat sizing is wrong. | `opponent/send_model.json:2972-2977` | checked |
| 10 | His bank balance is not part of what he can dump; his cash interval is passed as a point. | `runner.py:165`, `lab/defence.py:344` | audit |
| 11 | One failed fork among the hold's 13 means no hold row and no retry, so the bot holds back. | `fork/pool.py:900-906`, `scheduler.py:346-347, 468-470` | audit |
| 12 | 8-11 % of sends fail verification; two failures block that bloon for the round. Whether the failed sends were paid for is not checked. | `lat.jsonl` of the three latest sessions | audit |
| 13 | The uncommitted diff (random spike timing) uses unseeded `random`, so decisions stop being replayable, and if round 1 ends before the random tick the spikes are never placed. | `git diff`; `opening.py:158` | checked / audit |
| 14 | The tools used to study a loss do not study the live core: `replay_session.py --core tables` runs RuleCoreV1; the default is `search`; `match_reading.py` cannot read table logs, so the "perception / actuation" label on the last two losses means nothing. | `tools/replay_session.py:98, 118, 153` | checked |

Items 1-3 alone roughly halve the bot's rate of action exactly when it is being hurt. They are small fixes.

Also true and useful: the old search stack cannot be archived yet. The table core subclasses its player and
imports its calibration, horizon, value, self policy and defence curve. There are two calibration tables (the
refit one is unused live), two reaction models and two rule cores.

---

## 5. Pitfalls the project has fallen into

1. **Rewrite instead of repair.** Each loss produced a new architecture, not a fix to the one that lost. Six
   decision layers in three days means none was ever debugged to the end, and each re-implemented defects the
   history file had already recorded (drain blindness, the certainty gate, an action with no outcome feedback
   repeating, a free action winning for want of a price).
2. **No measurement, so no direction.** A four-game set is called a smoke test in the history file and is then
   used to decide two architecture switches. With one live match per change, the project cannot tell improvement
   from noise; the owner sees a loss, the next change is as likely to be worse as better, and the cycle repeats.
3. **The measuring tool was archived as "unused".** `archive/eval_harness/` held paired evaluation on identical
   seeds, Wilson intervals, Elo, SPRT, a best-response rusher, exploiters and the pro-replay opponent. It was
   unused because it took 40 minutes and the rule is 10.
4. **Two standing instructions cancel each other.** "Proof before any real match" (`PLAN.md` §4, plan §3c.5) and
   "ship as the live default with crash checks only, judge live" (owner, 11-07). The second won, which is how a
   core that lost its only comparison became the default 37 minutes later. The owner's reason was sound (the
   offline gates were preserving a losing behaviour and fitting tests to his comments); the result was no check
   at all.
5. **The behaviour gate guards a core that is no longer played.** "Identical decision records" was the right gate
   for a pure reorganisation. It runs on the search root only. For the live core no gate exists, and the rule
   still stands in `CLAUDE.md` as if it applied.
6. **Losses leave no trace in the tests.** `PLAN.md` §4.4 promised pinned regressions for nine named losses. Five
   survive, all on legacy modules; seven exist only as stale bytecode. No test comes from the last three losses.
   The live core has 89 tests on hand-built rows that pin rule order and thresholds, not outcomes; the one
   pre-emptive-defence rule is switched off in every test.
7. **Doctrine written as absolutes.** "Never pre-emptive defence", "guaranteed kills only", "no rules" are each
   contradicted by the project's own data, and each is now violated by the live core without the docs saying so.
   An agent reading `CLAUDE.md` and `PLAN.md` §2 today is told to do the opposite of what the code does.
8. **Borrowed numbers from pros stand in for our own.** Calibration, the send model, the defence curve and power
   prices are all fitted on pro replays and then applied to a bot that plays nothing like a pro, against
   opponents who are not pros. The calibration table "discounting a certain fork death to 2 %" is the clearest
   case; it was found once on 11-07, and the same table is still live.
9. **Documents dated ahead of the work and never reconciled.** The plan's header says nothing in it has been
   executed; its §3c says the search core is the default; the history says main is at a commit 60 commits back;
   the three latest matches are in no document. No commit has landed since 11-07.

---

## 6. What to do, in order

1. **Stop replacing the decision layer.** Keep the table stack. Fix section 4 items 1, 2, 3, 6, 8, 13 and 14 in
   place. These are days of work, not a design.
2. **Build the strength instrument before the next behaviour change.** Revive the archived harness against the
   table player; make the pro-replay player and the best-response rusher selectable from the headless CLI; add
   the frozen previous core as an opponent (`--p0 tables --p1 search` is already accepted). A change to the
   default core is accepted on a paired set on identical maps and seeds, sized to actually separate two bots
   (40 or more games, or SPRT). This needs one rule change from the owner (section 7, rule 1).
3. **Every live loss becomes a fixture.** The session's snapshots at the fatal ticks are committed as a small
   fixture with a test on the live core that asserts a property of the simulation (we survive the next N ticks;
   lives lost stay under X), never a named move. Backfill park, ying_yang and frozen_river first.
4. **Make the forecast honest about us.** The self policy inside the hold fork must be the live core's own
   limits (no sales outside the emergency, the power gap, the real action rate), or the core's limits must be
   lifted to match the policy. Either is fine; the mismatch is not.
5. **Price lives; stop gating on death alone.** Keep P1 as the hard floor, and add expected lives lost over the
   next rounds to the value every row is compared by, at a price that rises as lives fall. This is what retires
   the "half the pros' defence value" rule: buy the defence whose cost is below the lives it saves.
6. **Fix the calibration key and wire the refit table or none.** A fork in which we die should read as close to
   1 as the data supports for our bot, not for a pro.
7. **Kill rule: raw branch fraction with an expected-value test**, as the plan's own T8 finding says, with the
   reserve from item 5 so a failed rush cannot cost the game.
8. **Scheduler:** never-computed rows before dirty ones within a table; answers for a failing or draining hold
   above all rush rows; a rush on our field forces a re-base.
9. **Then the top-arena gaps:** his bank in his dump, the corrupt late send cells, learning his sends in-match.

---

## 7. Documentation and rule changes

### Rules (`CLAUDE.md`, `PLAN.md` §8, the standing instructions)

| # | where | change | why |
|---|---|---|---|
| 1 | `CLAUDE.md` Agents; `PLAN.md` §8 | Keep "agents run unit tests only". Add one exception owned by the coordinator: a strength run (paired, fixed seeds, up to about 40 minutes, 8 workers, in the background) before any change of the default core. Delete the leftover "no verification run over five minutes" line. | The 10-minute cap is the reason no evidence exists. It protects the owner's time while he waits; a background run does not make him wait. |
| 2 | `CLAUDE.md` "Behaviour gate for pruning" | Mark it as applying to pure code moves only, name the real tool (`tools/prune_gate.py`, search core only), and add the rule for intended behaviour changes: the loss fixtures pass and the paired set does not get worse. | Today the only gate in the rules guards a core nobody plays. |
| 3 | `CLAUDE.md`, one sentence | Reconcile "judge live" with "proof first": offline checks never preserve old behaviour and never assert the owner's named moves; they assert survival, lives and economy on recorded positions, and they compare against the previous core. Live matches remain the final verdict. | The two instructions currently cancel and the outcome is no check. |
| 4 | `CLAUDE.md` Project rules | Add: no new decision architecture while a known-defect list for the current one is open; a rewrite needs a written reason the defect cannot be fixed in place. | Six rewrites in three days. |
| 5 | `CLAUDE.md` Project rules | Add: every live match is entered in the results ledger (session, core, commit, map, result, round, one-line cause) and every loss yields a committed fixture before the next change. | Three losses are in no document and no test. |
| 6 | `CLAUDE.md` "A proxy term is a rule in disguise" | Keep, and add: where no trustworthy price exists a rule is allowed if it is listed in one place with its constant, its reason and the measurement that would retire it. | The absolute form is violated by the live core in at least fifteen places, silently. |
| 7 | `CLAUDE.md` line 3 | Point at the current plan once it exists, not at the finished prune plan. | Every agent is sent to a completed document. |

### Documents

| # | file | change |
|---|---|---|
| 1 | `docs/PLAN.md` §2 | One P3 statement (three thresholds are in the text now). Rewrite "no pre-emptive defence" as "defence is bought when its cost is below the lives it saves". State that certainty is not available because the unknown is the opponent. |
| 2 | `docs/PLAN.md` §0, §3 | Update the record (9-20, table core 0-2). Replace §3 with the table architecture as built, or mark §3 historical. |
| 3 | `docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md` | Fix the header ("nothing executed") and §3c (default is tables); add log entries for fb2c3f6b and c1545251 with their real evidence; close the file. A new, short plan file carries section 6 of this report. |
| 4 | `docs/HISTORY_2026-11-08.md` | Add the three undocumented matches and the lesson of the table core's two losses; correct the commit it says main is at. Start the results ledger here or in a new `docs/RESULTS.md`. |
| 5 | `docs/README.md` | Add the `decision_core/` row; complete the `lab/` row (seven modules); add `--core`; remove the claim that `bloonsim/decision/` is gone or remove the untracked leftovers. |
| 6 | `docs/SPEC.md` | Add the contracts of the tables, the labs and the core interface; remove the stale delete list. |
| 7 | new `docs/RULES_IN_THE_CORE.md` | The list from rule 6: every constant and ordering in RuleCoreV2 with its reason and retirement test. |
| 8 | small | `tools/README.md` (add `tables_log.py`); `research/README.md:3` (cites a missing file); `docs/data/PRO_DATA_TO_DEFAULTS.md` (13 `decision/` paths); stop dating documents ahead of the commit date. |

### Housekeeping the docs should stop contradicting

Untracked leftovers on disk: `bloonsim/decision/` (bytecode and two plan files), `bloonsim/eval/`, `tests/decision`,
`tests/eval`, `tests/ws6` (bytecode only), `scratch/`, the `rc-build` branch the plan says was deleted. The seven
named regression tests that survive only as bytecode under `tests/decision/__pycache__` are gone as source; they
would be rebuilt as fixtures under section 6, item 3.

---

## 8. Decisions that are the owner's

1. Allow a background strength run of about 40 minutes before a default-core change (section 7, rule 1)?
2. Revive the archived evaluation harness (section 6, item 2)?
3. Accept that the doctrine's absolutes become prices with a short list of declared rules (section 2.3, items 4-6)?
4. The uncommitted spike-timing diff: finish it with a seeded generator and a test, or drop it?
5. Which core plays the next live match while the fixes land: the table core V2 as is, or the search core, which
   has the better record of the two (2-3 live against 0-2)?
