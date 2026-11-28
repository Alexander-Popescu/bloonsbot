# The kill forecast of p5m6 t8516 (236 forecast, 121 real): which input differs (Phase 5)

Scope: `docs/goldenPlan.md` Phase 5, the kill verdict logged at t8576 of `game_data/live_sessions/arena_20261128_p5m6`
(`game_data/bg/p5m6.log:423`). Code read: `bloonsim/decision_core/react.py` (`run` 180-337, `powers` 674-695, `kill`
1477-1709, `kill_holds` 1712-1736, `_answer` 1739-1804), `player.py` `_send` 1065-1093. Run 2026-11-28 on main
9537d34d with the untracked `tools/_kill_attrib.py` (forks of the probe's saved think state
`game_data/league/live_sim/btdb_20261128_174033_concrete_alley_Arena_m1/kill_8516.bin`, the think at t8523; our live
actions from the session's `act.jsonl` at their `event_tick`; his real actions from the trace's derived inputs,
`trace.dataset.extract`; every fork is `react.run`).

## 1. Result

The term is **his Tower Boost's moment**. `run(foe=True)` (`react.py:324-328`) fires every defensive power he holds
at the first chunk in which any sent bloon is alive on his side. In this state that is the fork's first chunk,
t8553: 450 ticks before the fork issues our first send (t9003) and about 1,050 ticks before his first lost life
(t9603). Improved Tower Boost lasts 10 s (600 ticks) and its next use in the fork comes 1,830 ticks later (A1's
second use, t10383), so in the fork the whole stream meets a board with no boost: the forecast with his powers
(222) equals the forecast with his powers switched off (230). In the match he fired it at t9016, 339 ticks after
our first send landed, while the stream was at his Apprentice.

Not the term: our send schedule (the live ticks in place of the fork's: 222 -> 225), his purchases (real in place
of modelled, the fork's schedule: 222 -> 219), the engine's data (section 4).

## 2. The forks (his lives lost; need 188; the match: 121)

All from the t8523 state, 25x YellowGroup1 regrow, our farm sold, Bloon Boost after the sends.

| id | our sends, sale, Bloon Boost | his purchases | his Tower Boost | he loses |
|---|---|---|---|---|
| A0 | the fork's (sale t8573, sends t9003-t9453, boost t9453) | modelled (`_answer`) | the fork's rule: t8553 | **222** (live row 236, probe 239 with the boost laid before) |
| A1 | **live** (9 sends t8677-t8851, sale t8921, 16 sends t8949-t9369, boost t9397, our Apprentice 0/1 t9042 and Chipper t9100) | modelled | the fork's rule: t8553 | **225** |
| A2 | the fork's | **real** | real t9016 | **219** |
| A3 | **live** | **real** | real t9016 | **130** (the match 121; 121 at t10053 in the fork) |
| B1 | the fork's | modelled | none (`foe` False) | 230 |
| B5 | the fork's | modelled | t9180 | 66 |
| B6 | the fork's | modelled | t9330 | 6 |
| B3 | the fork's | modelled | t9480 | 26 |
| B4 | the fork's | modelled | at his first lost life (t9603) | 58 |
| B2 | the fork's | modelled | t9630 | 71 |
| B7 | the fork's | modelled | t9780 | 147 |
| C3 | live | none | none | 332 |
| C4 | live | none | real t9016 | 183 (121 at t10053; the rest leaks later with nothing bought) |
| E1 | live | modelled | real t9016 | 95 |
| E2 | live | modelled | at his first lost life (t9243) | 13 |

- With the live stream: no boost, nothing bought 332; his boost at its real tick -149 (183); his real purchases a
  further -53 (130). The boost is the larger term and the only one the fork had at a wrong moment.
- A2 stays at 219 because a boost fired at t9016 is over (t9616) when the fork's stream, 326 ticks later than the
  live one, starts leaking (t9603): the boost counts only relative to the stream it is fired on.
- The damage moves from 6 to 147 with the boost's tick alone (B rows); a boost before the stream (A0) is worth 8.

## 3. Both sides of the fork against the match

Ours: the fork sells the farm at once (t8573) and issues from t9003 (`KILL_LAG` 450): 5 sends in the first chunk,
then one or two a chunk as his queue takes them, the last at t9453 (450 ticks), Bloon Boost in that chunk. Live:
first send t8677, 9 sends from cash, the farm sold at t8921 when the cash no longer paid a send (`_send`), the last
send t9369 (692 ticks), Bloon Boost t9397, 28 ticks after the last send, with every group still queued or on the
track. $850 of the kill's cash went to our own defence (t9042, t9100); all 25 sends still went. The round each
group entered in was not compared.

His: at the state he has Apprentice 2/1 at 75,83, farms 2/0 and 0/0, a Farmer, cash $880 (the trace's copy reads
$880 at t8480 and $940 at t8620: no lag at this moment), Improved Tower Boost with 1 of 3 uses spent. Real: farm
0/0 -> 1/0 t8537; Improved Tower Boost t9016; Apprentice 2/1 -> 2/2 t9387; new Apprentice t9996, 1/0 t10039, 2/0
t10080, sold t11202; Apprentice 2/3 t11257; no farm sold; first lost life t9867. The fork (A0): Tower Boost t8553;
farm sold and new Super Monkey t9303 (300 ticks after our first send); Super Monkey 0/1 t9354; Apprentice 2/2 t9405;
new Glue Gunner t9762, 0/1 t9813, 1/0 t10068.

## 4. The engine's data for his powers

`gd.powers["TowerPower_ImprovedBoost"]`: category Tower, count 3, MaxCooldown 30, MinCooldown 15, InstantUse, Self,
weapon `TowerPower_ImprovedBoost.weapon` ("attack speed +100 % for 10 seconds"). `powers` lists it for his side and
the engine takes it in every fork above (accepted `ActivatePower`); its effect in the engine is C3 -> C4 (332 ->
183) and A3 reproduces the match within 9 lives with it. `BloonPower_ImprovedBoost` (x1.4, 12 s) and
`SabotagePower_SellFreeze` are in `gd.powers` too; he used neither in rounds 8-12 (his uses over the match:
Bloon Boost t3001 and t13430, Tower Boost t5015 and t9016). This closes D2 of `KILL_ANSWER_MODEL_PHASE5.md` for
Improved Tower Boost; item 1 of its section 2 (the choice rule) is refuted (239 -> 248).

## 5. The principle and the change

**A power is used on the bloons it is needed against: the stream's target fires his defensive powers when the
stream costs him lives, not when the first sent bloon appears.**

Build (`bloonsim/decision_core/react.py`, `run`, the block at 324-328, nothing else):

- The condition `foe and r.sent_alive(1 - by)` becomes: `foe` and the target has lost at least one life in this
  fork (the target `him`: `hurt > 0`; the target `me`: `lost > 0`). The block moves below the two lines that update
  `hurt` and `lost` for the chunk (331-333), so the powers go in at the end of the chunk of his first lost life.
- `run`'s docstring sentence on `foe` ("as soon as the engine takes it while sent bloons are on his track") and the
  last sentence of `_answer`'s docstring are rewritten to the rule. `kill`, `kill_holds`, `_bait`, `_race`,
  `reserve` and the probe take it through `run`.

The trial ran this rule for his side by replacing `react.powers` in memory (no file changed), the probe's own
lines (`react_probe.kill_probe`):

| line | before | with the rule |
|---|---|---|
| p5m6 `--kill 8516 --take YellowGroup1:25:regrow:farms:boost` | 239, `kill_holds` True | **84**, `kill_holds` False (re-check: 63, False) |
| p5m6 `--kill 12981` | GUARANTEED KILL | GUARANTEED KILL (18x ZebraGroup1, 148 against 29, `kill_holds` True) |
| p4m2 `--kill 13352` | GUARANTEED KILL | GUARANTEED KILL (14x ZebraSpaced1 camo, 968 against 150, `kill_holds` True) |

## 6. What falsifies it

After the build, the same three probe lines: the first must print damage under 188 and `kill_holds` False (the
trial: 84; over 146 or a kill falsifies the rule); the other two must stay `GUARANTEED KILL`. The band 121 +- 25
is not met from below (84): the modelled purchases are worth more than his real ones (E1 95 against A3 130 on the
same stream and boost tick), a term on the safe side.

## 7. Open

| what | where | who |
|---|---|---|
| The rule is not his best moment: over the ticks tried the damage runs 6 (t9330) to 147 (t9780), the rule gives 58. A forecast at his best moment needs a fork per boost tick. | `run`, table B | coordinator decides after the build's three lines |
| The same block serves our side when his stream is at us (`BOT_POWERS`): the rule for our side was not run. | `run` 324-328, `reserve` | the Opus build: smoke check; coordinator reads `reserve` rows |
| `_bait` (he leaks past his bar unless he uses Tower Boost) runs on the same block; no bait row was run with the rule. | `react.py:1221` | coordinator |
| Which sent bloon was alive on his side at t8553 (his queue was 0) was not read. | the t8523 state | not needed for the build |
| p4m1 t16688 (his `TowerPower_LongBoost`, forecast 428 against 86) not run with the rule. | `KILL_ANSWER_MODEL_PHASE5.md` D4 | coordinator |
| `tools/_kill_attrib.py` is untracked and its cache of the derived inputs is in the session scratchpad. | `tools/` | coordinator removes or keeps |
