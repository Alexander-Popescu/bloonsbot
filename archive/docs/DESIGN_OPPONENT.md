# League opponent design: the reacting pro seat (2026-11-13)

Extends `docs/league/DESIGN.md` and changes `docs/PLAN_2026-11-12_LEAGUE.md` §3.1, §3.3, §7. Marks: **[read]** =
seen in code or data; **[estimate]** = not measured; **[unverified]** = could not be settled by reading. Nothing
here was run.

## 1. Diagnosis of the first league game (`DUDOWXK/0#0`)

**The recorded match [read: `matches.jsonl` line 138, `inputs/DUDOWXK.json`].** BFB Club, roadblock. The seat is
Dartcel (slot 0, left), the winner, 92-0 at round 9. His opponent Lyyzi sent nothing in rounds 1-3 and 5, and seven
`PinkSpaced1` ($294 in all, 21 Pinks) in round 4 (ticks 4467-4509, 5016, 5112).

| tick | what Dartcel did |
|---|---|
| 741-1217 | Banana Farmer, farm, one Dart Monkey, one Dart upgrade: defence $341 |
| 1730-2832 | 25 `RedGroup1` eco sends; farm upgrade (1840); second Dart upgrade (2628): defence $511 |
| 4327 | farm upgrade. Rounds 2 and 3 end with $511 of defence |
| 4671-5410 | after the Pinks: retarget (+204 ticks), Dart upgrade (+425), second Dart (5113) and two upgrades: defence $1,496. He still lost 39 lives (149 to 110) |
| 6599, 6798 | second farm and its upgrade (round 5); $803 in hand at round 6 |

**The league games [read: `check2.jsonl`, `check3.jsonl`].**

- Table core: 21 `RedGroup1` in round 3 (he lost 0), about 36 `BlueGroup1` ($1,520) in round 4 (he lost 65), 20
  more ($840) in round 5 (he lost 83, dead at tick 7443). All were chosen as economy sends (`eco.chain`), not as an
  attack.
- Search core: $500 of sends in round 2 and $300 in round 3; he lost 84 lives in round 3 and died at tick 4328
  holding $511 of defence and $1,058 cash.

**Cause: an open-loop seat, not a defect.**

1. His replay ran clean: 53 submitted, 53 accepted, 0 refused, 0 dropped, 2 deferred and both done. His cash and
   income per round equal the record's ($330, $374, $112; income 277). The cash rule dropped nothing.
2. His purchases landed at the recorded ticks. The $985 he spent in round 4 was his answer to 21 Pinks and arrived
   on schedule against about 36 Blue groups.
3. At 76 lives and falling he bought a second farm and upgraded it, because the record says so, and died with $803
   unspent. No player does that.
4. Side, loadout, spots and `game.py` are in order: the row matches the record wherever the boards had not yet
   diverged.

**How general.** Top-room players hold little and buy on sight. Winners' defence value [read: `reference.json`,
split `all`]: round 1 p25 $1 / p50 $450; round 2 $701 / $851; round 3 $851 / $1,201; round 5 $1,551 / $1,851. The
bot held $2,715 at round 3. In the fitted reaction data only 7.9 % of recorded defenders did not react to a rush;
the median first reaction came after 3.6 s (p25 1.35 s, p75 9.5 s) and the commonest type spent a median 65 % of
cash plus sellable farms [read: `defender_types.json`]. A seat that cannot react is unlike 92 % of recorded pros,
and any seat near or below the winners' median defence is exposed in rounds 2-6 to sends its real opponent never
made. Expect a large share of early league wins to be of this kind [estimate: a quarter to a half of seats].

## 2. The opponents

Three kinds, one mechanism. `opp_kind` is a field of the fixture.

### 2.1 `pro_reacting`: the default opponent for win and loss

`ReactingProPlayer(ProReplayPlayer)`: his recorded economy, build and sends as today, plus a defence that looks at
his own field. Everything he buys is from his own record while it lasts; the model decides only when and how much.

| step | rule | source of every number |
|---|---|---|
| Type | The defender type of this seat: the commonest `fit.rule_label` over `fit.rush_rows([rec])` rows in which he was the defender; no rows, or a tie: the room's most likely type | `opponent/fit.py`; `defender_types.json` `priors[room]` |
| Trigger | (a) our sends on his field form a rush by the dataset's own rule (waves at most 180 ticks apart, cost at least max($250, the sender's income)), read with `instant.RushDetector`; or (b) he loses a life while a wave of ours is on his field | `dataset_tables.RUSH_GAP_TICKS`, `RUSH_MIN_COST`, `RUSH_INCOME_MULT`; (b) is tested by §3 |
| Delay | One draw per threat from the type's latency cell for the round band and the threat class (`humanreact.threat_class`), seeded with `policy.stream(fixture seed, "league.react.<trigger tick>")` | `defender_types.json` `types[].latency` |
| Reading | At the reaction tick he clones the live match (`Rollout.clone()`), steps it until his field is clear (cap 1,800 ticks) with no new input, and reads the lives he would lose. None: he buys nothing and the threat closes | cap = `dataset_tables.RUSH_WINDOW_TICKS` |
| What he buys | His remaining recorded defence purchases (non-eco placements at his recorded spots, upgrades of non-eco towers), in recorded order, brought forward, up to the first one recorded more than 600 ticks after now (`BRING_FORWARD_TICKS`). A placement whose spot is held by a tower his record sells later is not brought forward, nor its upgrades (`SKIP_SPOT_SOLD_LATER`). If camo or lead bloons are on his field and nothing he has or brings forward pops them (`instant.field_props`, `instant.tower_pops`), the first recorded purchase that does, with its tower's earlier steps; if his record has none, the cheapest loadout tower that does (`policy.menu_for`). When the record has no defence purchase left at all: the type's menu (`policy.menu_for`: next tiers of the most invested tower, a new tower at the pro book spot) | his own inputs; `opponent/policy.py` |
| How much | Budget = the type's spend-fraction draw x (cash + sellable farm value in a burst that may sell). He takes the shortest prefix of the list that loses no more than 2 lives above what the whole budget would save, each prefix checked on a clone. Switches, off by default (2026-11-13: on, death agreement fell 0.10-0.23 in bands 6-20): `DEATH_ALL_IN` (a death reading, lives lost >= his lives: all his cash, the whole affordable list, no prefix search) and `SPEND_CLIP_Q` (the draw clipped to its 10th-90th percentile) | `types[].spend_fraction`; sellable = `policy._sell_menu` (farms first, never a tier-3 bank) |
| Free actions | Off by default (`REACT_POWERS = False`): his recorded power uses fire at their recorded ticks, none is brought forward or added. On: Tower Boost when the type fires it at this rush size (`DefenderType.fires_boost`), Red Hot Spikes and abilities when the type uses them; his next recorded use of that power is the one brought forward; without one, a new use (`instant.rhs_point` for the spot) | `types[].boosts / boost_rbe / spikes / abilities` |
| Sells | Only if the type sells, only on a death reading (`REACT_SELL_ONLY_ON_DEATH`), only as far as the chosen purchases need, in the first burst of a threat | `types[].sells` |
| Again | While the threat is on, a new reading and burst every `reburst_ticks` from cash only. The threat ends after `reburst_ticks` without a life lost | `types[].reburst_ticks` (461-530 ticks) |

**Sharing cash, no double-buying.** Bringing a purchase forward means setting that recorded input's tick to now
and handing it to the parent's own queue. It keeps its placement ordinal, so every later recorded input on that
tower (upgrades, targeting, abilities, a sale) still resolves, and it is bought once. A menu purchase equal to a
remaining recorded input (same tower and path) consumes that input. A tower the model sells is marked sold, so the
parent drops later inputs on it (its rule g).

**Economy under threat.** While a threat is on, his recorded farm placements and farm upgrades are held and
released, in order, when it ends (`FARM_GATE_LIMITED`, off by default until measured on its own: held only between
the threat's opening and its first burst, at most `reburst_ticks` past their recorded tick, `FARM_GATE_MAX_TICKS`).
A recorded farm purchase is never dropped for lack of cash; it waits. Recorded
sends keep the parent's rule (wait 10 s, then dropped): a forced spend costs him sends, as it does a real player.

**After the boards diverge.** His later inputs stay valid by construction: ordinals, not ids; purchases brought
forward are simply done; the rest run at their ticks under the cash rule. His economy falls behind the record by
what our rush forced him to spend, which is the effect the bot is meant to be paid for.

### 2.2 `pro_strongest`: the confirming opponent

The same player at the recorded extremes: delay = the 10th percentile of the same latency cell; budget = all cash
plus all sellable farms, whatever his type; Boost, spikes and abilities at once; a new reading every 60 ticks while
he leaks. It never decides a result by itself (§2.5).

### 2.3 `pro_recorded`: survival and economy

The open-loop seat stays for what it measures well: our economy and defence against a real build and send
schedule to his last input. It is not a win / loss game.

- His lives are raised by 100,000 at the start (the `fork/vulnfinder.UNBOUNDED_LIVES` device), so nothing we send
  ends the game. The row stores his lives without the offset and `opp_dead_tick` (information only).
- Score: 0 if the bot dies; else `0.5 + 0.25 x (1 - lives lost / starting lives) + 0.25 x E`, where E = the share
  of rounds from round 3 in which `b_income` is at least the winners' median income for that round
  (`reference.json`, `splits.all.lines.income`).
- Our sends are allowed (eco sends are our economy) and earn nothing beyond their income.

### 2.4 How a reacting game is scored (`scoring.final_score`)

| outcome | score |
|---|---|
| bot died | 0 |
| time ran out (his last input + 600 ticks) | by lives, as today: 1 / 0.5 / 0 |
| he died in a round band where the seat is not trusted (§3) | 0.5, listed as `kill_untrusted` |
| he died in a trusted band, and the confirm game (§2.5) is also a bot win | 1 |
| he died in a trusted band, confirm game not won | 0.5, listed as `kill_unconfirmed` |

### 2.5 The guard: every kill is confirmed against the strongest reaction

The measured weakness [read: `reports/tables-kill-truth.md`, plan of 2026-11-07 §3b T8]: the fitted defender model
over-predicts kills 3-4 times; a rush that kills every modelled branch really kills 26 % of the time (44 % in
rounds 11-15). The human responses the model lacked were repeated bursts (12 of 12 failures) and upgrades of the
tower just placed (9) [read: `reports/overkill.md`]; §2.1 has both, but it is unproven.

Rule: when the reacting seat dies, the runner plays the same fixture and seed once more with `pro_strongest`. Only
if the bot wins that game too does the fixture score 1; otherwise 0.5.

Why this and not a discount: a discounted win is still a win. Paired comparison rewards whichever version kills
more often, so the tuner would still be pulled toward rushing slow defenders, only more slowly. Confirmation
removes the pull: a kill that works only against a slow or under-spending defender earns the same as no kill. The
cost is one extra game per kill, and kills end games early. The strongest seat can only deny a win, never grant
one, so it cannot inflate the bot.

Report check from the replays: the bot's confirmed-kill rounds beside the recorded death rounds of the pool's
losers (`pool.death_round_q`: p10 / p50 of `final_round` over seats that lost by lives). A median confirmed-kill
round below the recorded p10 is printed as `OPPONENT SUSPECT`.

## 3. Validity of the opponent: pro against pro

No bot. For every pool record, three games on the recorded map, sides and loadouts, to the record's end, in the
league's own loop (`game.py`):

| run | slot 0 | slot 1 |
|---|---|---|
| A | reacting | recorded |
| B | recorded | reacting |
| base | recorded | recorded |

In A and B the reacting seat's own recorded reactions are **withheld**: his defence purchases and defensive power
uses inside a recorded rush window against him (`dataset_tables.rush_events`, first spawn to window end) stay in
his list for the model to bring forward; one it has not taken fires at its recorded tick (§3.1 item 2). The run
tests the trigger, the delay and the amount against sends a pro really made.

**Unit:** a seat in a round band (`dataset_tables.ROUND_BUCKETS`: 1-5, 6-10, 11-15, 16-20, 21-25, 26-30, 31+). A
seat is counted in a band until the first band where sim and record disagree on alive / dead.

| measure, per band | definition | pass |
|---|---|---|
| survive agreement | of the seat-bands he really survived, the share he survives | at least 0.90 |
| death agreement | of the seats that really died in the band, the share that die within 2 rounds of the real round | at least 0.75 |
| lives error | mean absolute difference of lives lost in the band (record `round_state` against the sim) on survived cells | at most 20 |
| spend ratio | median of (sim defence value at band end / the value rebuilt from his record at the same round) | 0.8 to 1.3 |
| not worse than base | survive and death agreement against the `base` run's | within 0.05 |

Reference: with a player's exact inputs the engine reproduced 0.92 of survivals and 0.94 of deaths
[read: plan 2026-11-07 T8]; the model cannot be asked for more than that. A band needs at least 30 seat-bands to
be judged.

**What the result does** (`game_data/league/validity.json`):

- A band is **trusted** when every line passes. League wins are trusted at all only when bands 1-5, 6-10 and 11-15
  pass. Until then the verdict runs on survival games and positions only, and no champion is named on wins.
- A seat is trusted in a band when the band is trusted and that seat reproduced its own record in it. The seat row
  gets `win_bands`. A kill outside them scores 0.5 (§2.4).
- Seats with no trusted band stay in the pool for survival games only.
- A failing band names what to fix: survive agreement low = the model under-defends; death agreement low or spend
  ratio above 1.3 = it over-defends.

### 3.1 Corrections after the first capped validity run (2026-11-12, coordinator)

The capped run (12 records, 36 games) showed the reacting seat under-defending: seats died early. Three causes
were in the rules above, not in the model's limits, and are changed:

1. **Delay.** One unbounded draw per threat gave 30-36 s delays while lives leaked. Every delay draw is clipped to
   the 10th-90th percentile of its latency cell, and a life lost to our wave while a reaction is pending redraws the
   delay from the same cell counted from that tick; the earlier of the two reaction ticks is used (a leak can only
   bring the reaction forward).
2. **Withheld purchases are delayed, not removed** (validity runs only). With eco streams counting as rushes, most
   of a seat's build fell inside "rush windows" and was withheld for the whole game; many of those purchases were
   made for the coming natural rounds. A withheld input fires at its recorded tick unless a burst brought it
   forward earlier (`WITHHOLD_RELEASE_CAP = 0`, 2026-11-13; before that: the recorded tick plus min(the type's
   50th-percentile latency, 600 ticks)).
3. **Inputs on a withheld tower** (upgrades, targeting, abilities due before the tower exists) are parked and
   released in order once the placement is accepted, instead of waiting 600 ticks and being dropped.

Judging: a line with no cells is "not judged"; a band is trusted when it has at least 30 seat-bands, the survive
line is judged and passes, and every other judged line passes. The base run (both seats as recorded) is the
simulator's ceiling; in the capped run it fell to 0.50 survive agreement from round 16, so late bands cannot be
trusted until the engine reproduces them (the bank-sale rule, `OPEN_ISSUES.md` item 23, is one known cause).

## 4. Changes to the league design (`DESIGN.md`)

- **§2 fixtures.** `{fid, seat, seed, opp_kind}`. `"<match>/<slot>#<k>"` (k below the weight) is `pro_reacting`;
  `"<match>/<slot>~s"` is `pro_recorded`, one per seat. The pool of 216 records and 432 seats gives 648 reacting
  and 432 survival fixtures. Still sorted by `sha1(fid)`, so any prefix is about 60 / 40.
- **§3 row** (`league-game/2`). `opp_kind` from the fixture; new `score_kind` ("win" / "survival"); `kill`
  `{round, tick, band, trusted, confirmed}` or null; `confirm` (the confirm game's result and digest);
  `survival` `{alive, lives_lost, econ_share, score}`; `opp_react` `{type, type_source, triggers, bursts, held_eco,
  sold, forks}`; `opp_dead_tick`. `score` is the final score of §2.3 / §2.4; `raw_score` keeps the old value.
- **§5 runner.** After a reacting game that ends in his death in a trusted band, the runner starts the confirm
  game (`--opp-kind pro_strongest`), stored in `games/<version>/<tier>.confirm.jsonl`.
- **§6 verdict.** No verdict without `validity.json`. The fast and full sequential tests run on the final scores
  of reacting fixtures only. New gate after each: on the common survival fixtures (at least 16) the challenger
  fails if its mean survival score is more than 0.03 below the champion's, or it dies in 2 or more fixtures where
  the champion lived. Champion 0: best mean final score on the first 24 reacting fixtures; ties by the mean
  survival score on the first 16 survival fixtures.
- **§9 report.** Section 2 split by `opp_kind`. New section "Opponent validity" (the §3 table per band, trusted
  seats per band, date of the run). New section "Kills": confirmed, unconfirmed and untrusted by round, beside
  `death_round_q`; the suspect flag. The loss reader is unchanged.

## 5. Plan text to paste

**§3.1, replace the table and the paragraph "Two limits of replay opponents" with:**

> | kind | what it is | what it measures |
> |---|---|---|
> | pro seat, reacting (the opponent for win and loss) | one player's recorded economy, build and sends, plus a defence that reacts to what is on his own field: at a delay and budget fitted on the recorded rushes, he brings forward his own recorded defence purchases until a simulated reading of his field holds. Winners' seats count double. | Wins and losses. A kill counts only in round bands where this seat reproduced its own recorded match, and only after it is repeated against the same seat at its fastest and most committed. |
> | pro seat, as recorded (survival and economy) | the same inputs open loop; his lives cannot end the game. | Whether we survive his real sends to his last input, the lives we lose, and our income against the winners' range. Never a win. |
> | pro positions | unchanged | unchanged |
>
> The opponent itself is checked on real data before any win is trusted: every recorded match is replayed with one
> seat reacting and the other as recorded, and the reacting seat must end where the real player ended (survive what
> he survived, die where he died, similar lives and spend), by round band. Bands and seats that fail are used for
> survival games only. Design: `docs/league/DESIGN_OPPONENT.md`. More replays widen the pool, the reaction fit and
> this check.

**§3.3, replace item 1 with:**

> 1. **Wins against reacting pro seats**, the promotion criterion. A kill counts when the seat is trusted in that
>    round band and the kill is confirmed against the strongest reaction; otherwise the game counts half.
>    **Survival games** against recorded seats are a gate: a challenger that survives less, or keeps fewer lives
>    and less income than the champion on the same fixtures, is dropped.

**§7, replace the M0 and M4 rows; add to M1:**

> | M0 | (text as now, with:) pro seats selectable as league opponents in two kinds, reacting and recorded; the opponent validity run (pro against pro) and its table. | the validity table exists and names the trusted round bands; table V2 and the search core have each played the same 40 fixtures (24 reacting, 16 survival); `REPORT.md` exists; champion 0 is named on trusted wins, or on survival scores if bands 1-15 are not yet trusted; throughput is written into this file |
> | M4 | Whatever the validity table shows the reacting seat lacks (a fork-searched best response, reactions fitted per map); on the owner's go, the overnight harvest; lists C and D. | every round band is trusted; every C and D line reads "yes"; pool size grown and reported |

M1 "done when" gains: "the report shows the opponent validity table and the kills table".

**§7.1 item 5 becomes:** "The champion wins a clear majority against reacting winners' seats, kills confirmed, with
no map below half, and survives at least as often as the winners did against the recorded seats."

## 6. Build briefs

All: no tests; no edits outside the listed files; command shapes of `CLAUDE.md`; stop and hand back at a design
question. Base branch `league`.

**R-A, the reacting seat** (first). New `bloonsim/league/reacting.py`; edits in `bloonsim/league/game.py` and
`row.py`.

- `KINDS = ("pro_reacting", "pro_recorded", "pro_strongest")`
- `seat_type(rec: dict, slot: int) -> tuple[DefenderType, dict]` (§2.1 "Type"; a `fit.rush_rows` row's defender is
  `dataset_tables.rush_events(rec)[row["idx"]]["defender"]`; the dict is the evidence: labels, n, source).
- `lives_lost_if(rollout, slot: int, actions: Sequence, cap_ticks: int = 1800) -> int` (clone, submit, step in
  60-tick chunks until his field and incoming queue are empty).
- `class ReactingProPlayer(ProReplayPlayer)`: `__init__(self, *, slot, gd, dataset, match_id, side, seed: int,
  strongest: bool = False, withhold: bool = False)`; `bind_match(self, rollout, slot)`; `reset(info)`;
  `act(obs)` (trigger, delay, reading, burst, hold and release of farm inputs, then `super().act(obs)`);
  `stats()` = the parent's plus `"react"`.
- `game.py`: `make_opponent(fixture, gd, slot, dataset) -> player` by `fixture["opp_kind"]` (default
  `pro_reacting`); for `pro_recorded`, add 100,000 to his lives after `new_state` and subtract it in the row;
  `--opp-kind` on `main` overrides the fixture.
- `row.py`: the fields of §4, `SCHEMA = "league-game/2"`.
- Not to touch: `players/pro.py`, `opponent/`, `decision_core/`, `lab/`, `pool.py`.
- Shows it works: `python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/league.py game --fid "DUDOWXK/0#0"
  --version worktree --tier fast --out "<main>/game_data/league/smoke/react1.jsonl"`: the row has `opp_kind:
  pro_reacting` and at least one `opp_react.bursts` entry.

**R-B, validity** (after R-A). New `bloonsim/league/validity.py`; one line in `tools/league.py` (`"validity":
"validity:main"`).

- `run_match(rec: dict, mode: str, dataset: Path) -> dict` (`mode` in `("A", "B", "base")`; two replay players in
  `game.py`'s loop; per-round lives, defence value and alive for both seats).
- `recorded_rounds(rec: dict, slot: int) -> list[dict]` (lives from `rec["round_state"]`; defence value by
  `reference.board_value` on the board rebuilt from his inputs up to each round start).
- `measure(results: list[dict]) -> dict` (§3 table per band, per-seat `win_bands`).
- `main(argv)`: `--limit N --workers W --out FILE`; writes `validity.json`; prints the band table.
- Not to touch: `reacting.py`, `game.py`.
- Shows it works, the one capped run: `... tools/league.py validity --limit 12 --workers 4` (36 games, no bot;
  expected 2-6 minutes [estimate]; stop it at 10 minutes and report).

**R-C, fixtures and scoring** (beside R-A). Edits in `bloonsim/league/pool.py`; new `bloonsim/league/scoring.py`;
`report.py` on its own branch.

- `pool.schedule` and `pool.fixture`: the two fixture forms of §4 with `opp_kind`; `build_pool` adds
  `death_round_q` and, when `validity.json` exists, each seat's `win_bands`.
- `scoring.survival_score(row: dict, reference: dict) -> dict`; `scoring.final_score(row: dict, confirm: dict |
  None, pool_seat: dict) -> dict` (`{score, kind, kill}`); `scoring.needs_confirm(row, pool_seat) -> bool`.
- `verdict.py` and `runner.py` (M0-C, not built yet) call these three and nothing else for scores; if they exist
  when this task starts, replace their reads of `row["score"]` and add the survival gate of §4.
- `report.py`: the three report changes of §4.
- Shows it works: `... tools/league.py pool` prints both fixture counts; `... tools/league.py report` runs on the
  smoke rows.

## 7. Open points, with defaults

1. **Raising his lives on the C++ core** [unverified]. Default as designed; if it fails, a recorded-seat game ends
   at his death and scores 0.5.
2. **`Rollout.clone()` inside a running game** (cost, and that the live digest is untouched) [unverified].
   Default: clone. Fallback: no reading; he bursts the whole budget at every trigger.
3. **The leak trigger (b)** is the one rule with no fitted table. Default: keep it; §3 tests it on the sub-rush
   sends pros really made (the seven Pinks here).
4. **Number of bursts.** The fitted median is one re-burst. Default: unlimited while he leaks, because our sends
   need not stop; §3's spend ratio shows if that over-defends.
5. **Per-seat type from few rows** (this seat has none: its opponent's sends were below the rush threshold).
   Default: the room prior's top type.
6. **Pass levels** (0.90 / 0.75 / 20 lives / 0.8-1.3) are set from the oracle figures, not measured for this
   loop. Default: as written; revisit once after the first full run, then freeze.
7. **A constant eco stream that he holds.** By design the reading says "holds" and he buys nothing. If §3 shows
   seats bleeding slowly to streams they really survived, lower the 2-life tolerance to 0.
8. **Sends far outside what pros sent** (36 Blue groups in round 4) are not covered by §3; the confirm rule is the
   only protection. Default: the report prints the share of bot rushes outside the recorded cost range for their
   round (`send_model.json`).
9. **Full validity run**: 216 records x 3 games, no bot; 10-25 minutes on 8 workers [estimate]. The coordinator
   runs it once after R-B and again whenever replays are added or `reacting.py` changes.
10. **If "strongest" still dies where pros lived**, replace its purchase list by the fork-searched catalogue of
    `opponent/instant.py` (`reaction_catalogue`); planned in M4.
