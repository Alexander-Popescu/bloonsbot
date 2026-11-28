# Phase 5: our cash / lives, real game against the simulator's replay (2026-11-28)

Measured with `tools/exact_own_field.py` and two throw-away probes (same replay as that tool, `trace.diff.run_diff`
with `observe`, printing per frame our real / sim cash, both fields' tower RNGs, the derived inputs and the raw
collect tasks of the frames). Three separate faults. None is a price, a payout value or an income constant: every
send price, banana value ($60 per pickup of a 1-0 / 2-0 farm) and income payout agreed in all frames read. Two
faults are in the input derivation of the replay (`bloonsim/trace/inputs.py`), one in the engine
(`bloonsim/engine/tasks/special.py`).

## Summary

| # | session | first tick | size | lasts | cause | state |
|---|---|---|---|---|---|---|
| A | `arena_20261128_p5m5` | RNG t5264, cash t5919 | sim -$60 (one banana never collected), then 9 refused inputs | to the end | tower reseed applied before a tower placed in the same tick | confirmed (RNG numbers); the link RNG -> missed pickup is likely |
| B | `arena_20261128_p5m4` | t12293 (1 frame), t12825-12835 (11 frames) | sim +$60 | heals | a derived cursor sample claims a pickup the game did not claim | confirmed |
| B | `arena_20261127_p1m2` | t10126-10166 (41 frames) | sim +$60 | heals | same signature as B, the sample itself not read | likely |
| B | `arena_20261128_p4m1` | t26339 (given) | sim +$60 | not measured | not run | could not determine |
| C | `arena_20261128_p5m1` | t2372 (1 frame) | lives real 148, sim 150; equal (148) from t2373 | heals | Cobra player damage applied one tick late on the victim's own client | confirmed (amount and floor agree, the tick differs) |
| - | `arena_20261128_p3m1` | last tick | `income_timer` only | - | not read | could not determine |

## A. p5m5: the round-start reseed misses a tower placed in the same tick

Numbers (`btdb_20261128_163835_dungeon_Arena_m1.btrace`, our slot 1):

* Derived inputs at tick 5263: `HostRoundScheduled(round=6, ...)` by player 0 and our
  `PlaceTower(MonkeyApprentice, 79.93, 175.98)` by player 1. Both show in frame 5264.
* Frame 5264, tower RNGs (the reseed sequence from 1 is 16807, 282475249, 1622650073, 984943658):
  * real: his Apprentice 16807; ours in vector order: new Apprentice 282475249, old Apprentice 1622650073,
    BananaFarm 984943658. The new tower is in the walk, first of our field.
  * sim: his Apprentice 16807; old Apprentice 282475249, BananaFarm 1622650073 (the new Apprentice shows
    282475249 only because the RNG sync of `trace/diff.py:763-771` copies its first real value).
  * So the sim reseeded with our field holding two towers: the reseed ran before the placement. In the game the
    placement came first.
* Consequence: our farm's RNG is one step behind the game's from t5264 on (`towers[2].rng`, 3,033 frames). The
  farm RNG places each banana (`engine/collectables.py:187 _spawn_motion`, `:102 draw_unit`).
* Cash: t5649 real 85.1 / sim 25.1 for one frame (the pickup paid one tick late in the sim), equal at t5650.
  t5919 real 122.1 -> 140.1 (pickup +60, send -42), sim 80.1: the pickup is not collected in the sim and never is.
  This is the lasting -$60.
* From there: t5999 and t6041 `BlueGroup1` $42 refused (sim cash 38.1), income 1.7 then 3.4 below the game's,
  t8961 farm $1,100 refused, and the other six refusals of the list (no_such_tower x3, Rainbow x2) follow from the
  missing farm. Round-end cash real / sim: r5 44.1 / 64.7, r6 1,325.3 / 1,332.3, r7 391.7 / 1,485.1.

Cause in code:

* `bloonsim/trace/inputs.py:926` stamps `HostRoundScheduled` with player 0; `inputs.py:961` sorts the derived
  inputs by (tick, player, ...); `match/match.py:447 apply_pending_actions` applies in (tick, player, seq) order.
  With us as slot 1, the reseed (`match.py:1055 rounds.spectator_reseed` -> `engine/towers.py:726
  reseed_all_towers`) runs before our same-tick `PlaceTower`.
* The reseed walk order itself (`side.towers`, the draw-sorted vector, `towers.py:437`) is right: the sim lists the
  new Apprentice first, as the game does.

Fix (derivation only, no engine file):

* `bloonsim/trace/inputs.py:920-928`: for a message at tick `t`, stamp the `HostRoundScheduled` with player 1
  instead of 0 when frame `t` holds a tower that is not in frame `t-1` and whose RNG is a reseed value with no
  draw (`msg_scan.table.get(rng)` is `(j, 0)`; the scan already keeps `msg_scan.rngs[t]` keyed
  `(slot, vector index, tower id)` and `msg_scan.rngs[t-1]`). Otherwise player 0 as now. The message is added
  after every frame-derived input, so with player 1 it is the last input of the tick (`inputs.py:961` sorts on the
  insertion index last). `_do_host_round_scheduled` does not read the player.
* Evidence: the three RNG values above. One case only; a tower placed in the same tick as the message but after it
  (new tower's RNG off the sequence) keeps the present order by this rule.

Likely, not confirmed: that the farm RNG shift is what makes the sim miss the t5919 pickup (the sim's pickup
positions were not printed). The fix run decides it: after the fix `exact_own_field.py` on p5m5 must show no
`towers[*].rng` and no `player.cash` divergence at t5264 / t5919 and no refused input at t5999.

## B. p5m4 (and p1m2): a derived cursor sample claims a pickup early

The bot collects with the cursor (the game makes a `CCollectCollectableTask` per claim; the replay input is
`HoverCollect`). Numbers (`btdb_20261128_144038_bottomless_pit_Arena_m1.btrace`, our slot 1, game x = local x + 256):

* t12292: derived `HoverCollect(227.98, 286.96, claim)` and `HoverCollect(228.87, 285.44, claim)`. In the game:
  frame 12293 shows one new pull at (484.0, 287.0) with pickup `..27776` moved one 10 px step; pickup `..50720`
  at (487.3, 286.1) is untouched; frame 12294 shows a second new pull and both pickups dead (+120 in that frame).
  Sim: +60 at frame 12293, +60 at 12294. The second sample of tick 12292 claimed `..50720` one tick early.
* t12822-12826: derived `HoverCollect(..., claim)` each tick at (147.57, 287.51) ... (186.15, 298.07): two steps
  ahead on the ray of the pulled pickup `..13360`. The sample of tick 12824 (game 422.9, 292.8) is 8.3 px from
  pickup `..16112` (419.7, 300.5): the sim claims and pays it at frame 12825. The game pays it at frame 12836
  (a new pull listed at 12835). Real / sim cash 463.3 / 523.3 from t12825, equal (643.3) at t12836.
* No refused input in p5m4; the difference heals each time. It can refuse a purchase that falls inside such a
  window.
* p1m2: sim +$60 from t10126, equal at t10167; no input other than cursor samples in the window. Same signature;
  the sample was not read.

Cause in code: `bloonsim/trace/inputs.py:777-794`. A pickup pulled a full step gets one more cursor sample "two
steps out" on the step's ray, added at `:794` as `A.HoverCollect(px0 + dx * 2.0, py0 + dy * 2.0)` with the default
`claim=True`. The cursor's real distance along the ray is not recorded; the guessed point claims any pickup within
20 px of it (`engine/collectables.py:516 HOVER_CLAIM_RANGE`). In the frames read, every real claim shows as a new
`CCollectCollectableTask` (alive, or dead in its first frame: 12287, 12294, 12828), and those are already derived
at `:770-771`.

Fix (needs a decision, see below): `inputs.py:794` -> `A.HoverCollect(px0 + dx * 2.0, py0 + dy * 2.0, claim=False)`
(the sample only moves the running pull's cursor).

Open design point, to be decided before an Opus agent applies it: the comment at `inputs.py:781-782` cites
e10_match14 145045 t32222, where a pickup 6 px from the ray point was collected with no new pull listed, as the
reason the sample claims. With `claim=False` that pickup needs another input. The candidate: the text-effect rule
of `inputs.py:1268 _collect` (`CollectAt` when a pickup turns into a text effect), which today is skipped while a
pull is listed (`:1285 not hover and not self.hover[s]`); it would have to run for pickups that are not the pull's
target. Check after the change: `exact_own_field.py` on p5m4 and p1m2 (no `player.cash` divergence at t12293,
t12825, t10126) and the e10_match14 145045 trace around t32222.

## C. p5m1: the Cobra's player damage lands one tick late

Numbers (`btdb_20261128_042644_game_Arena_m1.btrace`, our slot 1, his CobraMonkey 1-2 on slot 0):

* Frame 2372: his Cobra's RNG 16807 -> 301448195 on both sides (it fired in tick 2371 on both); our lives real
  148, sim 150. Frame 2373: 148 / 148. Amount 2 and the floor agree (`special.py:403 player_damage_amount`); only
  the tick differs, by one. The rest of the lives timeline was not printed past t3200.
* Confirmed: it is the direct player-damage task, not a leak (3 bloons on our field in all three frames).

Cause in code: `bloonsim/engine/tasks/special.py:445-448`. With `UnknownsConfig.player_damage_victim_timing ==
"network"` (`unknowns.py:512`, the default) the loss is posted as a network message and applied on arrival, one
tick later here. The comment at `unknowns.py:508-511` states the game's rule: the victim loses the lives when its
own mirror of the Cobra fires. In a client replay (`MatchConfig.local_slot` set) the Cobra on the other field is
that mirror, so the loss belongs to the firing tick.

Fix: `special.py:445`, old `if ctx.unknowns.player_damage_victim_timing == "network":`, new
`if ctx.unknowns.player_damage_victim_timing == "network" and ms.config.local_slot != 1 - tctx.owner_player:`
(the `else` branch at `:448` applies it at once). The same rule in the C++ engine if it has this task
(`bloonsim/cpp/full`, search `player_damage`): not read.

Checks: engine file changed -> `tests/conformance`, `tests/fast`, the smoke check, and `exact_own_field.py` on
p5m1 (lives timeline: reproduced).

## Other checks asked for

* "Send effect shows price 125.0 for a regrow White whose cell cost is 225.0": not checked (no regrow / camo send
  in the windows read; p5m5's logged prices, `RedGroup1` 25.0, `BlueGroup1` 42.0, farm 1,100, Apprentice 500 and
  250 for 0-1, equal the sim's charges frame by frame up to t5919).
* Better Soil / collect dedup / banana expiry and radius: nothing found; the three faults above account for every
  difference read.

## Not determined

* p4m1 t26339 and p3m1's `income_timer`: not run (time box). p4m1's size and direction match B.
* A: whether a local placement can also arrive after the message in the same tick (one case seen, placement
  first).
* B: which input the e10_match14 t32222 pickup needs once the ray sample stops claiming.
* C and A fixes are not applied and not run.
