# Kill verdicts against a real defender: his answer in the kill's forks (Phase 5)

Scope: `docs/goldenPlan.md` Part 2 item 8 and Phase 5 step 4. The code read: `bloonsim/decision_core/react.py`
(`_answer` 1739-1804, `kill` 1477-1709, `kill_holds` 1712-1736, `run` 180-337, `answers` 566-671, `_spots` 519-556,
`powers` 674-695), parameters `bloonsim/decision_core/plan.py:57-95` (`KILL_MARGIN` 1.25, `KILL_FORKS` 12,
`KILL_LAG` 450, `RUSH_TICKS` 3600, `ANSWER_PACE_TICKS` 51, `KILL_FARM_SHARE` 0.7, `CHUNK_TICKS` 30, `NEW_SPOTS` 3).
Sources: `game_data/bg/p5m6.log`, `p4m1.log`, each session's `reading.md`, `tools/plan_log.py --kills`,
`tools/react_probe.py <trace> 0 --kill 8576` (run once, 2026-11-28, on main 735e2fbc).

## 1. Modelled answer against the real one

### p5m6 t8576, round 8 (concrete_alley; he: Apprentice, Farm, Super Monkey, Glue Gunner)

| | the fork (`p5m6.log:423`) | the match (`reading.md` section 2) |
|---|---|---|
| his cash, board at the verdict | cash $880 (the mirror copy), lives 150; Apprentice 2/1 at 75,83, farms 1-0 and 2-0, a Farmer | the same board (round 7 end row) |
| farms | sells the farm that pays $880 with his first order | sells none: both farms stand at the ends of rounds 8, 9, 10; by round 11 both are 2-0 |
| purchases, in order | new Super Monkey at 156,108; Super Monkey 0/1; Apprentice 2/2 at 75,83; new Glue Gunner at 154,200; Glue Gunner 0/1 | Apprentice 2/1 -> 2/2 (round 8); a second Apprentice, taken to 2-0 (round 9); the first Apprentice to 2/3 and the second gone (round 10) |
| lives he loses | 236 (226 without Bloon Boost); the start race: 208 after 1,320 ticks | 116 in round 9 and 5 in round 10: 121, alive on 29 |
| our sends | 25 from 450 ticks | 27 landed, issued t8637 to t9362 (725 ticks: each waited for its cash; our farm sold at t8875); Bloon Boost at t9387 |

- The fork spent more than he did (a farm sold, a Super Monkey bought) and stopped fewer bloons than he did with
  no farm sold and Apprentice purchases only.
- First real leak: after t9494 (round 9), at least 857 ticks after our first send. A latency error of the fitted
  median's size (not read; `_human().latency_q`, `react.py:1770`) is small against 857 ticks.
- Not read: the tick and price of each real purchase and whether he used Improved Tower Boost. The decision log
  holds them (`state.them.board`, `state.them.powers`, `bloonsim/live/declog.py:920-921`); `tools/plan_log.py`
  prints neither, and the trace has no action printer among the tools. A `plan_log.py --them T0 T1` (his cash,
  powers, board per record) is a 10-line addition.
- The probe on the trace (`react_probe.py ... --kill 8576`, think at t8583, his cash $880, 4 towers): `start: no
  kill`. Every row's answer there is `sells farm +$1,200 + Apprentice 3/1 at 75,83 + new Apprentice at 164,196 +
  new Apprentice at 76,148 + new Glue Gunner ...`: no Super Monkey in his list, and the farm sold pays $1,200, not
  $880. With that answer the nearest row, `47x YellowGroup1 $3,525, sells farm +$2,400`, does 135 damage (needs
  188); the match took 121. The probe did not reproduce the live row. Why his list differs between the live think
  and the trace's replay (his loadout as `his_towers`, or his board) is not found: defect D1 below.

### p4m1 t16688, round 16 (park; he: Buccaneer, Farm, Spike Factory, Engineer)

| | the fork (`p4m1.log:746`) | the match |
|---|---|---|
| his answer | sells a farm (+$2,400); Engineer 4/1; Buccaneer 1/3; Buccaneer 3/2; Engineer 4/2; Buccaneer 2/3 | sells both farms, buys no defence tier in rounds 16-17 (Buccaneer 3-2 appears in round 19); sends 7x RainbowGroup1 regrow ($3,850) at us |
| his cash | $1,180, 2 farms | round 16 start $1,180 (mirror copy) |
| lives he loses | 428 with Bloon Boost after the sends, 259 without, from 13 sends | 86, from 9 sends: the kill was called off at t17156 (`p4m1.log:797`) |
| ours | the race: we lose 0, his rush "6x LeadGroup1 camo regrow" | we lost 136 to his 7 Rainbow regrow |

- His real defence was weaker than the modelled one (no purchase at all) and the damage was still a third of the
  forecast. The answer's choice rule cannot be the cause here. What differs: 4 of 13 sends never went and (not
  read) the Bloon Boost; his power `TowerPower_LongBoost` (not read); the engine against his standing board
  (Engineer 4-0 and its sentries, Buccaneer 3-1 and 0-3). 9/13 of 259 is 179 against 86 real: about 2x is left
  after the call-off.
- The second error of this verdict is the race, not the damage: his counter-rush was forecast as 6x LeadGroup1
  camo regrow from $1,180 and cost us 0; he really sold both farms and sent $3,850 of Rainbow regrow. `_counter`
  and `_threats` (`react.py:1253`, `1273`) are outside this note.

### p4m1 t11064, round 10

Forecast 477, real 3. He bought a new Buccaneer 0-3 and an Engineer 3-0 then 4-0; the fork's list then held no new
towers (fixed since: `answers` group 4, `react.py:657-662`). Not a case against today's model.

## 2. Which term is wrong, by weight

1. **The choice rule (`react.py:1794-1795`, `max(..., key=lambda a: a.cost)`).** Costliest-first puts his money
   into a new base-tier tower of a type he has nothing of (Super Monkey 0/0, then 0/1) before the tiers of the
   tower that stands on his track. p5m6: with a Super Monkey first, 236; the probe's fork of the same position
   whose list starts with the standing Apprentice's tier and new Apprentices, 135 on a comparable send; real 121.
   This is the only term with a number behind it.
2. **The spots of his new towers (`_spots`, `react.py:537-545`).** `measured_spots` exists for our loadout's types
   on the bot's maps; for a type it has none of, the spots are that type's of `map_spots(gd, sd).defence`, else
   every type's defence spots of that map side, else the legal spot nearest the field centre
   (`C.SIDE_WIDTH/2, C.SIDE_HEIGHT/2`). They are his side's own spots, not ours mirrored. Whether 156,108 is a
   spot a Super Monkey covers the track from was not measured; rule R below makes it matter less (new towers
   come last).
3. **The engine against his board, his powers.** p4m1 t16688 leaves about 2x unexplained with no purchase of his
   in play. `run(foe=True)` fires every power of his that `powers` lists (`react.py:324-328`: `only` None for his
   side; category Tower or Track, Self targeting, `power_refused_now` None). `TowerPower_ImprovedBoost` and
   `TowerPower_LongBoost` are named only in `bloonsim/replay/format.py:161-162`; the engine applies a Tower power
   by its category from `gd.powers` (`bloonsim/match/powers.py:326`). Whether their data (factor, duration) is in
   `gd.powers` and matches the game was not checked: defect D2. His `SabotagePower_SellFreeze` (p5m6) is not in
   `DEFENSIVE_CATEGORIES` (`bloonsim/opponent/instant.py:69`), so no fork has him freeze the farm sale a kill is
   paid with: defect D3.
4. **The farm-sale share.** The fork sold a farm ($880) he kept; that only makes the fork's defence richer than
   his, so it is not a cause of the overestimate.
5. **The latency.** Small against the 857 ticks to the first leak (p5m6). Not measured.
6. **The bloons' travel and regrow.** Not measured here. The reading's replay of the whole p5m6 trace reproduces
   his lives timeline with his real purchases (`reading.md` section 5), so on that board the engine's regrow
   Yellows leak as the game's did.

## 3. The rule (R): his money goes into the towers he has before a new one

One principle, the bot's own (`CLAUDE.md`, project rules: "upgrades come before new towers"): **each order of his
is the costliest upgrade answer of a standing defence tower his cash pays; a new tower only when no upgrade
answer is affordable or left.** No round, map or opponent enters it.

Build (one line, `react.py:1794-1795`): the `max` key becomes `(a.group == 1, a.cost)`. `answers` already tags
each answer (`group` 1: a standing tower's next tier, its camo tier with the tier after it, its chain to the
nearest core tier, Strong, an ability; 4: a new tower; `react.py:631-662`). Nothing else changes: the pace, the
farm sale with his first order, the refused list, `used` (one order a tower or spot a chunk), the relisting.
`_answer`'s docstring sentence "Each order is the costliest answer of his list" is rewritten to the rule. `kill`,
`kill_holds`, `_race` and `_bait` take it through `_answer` with no change.

Cost: 0 forks, 0 wall time per think. No answer is forked or ranked by a new measure: `defend`, `retained` and a
pops-per-dollar table are not used. (A fork per answer is `defend`'s way and costs up to 12 forks a think inside
each kill fork; the fork's thinks for his side, `run(rival=...)` with `towers`, also make our side think with
his loadout, `react.py:267`, `298-301`. Neither fits `KILL_FORKS` 12.)

The margin: the true verdicts had damage 2.3x-6x his lives, the false ones 1.57x (p5m6 t8576), 2.9x (p4m1 t16688)
and 3.2x (p4m1 t11064). The ranges overlap, so no `KILL_MARGIN` separates them; the two high ones have causes
outside the margin (the call-off and the list without new towers). `KILL_MARGIN` stays 1.25 in this trial. If R
passes its test and a false verdict remains, the next single trial is `KILL_MARGIN` 2.0 (below every true case,
above p5m6 t8576), measured alone.

## 4. What falsifies R

Direct, on the two traces (each one run, `tools/react_probe.py <trace> 0 --kill T --take ...`):

- p5m6 `--kill 8576 --take YellowGroup1:25:regrow:farms:boost`: before the change it must print the live row
  (damage about 236; if it does not, D1 is fixed first and R is not judged). After: his answer starts with
  `Apprentice` tiers at 75,83 and the damage is under 188. Damage still at or over 188 falsifies R.
- p5m6 `--kill 12981` and p4m2 `--kill 13352`: still `GUARANTEED KILL`. Either gone falsifies R (it blocks true
  kills).

Then `tools/net.py test --groups a,c,d` against `wt/p5_c5/game_data/test/p5c5_main.json` (100 wins / 1 loss / 48
draws). The recorded-human seats do not answer our sends, so R moves only which kills start:

- expected: fewer kills start; a win that came from an early kill becomes a later win or a draw; wins at most
  100, losses at most 1;
- `humans_train|DUDODGU/0` (lost at round 14: a kill of ours with every farm sold while his rush arrived) is
  not worse: it ends at round 14 or later, or is no longer lost;
- falsified when: no seat's kill rows change (the choice term is not the one), or a loss is added, or DUDODGU/0
  ends before round 14, or wins fall by more than the count of seats whose first kill row changed.

## 5. Defects and what was not verified

| id | what | where | who |
|---|---|---|---|
| D1 | The probe's replay of p5m6 at t8583 lists no Super Monkey in his answers and a $1,200 farm sale; the live think at t8576 listed a new Super Monkey first and an $880 sale. Same commit range. | `tools/react_probe.py --kill`; `p5m6.log:423` | the Opus agent that builds R, first step |
| D2 | `TowerPower_ImprovedBoost` / `TowerPower_LongBoost`: data in `gd.powers` and the engine's effect against the game not checked; his power use in p5m6 and p4m1 not read. | `bloonsim/match/powers.py:326`; `declog.py:920-921` | open, coordinator assigns |
| D3 | His sabotage powers (Sell Freeze) are in no kill fork; a kill paid by a farm sale assumes the sale lands. | `instant.py:69`, `react.py:324-328` | open, coordinator assigns |
| D4 | p4m1 t16688: about 2x of the forecast is left after the call-off with no purchase of his: the engine against Engineer 4-0 sentries and Buccaneers, or his Long Boost. | `p4m1.log:746`, `reading.md` rounds 16-17 | open, coordinator assigns |
| D5 | p4m1 t16688: his counter-rush forecast ($1,180, Lead camo regrow, we lose 0) against the real one (both farms sold, 7x Rainbow regrow, we lost 136). | `react.py:1253` `_counter`, `1273` `_threats` | open, coordinator assigns |

Not verified: every real purchase's tick and price; the fitted latency's value; how he paid for a Super Monkey in
the live fork from $880 and an $880 sale (its price in the data was not read); `_spots`' result for a Super
Monkey on concrete_alley; regrow growth in a fork against the game beyond the reading's replay line. The brief's
`rank` function was not found in `decision_core` or `tools/ladder_lib`. No fork with R was run: R's effect on
p5m6 t8576 rests on the probe's Apprentice-first row (135), a different send from the live one.
