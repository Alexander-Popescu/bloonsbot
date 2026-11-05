# Decision layer overhaul plan (2026-11-05)

Source: E10 match 6, glacier, loss round 18 (0 vs 111 lives), session `game_data/live_sessions/e10_match6/`
(`dec.jsonl.gz` 434 decisions / 10,745 forks, `act.jsonl`, trace `btdb_20261104_224338_glacier_Arena_m1.btrace`),
match 5 (`e10_match5`, ying_yang, win r21) for comparison. Behaviour `pro` (hash aabb18cf…), preset `default`,
line `pro/_pool/BananaFarm+Bloonchipper+MonkeyAce` (a pool line, `map_name ""`: not a glacier line), powers
MonkeyGlue / EcoBoost / ImprovedBoost (no Tower Boost). Offline checks below rebuild positions from the trace with
`live.importer.Importer` (the live bot's own state source) and fork them with the shipped kill finder.

## 1. Findings

**(a) Farms.** One farm all match. Placed t1125 (r1, $1,000, book spot (24,20)); sold t1583 (r2) by the reaction
`react sell gate sell_buy: rush on the field, cash 260 short of 1035: sell 1` (value $880, 0 bananas) to fund five
Dart upgrades (0-0 -> 3-2, $1,035) against his `BlueSpaced1 x9 ($225)`; the event think's fork said
`6xBlueSpaced1|allout: dead`, the scan `loses 88 of 148` (trace: 4 lives lost, all at t1502-1750 before the sale's
purchases landed at t1855+). The sale passed `farm.sell_before_payback=false` because the fork called the send
lethal. No farm again: line steps 1 and 3 (`upgrade:t0`) referenced the sold farm and stayed the open line step
from t1307 to t8824 and t8824 to t13153 (step 2 Ace and step 4 Bloonchipper were bought as fix plan prefixes
`fix:plan:2`, `plan:4`); the second farm step (8, min_round 5, min_cash 1,513) never became current, so
`farm.last_place_round` / `tier_before_next` never fired. Cash sat at $1,772 (r9), $2,776 (r14), $3,911 (r16) with no
economy purchase. Match 5 is the same pattern: farm sold t3419 (r4) by the same gate, next farms at r20.

**(b) Ace.** Placed t5817 at (30,18) -> (32.6,17.2), the top-left corner of the left field, as the fix `plan:2`
(line step 2, book `pro` has no MonkeyAce spot on glacier). `players/scripted._tower_range("MonkeyAce")` = 0.0
(the Ace has no `TargetRange` weapon: `gd.resolved("MonkeyAce").weapons == []`), so `SpotPlanner.choose(...,
"coverage", rng=0)` scores every cell 0 and returns the first legal grid cell. In the rebuilt state the plane sits at
(-25,-27) / (-27,-52) / (-15,41): its pattern is off the field. The Ace (1-1 by r15) was the loadout's MOAB tower.

**(c) Rushes sent.** Two kill orders, 0 lives taken.
- t10046 r9 `20xBlackSpaced1+4xWhiteSpaced1|human|boost:first` $1,560, kill@9804 fork 4480: `kill 111/111, leak
  t11147, death t12028`, reactions income/powers/sell_buy all `kill` ("robust"). Schedule: 5 sends at 11-tick gaps,
  then one every 144 ticks (the set's cooldown): a 45 s drip. Execution: 24 sends issued over 2,992 ticks
  (t10046-t13038, 50 s); the actuator dropped 7 Black + 2 White as `superseded`, so 14 Black + 2 White reached the
  game. His lives 111 throughout r9-r12; his field never held more than 45 bloons. Offline on the trace-built
  position (t9804, his board Chipper 2-2 x2, 1-2, Ice x2, Sniper 1-1, cash $578): the same plan is `kill` with no
  reaction, with `sell_buy`, `income` (it buys IceTowers), `powers`; held only by the joint set (103/111). The
  no-rush fork of the same frozen board holds 60 s. His real answer: Chipper 2-2 -> 2-3 in r10, Engineer 0-2 in
  r11, Engineer 2-3 + 3 sentries in r13. The fork's defender buys the cheapest thing; the human bought the right
  thing, early. Known before the match: D9 kill precision 1 tp / 22 fp (`PRO_YARDSTICK` §9-10: 0.04-0.06).
- t14697 r14 `6xZebraSpaced1+c+r|human` $2,970 (fork 7194: kill, income/powers/sell_buy kill; joint set held at
  91/111). 4 of 6 sends dropped `stale: 5.50 s behind its paced time`; 2 zebras went out ($250), 0 lives.
- Not a kill order but the biggest spend: `eco:PinkGroup1` x50 in r17 ($4,500: cash $3,803 -> $143) and x24 in r18
  ($2,160), $1,440 of it after the scan forecast our death. Income +180 for $4,500.

**(d) Rushes never tried.** Wide offline search (human+allout spacing, 12 pairs, 80 forks, variants on, our real cash)
on the trace positions: r15 t15941 ($2,960) best `11xCeramicSpaced1|boost` fragile (income held, powers held),
`17xLeadGroup1|boost` fragile (sell_buy held); r17 t17834 ($3,803): `3xCeramicSpaced1+c+r|boost` fragile (his
LongBoost holds), `14xCeramicSpaced1` held by sell_buy, `21xLeadGroup1` unresolved, `34xZebraSpaced1` held by
sell_buy; no plan robust. Under the shipped engine + defender model no winning rush existed from r13 on; given (c),
the same model is what we cannot trust. The live lattice never forked a regrow ceramic / rainbow or camo lead
before r15 (`variants: 2` only after a near-kill), and a MOAB of ours only from t19485.

**(e) His MOAB.** Queued in his send panel by t19209 (`scan: field 9 bloons RBE 55 +1 waves queued; the board loses
146 of 146 (dead at t20555)`), spawned t19789, leaked t20556 for 146 lives, never popped (trace: type 4096 alive
t19820-t20540). Our cash t19209 $770, t19838 $1,745. Scan search t19429/19542/19778/19838/19900/20031/20120/20183/
20298/20385/20480: `no purchase beats none (146 lives, dies) [40 forked; best: power:MonkeyGlue $0: dead,
up:DartMo#7495.0->10 $90: dead ...]`: the table is capped at cash on hand and 1-2 steps; the MOAB-popping buys
(Bloonchipper 2-1 -> 2-3 $2,050, Dart 3-2 -> 4-2 $1,900, Ace 1-1 -> 3-1 $2,300) were above $1,745 only because
$1,440 of pinks went out during the lethal forecast (`eco.in_danger=true`, `eco.floor=true`). Powers: MonkeyGlue 1
use (forked: dead), ImprovedBoost 2 (offensive), EcoBoost 0: no defensive power in the loadout. The threat think
forked a MOAB plan for the first time at t19350 (`1xMOABSpaced1|allout none -> broken lost=10`), although his cash
afforded it from t18537 ($1,975) and the pro profile at round 18 is Blimp 56 of 108 rushes (rate 0.675, p50 $2,100).
Its hypothetical MOAB (spawn t20390) took 10 lives; the real one took 146.

**(f) Budget and latency.** 434 decisions in 341 s (one per 47 ticks); decision think p50 10.6 / p95 30.6 / max
104.9 ms; background thinks 236 (kill 130, threat 71, scan 28): run p50 412 / p95 1,189 / max 3,256 ms, 9 late, 10
time-stopped; pool 8 workers, fork time 465 s of 2,728 worker-s (17 % busy), 26 % speculative jobs wasted. Enactment:
submit -> input p50 656 ms, p95 12.8 s, max 17.9 s; 84 of 224 SendBloons dropped (81 superseded, 9 stale), 6 of 35
upgrades dropped. The compute was never the limit; the verdicts and the send pacing were.

## 2. Structural causes

1. **The kill fork's defender is an abstraction.** A frozen board plus "cheapest legal upgrade / cheapest tower"
   reactions. It dies to a 45 s drip that a human with the same board and cash held without a life lost. Robustness
   = survives those abstractions, so "robust" is a 4-6 % claim (D9) and the live gate ships it as an order.
2. **A rush is a schedule the game and the actuator do not honour.** The lattice spaces sends by the set cooldown
   (144 ticks for BlackSpaced), so a 20-send "rush" is a drip; the actuator then drops kill sends as `superseded` /
   `stale`. The fork's rush and the real rush are different objects.
3. **The two scans spend less than the eco.** The survival scan forecasts death correctly and searches a table
   capped at cash on hand, 24 cheapest candidates, 1-2 steps; the eco rung keeps sending through the forecast
   (`eco.in_danger`, `eco.floor`, `above_fix_hold`). No reserve exists for the round's known rush class.
4. **The threat lattice is 12 plans ordered by prior, the field scan ignores his cash.** A $1,500 MOAB he could
   afford for 13 s of round 17 was never a threat plan; the scan only reacts once the wave is queued.
5. **Economy is a line, not a policy.** One pool line; steps bound to tower refs die with the tower; the farm rules
   gate line steps that never come; the sell gate trusts a fork's "lethal" word for a $225 send.
6. **Placement has no geometry for aircraft** (range 0 -> corner) and no glacier book for the Ace.
7. **The power loadout has no defensive power**; the scan's power path had nothing to fire.
8. **No verdict is checked against reality after a match.** `match_reading.py` classes the loss as perception; the
   false robust kill of r9 and the pink spend during the lethal forecast are visible only by hand.

## 3. Target design

- **Two always-on scans on the real engine against his actual board / cash / powers.** (1) Kill scan: every decision,
  our cash + payouts within the burst window, against his imported board; a kill counts only if it survives the
  **pro response set**: the N (>= 4) purchase sequences pros made against that rush class with his loadout at his
  cash (from `humanreact` / the 285-match dataset), each executed in the fork with lookahead, plus his powers and
  abilities; rush = a burst whose sends fit the queue within the human gap window, never a cooldown drip. (2) Survival
  scan: his queued and spawned sends + the natural round + the pro profile's p50 plan for the next round at his cash;
  candidate table = every legal 1-3 step purchase within cash + income over the window + eco sell value (sale only
  with a rush on the field), ranked by damage class of the forecast's leaker; powers and abilities in the same search.
- **Cash rungs:** defence need (scan) > reserve for the profile's p50 threat > kill order > farm policy > eco.
  Eco never runs during a lethal forecast or above the reserve.
- **Rush search wide within budget:** fractions to 1.0 of available cash, families regrow (zebra / rainbow /
  ceramic), camo lead, MOAB + regrow, large single families; dearest member of each family first in a second stage;
  variants forked without a near-kill precondition; 80 forks / 3 s per decision is affordable (17 % pool use today).
- **Send execution = the plan:** a kill order's sends go at the fitted ticks, never superseded; a schedule that slips
  > 3 s is cancelled whole.
- **Farm economy as the pros do it:** farm #1 at r1 only behind the pro-p50 r2-3 defence, tier 2 by r5, #2 at r6, #3
  at r8-9, kept unless the no-fix forecast is lethal; line steps re-bind or drop when their tower is gone.
- **Placement by coverage on the real map:** aircraft patterns scored by track length under the pattern; a legal
  spot on glacier for every loadout tower; no first-cell fallback.
- **Verdict truth after every match:** kill orders and scan forecasts vs recorded lives, automatically.

## 4. Work breakdown (file-disjoint agent tasks; each acceptance test < 5 min, unit tests only, AGENT_RULES.md)

| id | task | files | acceptance (positions = trace + tick) |
|---|---|---|---|
| T0 | `trace/position.py`: `state_at(trace, tick)` via `Importer` with `local_slot` cleared (native config); named positions m6:t1583, t9804, t14576, t17834, t18537, t19209, t19838; m5:t3419, t22690 | `bloonsim/trace/position.py`, `tests/decision/_live_positions.py` | each rebuilt < 10 s; boards equal the decision log's `state.them.board` |
| T1 | kill truth harness: for a logged kill order, fork on T0's position (a) frozen, (b) his recorded inputs replayed over the fork window; report lives and the first divergence | `tools/kill_truth.py`, `bloonsim/live/predict.py` (kill rows) | m6 t9804 black plan: (a) kill, (b) held 0 lives; names Chipper 2-3 as the saving purchase |
| T2 | pro response defender: reaction set = pros' purchase sequences vs the rush class for his loadout at his cash (humanreact data), lookahead-forked; robust = survives all; drip detector: a plan whose sends span > the human burst window is not a rush | `decision/killfinder.py` (reactions), `decision/humanreact.py` | m6 t9804 and t14576 plans not robust; D9 23 false kills: >= 15 flip; kill precision reported |
| T3 | lattice width: fractions to 1.0, regrow / camo / MOAB+regrow families, big-first second stage, variants unconditional; budget 80 forks | `decision/rushes.py`, `decision/thinks.py` (kill prep) | m6 t17834 $3,803: lattice has regrow ceramic, regrow rainbow, camo lead, MOAB+regrow plans; search < 3 s; per-reaction verdicts logged |
| T4 | burst execution: kill sends never superseded / stale-dropped; slip > 3 s cancels the order whole; eco sends only are superseded | `bloonsim/live/actuate.py`, `bloonsim/live/enact.py`, `decision/burst.py` | replay m6 `act.jsonl`: 0 kill sends dropped; r9 order either 24 sends in <= 45 s or cancelled before send 6 |
| T5 | survival scan table: all 1-3 step purchases within cash + window income + eco sell value, damage-class ranked; eco frozen while the forecast loses > max_loss (no in_danger / floor exception) | `decision/vulnfinder.py` (scan_fix), `decision/player.py` (`_defence_candidates` scan path), `decision/actions.py` (eco rungs) | m6 t19209 with the pinks unsent ($3,185 by t19838): a holding purchase found (fork-verified); 0 eco sends after t19209; m6 t1583: chosen fix cost <= 3x the send's RBE value |
| T6 | threat reserve: Blimp family in the threat lattice whenever the profile share >= 10 % and his cash affords it; reserve = cheapest holding defence for the profile's p50 plan, held above eco | `decision/threats.py`, `decision/rushes.py` (threat lattice only), `decision/actions.py` (reserve rung) | m6 t18537: a MOAB plan among the 12; r17 eco stops at the reserve (no $4,500 pinks) |
| T7 | farm policy: steps bound to a sold tower drop / re-bind; farm #1 only behind the pro-p50 r2-3 defence; eco sale only on a lethal forecast or > 40 lives with the cheapest holding set; re-place within the pro window | `decision/player.py` (line steps, farm rules), `decision/reactions.py` (`gated`) | m6 t1583: farm kept, defence <= $400; replay to r9: second farm bought; m5 t3419: farm kept |
| T8 | aircraft coverage: `tower_range` for MonkeyAce = pattern radius; coverage integrates the pattern over the track; no zero-range fallback; glacier Ace spot | `bloonsim/maps_ai/spots.py`, `players/scripted.py` (`_tower_range`, `_choose_spot`) | glacier left Ace spot covers >= 60 % of track length; assert range > 0 for every loadout tower |
| T9 | power loadout with Tower Boost (lobby selection, dry run) | `bloonsim/live/lobby.py`, `decision/loadouts.json` | dry-run screenshot shows the three configured powers |
| T10 | match reading §7 "verdicts vs reality": kill orders predicted vs recorded, scan forecasts vs recorded lives, eco $ during lethal forecasts | `tools/match_reading.py` | on m6: r9 false kill row, t19209 true forecast row, $1,440 eco-in-danger row |

## 5. Order

T0 first (everything tests on it). Then T1, T4, T8, T9 in parallel (independent of the finders). Then T2, T3, T5,
T6, T7 in parallel (file-disjoint as listed; T3 and T6 both touch `rushes.py`: T6 edits the threat lattice function
only). T10 last, before the merge. One coordinator run of `tools/pro_positions.py score` after the merge (kill
precision, vulnerability recall) is the only non-unit measurement.

## 6. Measure in match 7

- Kill orders: count, each with predicted vs recorded lives taken (target: none below 50 % of predicted, or none sent).
- Kill sends dropped by the actuator: 0; first-to-last send of an order <= plan + 3 s.
- Eco dollars spent while the survival scan forecast > max_loss: $0.
- Farms: >= 2 at tier >= 2 by round 10, or a logged reason per round; farm sales: 0 unless the forecast was lethal.
- Ace (any aircraft): track coverage of the chosen spot >= 60 %.
- His queued MOAB-class send -> our first MOAB-popping purchase or power: < 3 s; lives lost to it < 30.
- A MOAB-class threat plan forked before his cash affords it, every round from 15.
- T10's section present in the reading with 0 unexplained false kills.
