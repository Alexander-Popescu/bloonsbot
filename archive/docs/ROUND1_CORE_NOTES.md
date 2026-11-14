# Round 1, decision-core side: working notes (wave 3)

Kept as the work goes; the count table and the open items are at the end.

## State at the start (2026-11-14)

- Main f4bee1e0 (code 75d5590): 76 of 87 seats pass the whole verdict
  (`game_data/league/ladder/worktree-75d5590-44136fa3/own/r1`). That run took about 10 minutes at 6 processes
  (about 60 process-minutes; about 20 minutes at 3 processes).
- Branch `line-depth` (`wt/line-depth`) head 79227f8b: the pairwise advantage (`lines_same_depth`), `fork_equal`
  with cash and uncollected as one quantity, every row with its own stage-3 read compared at stage 3 (no top-two
  condition). Its agent is still running its checks; the coordinator forwards its report.

## Facts read from the code

1. The value counts cash, uncollected bananas and the bank as one quantity (`value.py:179`, `liquid`). A row that
   differs from wait only in bananas collected should therefore value the same on every view; the +0.44 the earlier
   agent saw on the second view is not explained by the liquid sum. Open: where it comes from (item N1).
2. The typed mix is already a per-view advantage: for "own" and "his_ref" rows V - V(wait) = w1 x (V1 - V1 wait) +
   w2 x (V2 - V2 wait); for "shift" rows it is V1 - V1 wait. So decision 1 needs no new arithmetic at stage 1/2.
3. `stage3_value` = mixed V + w_nat x (V3 - V_nat) on the top type's base scenario; the second view has no stage-3
   read. The stage-3 difference is weighted w_nat, not w1 x w_nat. Left as it is (same for the row and for wait);
   listed as a doubt (item N2).
4. The lab values rows with the core's value parameters (`player.py:284`) but without wait's `round_ticks`
   and without the core's `allowed`; its stage-3 pair is its own top two by `g.line_v` (`lab/defence.py:1665`).
5. Power inside the global power lock: R0, R8 and `_power_free` check `mem.power_tick` against
   `_power_lock_ticks`; the line choice in `_lines` does not. DUDOHXT/0: t2916 spikes chosen, t2922 the same row
   again, t2928 and t2970 `react:RedHotSpikes`. The fix belongs in the `_lines` choice loop (a power row is
   skipped while the lock is on, flag `lines_power_global_lock`); it goes into the line-depth brief as a separate
   commit because it edits the same loop.
6. `player.py` `_follow` (now about lines 896-912) uses the hold P(death) as a switch deadline with no
   scenario-round gate; the core's gate is `scen_round_off` (`rules.py:1748`).

## Agents

| agent | worktree / branch | task | state |
|---|---|---|---|
| follow-dl | `wt/follow-dl` / `follow-dl` | the follow deadline takes the core's scenario-round gate | done: 13853eba, smoke passed; DUEKFRG/1 and DUDOHXT/0 play digest-identical to main (`worktree-13853eb-44136fa3`); the changed branch never ran in them (0 switches with options unread). Not merged yet: goes to main with the next 87-seat run |
| line-deep | `wt/line-deep` / `line-deep` (from `line-depth` c8a3ba24) | A: his_ref rows and wait on one second view, `fork_equal` removed; B: one table function for core and lab; C: the chosen row holds at stage 3, the lab reads the next-ranked row deep (budget `line_stage3_max` 6); D: no power row inside the global power lock | started |
| fork-react | `wt/fork-react` / `fork-react` (from `line-depth` c8a3ba24) | the reaction inside every line fork from round 1 (`line_react_before_scen`), not only from the scenario round | done: ab475a83, smoke passed, diff read. Three seats (`worktree-ab475a8-44136fa3`): DUEFLUO/1 pass (farm kept, 147 lives), DUEKDTO/0 fail -> pass (150 lives, farm kept), DUEKFRG/1 fail -> pass (150 lives). Wait's fork now buys defence in round 2 (DUEKDTO t1860: wait loses 17 instead of 119). 87-seat run started (1 process) |

Doubts from the fork-react agent (open, mine): N5 the reaction inside a fork re-issues refused actions (DUEFLUO
t1884: 38 actions issued, the same sale and upgrade repeated); N6 the reaction inside wait's fork may sell the farm,
so wait is not "farm kept"; N7 DUEFLUO/1 fails the split test H2 (3 lives in round 2 against P 0 + 2; reported, not
the verdict); N8 the frozen hold's P(death) reads 1.0 in DUEFLUO's round 2 while the line forks survive (the hold
has no reaction).

## The continuation buys no defence before round 3: cause

`lab/defence.py` `refresh` installs our reaction in the line forks (`pol.react`, `pol.rearm`) only under
`scen_on` (round >= `line_scenarios_from_round` = 3). Live, the same reaction runs from round 1
(`live_react_priced`). So in rounds 1-2 wait's fork never buys defence and leaks; rows that sell the farm for
defence beat it (DUEFLUO/1 t1893; DUEKDTO/0 t2604 on c8a3ba24: wait -24,991, `react:buy:new:HeliPilot` -16,564,
farm sold, the seat fails on economy with 140 lives against P 130). Fix: the fork's own reaction from round 1.

## Line depth: what was decided and why

- `line-depth` c8a3ba24 = 79227f8b + main f4bee1e0 (merged clean) + the reaction's price table carrying adv. Run
  on 87 seats as it stands: `worktree-c8a3ba2-44136fa3` (2 processes, started 2026-11-14).
- Ladder runs must carry `--tier full` (the baseline's tier; the default is fast) and seats are named `<match>/<slot>~s`.
  A first 87-seat run at the default tier was stopped after 25 games and restarted with `--tier full --rerun`.
- N1 answered from the code: a "his_ref" row's second view is (its own fork for our side, his side from wait's
  second-type view), while wait's second view is its own second-type fork. Two different views; the difference is
  a constant every his_ref row carries against wait. Fix (change A): wait is also valued on the his_ref view and
  the constant is taken out; no equality test.
- Rush rows of the offence lab cannot have a stage-3 read; they stay chosen on stage 1/2 (exempt). Listed as N4.

## Count table

| code | seats passing | result folder |
|---|---|---|
| main 75d5590 | 76 | `game_data/league/ladder/worktree-75d5590-44136fa3` |
| forecast gate only | 77 | (earlier wave) |
| `line-depth` c8a3ba24 (pairwise advantage, wait_equal, reaction priced on adv; main f4bee1e0 merged) | 78 | `game_data/league/ladder/worktree-c8a3ba2-44136fa3` (tier full, 766 s at 3 processes) |
| `fork-react` ab475a83 (c8a3ba24 + the reaction inside line forks from round 1) | 71 | `game_data/league/ladder/worktree-ab475a8-44136fa3` (1 process) |

ab475a83 against c8a3ba24: not merged. Fixed DUEKDTO/0 and DUEKFRG/1; 9 new failures (DUEKCRA/1, DUEKGRF/0,
DUDOVLS/0, DUEKHUC/1, DUDOFVR/0, DUAGFDM/1, DUEKHAP/1, DUEKWXS/1 and one more). Cause found for DUEKGRF/0: the lab
returns no line row after t612 (every decision `lines_pending` or HELD to the end of the game; 71 lives, empty
board, 2,150 cash): a stalled lab, not a choice. Sent back to the agent (first return): find the stall (suspect:
the reaction re-issuing refused actions inside a fork), fix, re-check five seats. Most other new failures are
"economy" with full lives (the bot over-defends against a pro who traded 20 lives): to be read after the stall fix.

**Correction after the send-back (the fork-react agent's finding, with the log line):** the DUEKGRF/0 stall is not
caused by fork-react. From t612 every fork fails with `ForkPoolError: fork native: NativeRequired: native C++
engine required at tick 612, but tower_state: tower flags ['hand', 'launch_mirror']`: the opponent's pro sends
`TowerCommand BoomerangThrower switch_hand` at t372 and `bloonsim/fast/bridge.py` `_tower_reason` (about line 204)
refuses that tower state, so no line row, hold row or answer comes back for the rest of the game. The baseline
c8a3ba24 stalls the same way on this seat (HELD from about t960 to t2802) and passes only because it bought a
DartMonkey at t0. Items:
- E1 (engine, NOT mine, for the coordinator / the simulator owner): the native engine cannot fork a
  BoomerangThrower with the `hand` / `launch_mirror` flags; every seat whose opponent switches hand loses its lab
  from that tick. Not counted how many of the 87 seats this hits.
- E2 (engine, same owner): sporadic `NativeRequired ... UpgradeTower of an unknown tower id in a tick with a
  placement on that field` on `sell|place_chain` rows (DUDOFVR/0 t1830, DUEKHAP/1 t2094, t2106).
- C1 (mine): with no line table the priced live reaction waits for ever ("pi unpriced: no line table"): no
  recourse. Fix started: agent react-recourse (`wt/react-recourse`, from c8a3ba24): unpriced for
  `live_react_unpriced_ticks` (120) -> issued unpriced.
- An untracked scratch file `wt/fork-react/tools/_dbg_notes.py` was left by the agent (not committed).

c8a3ba24 against main: DUDOVLS/0, DUEKHUC/0, DUEKCRA/1 now pass; DUEKDTO/0 (riverside) newly fails V1 on economy
(lives 140 against P 130, FW near 6415 against 7491): to be read after line-deep. Still failing: DUDLYPA/1, DUAATBU/1,
DUEKUHP/0, DUDOBHC/1 (economy); DUDOHXT/0, DUEKWLF/1, DUDOPGU/1, DUEKFRG/1 (both).

## State at the hand-back (the harness asked for the report while two agents were still running)

- Nothing is merged to main. Main's code is still 75d5590 (76 seats).
- `line-depth` c8a3ba24: 78 seats, smoke passed at 79227f8b (not re-run after the merge of main and the one-line
  reaction-price edit). Ready to merge by the count; not merged because line-deep was to replace it.
- `line-deep` (`wt/line-deep`): changes A-D committed (3c7b04cc, 5c731ad2, 195c7c2f, bc5e18dc), then a correction
  round (global power lock from the engine state, failed stage-3 job = refused, hold while wait's stage 3 is not
  read, `lines_no_stage3_deadline`). Its agent was still running build, smoke and the three seats: UNVERIFIED.
- `follow-dl` 13853eba: done, smoke passed, digest-identical on two seats, not merged.
- `fork-react` ab475a83: 71 seats, not merged; needs E1 and the over-defence reading before a verdict.
- `react-recourse` (`wt/react-recourse`): agent still running its checks: UNVERIFIED.
- Not started: the danger trigger of the priced reaction (DUEKFRG/1); the per-seat reading of DUDOHXT/0, DUEKWLF/1,
  DUDOPGU/1, DUEKCRA/1, DUEKFRG/1 after the depth fix; the final smoke and 87-seat count on main.

## Open items (mine; not in OPEN_ISSUES)

- N1: the source of a second-view difference between wait and a row that differs only in bananas collected.
- N2: the weight of the stage-3 difference in a typed mix (w_nat against w1 x w_nat).
- N3: `player.py` `_follow` compares the lab's stage-1/2 V of the best row with the followed line's; it never
  reads a stage-3 value (same depth on both sides, but not the core's advantage).
