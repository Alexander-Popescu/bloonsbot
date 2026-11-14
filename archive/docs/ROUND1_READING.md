# Round 1 reading: enact-fix-f76536a-44136fa3, own loadout, 232 seats

Written 2026-11-13 by a Fable analysis agent. Docs only; no code changed; not committed.
Source: `game_data/league/ladder/enact-fix-f76536a-44136fa3/own/r1/` (`TABLE_r1.md`, `verdict_r1.json`, `fail/`,
`*.ladder.json`, `*.jsonl.gz`), `game_data/league/ladder/_ref/`, the pinned code
`wt/v-enact-fix-f76536a-44136fa3/bloonsim/decision_core/{rules,opening}.py`, `bloonsim/match/rounds.py`,
`tools/ladder_lib/{table,hold}.py`.

Marks: **[M]** measured (read from a file or a tool's output), **[I]** inferred (not checked by a run or a read).
"Seat" = the recorded opponent; "P" = the pro whose chair the bot takes.

What was read: `TABLE_r1.md` whole; 20 fail files (DUAATBU/0 whole, 19 as action lines + end table + holds);
4 passing `.ladder.json`; decision logs of DUAATBU/0 (all rules, `tables_log.py --reasons`) and DUEKMUR/0 (holds);
the reference file of DUDOHYH; counts over all 232 by pattern on `verdict_r1.json`.

---

## 1. What the bot does in round 1 (three openings, all from R0's script)

Clock [M]: round 1 starts at tick 359/360; cash 650 at 0, 900 at ~t360, 1150 at ~t720, +250 every 360 ticks.

### 1.1 Opening A, "farm, nothing else": 177 of 232 seats end round 1 with no defence tower [M]

Loadouts BananaFarm+GlueGunner+HeliPilot (most maps) and BananaFarm+Bloonchipper+MonkeyApprentice (some).
Every game read is the same line [M]:

| tick | action | cost | rule, as logged |
|---|---|---|---|
| 0-720 | nothing | - | `R0: opening, waiting for $1,100 for open:place BananaFarm#1` |
| 470-870 (random) | Red Hot Spikes at a random point near the exit | 0 | `R0: opening step open:spikes` |
| 720-790 | BananaFarm | 1,100 (cash left 50) | `R0: opening step open:place BananaFarm#1` |
| 1440-1500 | farm 0-0 -> 1-0 | 400 | `R4: farms first ... eco_value 978 at end` (only when R0 has no step left, see 1.4) |
| end | cash 270, liquid 1,470, farm rate 180, defence 0 | | |

Then, in every one of the 8 Glue+Heli games whose round 2 was read (DUAATBU/0, DUDOLCK/0, DUDOHYH/1, DUACGGB/0,
DUACHLE/0, DUDOAGK/0, DUEKKHE/0, DUEKMUR/0) **the farm is sold 30-70 ticks into round 2** and a Glue Gunner (and
often a Heli) bought [M]. DUAATBU/0 t1728: `R2: hold P(death) 0.108 > 0.02 (now); emergency: no cash answer passes,
the passing answer funded by farm sells ... sell:24|place_chain:GlueGunner->20`. The farm cost 1,500, sold for 1,200
about 1,000 ticks after it was placed. This is a round-2 decision but it decides what round 1 was worth: see D1.

### 1.2 Opening B, "tower first, no farm": 37 seats [M]

Loadouts with a pro line that starts with a tower: MonkeyEngineer at tick 0 ($450) then 1-0 ($500) (the_rift);
MonkeyApprentice at tick 0 ($500) (shapes); MonkeyAce at t360 ($850) (riverside); HeliPilot at t1134 ($1,200)
(wattle_resorts). No farm in round 1. Lives 150, frozen hold 0-2. These pass H1 and H2 and are the H3 failures
where P farmed.

### 1.3 Opening C, "farm then a cheap tower": 18 seats [M]

BananaFarm+DartMonkey+SuperMonkey (temple): spikes, farm t1116-1125, Dart t1128-1485, Dart 0-1, 0-2. Defence 340-510,
farm 0-0. Bloonchipper/Apprentice loadout on battle_sands: farm + Apprentice (defence 500).

### 1.4 What decides it

1. `rules.py:1094-1118` (R0) runs before R6, R3, R4, R5. While the next opening step is unaffordable it returns
   `hold` ("waiting for $X"). **Nothing else can act while R0 waits** [M, code]. R3 (leak-priced pre-emptive
   defence) never gets a turn before the farm is bought; after it the cash is $50.
2. The opening is `opening.opening_plan`: Red Hot Spikes, then the `build` steps with `min_round <= 2` of ONE stored
   pro line per (map, loadout) (`loadout/plans/pro/<map>/<key>.json`), each "as soon as affordable"
   (`opening.py:89-127`). No fork chooses it. It is a script: against PLAN §5.A item 8.
3. The spikes' tick and spot are random: `mem.spike_at = now + rng[0]` (1-8 s into round 1), `spike_frac = rng[1]`
   "near the end of the track", on the SENT route (`rules.py:1266-1270`, `instant.track_point`).
4. The forecast knows the leak and no rule reads it in time. DUAATBU/0 [M]: `hold_expected_leak` 20.0 from t474,
   still 20.0 at t906 with the spikes down since t603 (on sprinkler, DUEKMUR/0, it drops from 20.0 to 0.0 when the
   spikes go down: the fork engine itself says the frozen_river spikes pop nothing). Flags `r3_no_positive_net`
   (t1368: a Glue Gunner alone saves no life), `r3_unaffordable` (t1488). P(death) is 0.000 all round because 20
   lives are not a death; the fail file prints P(death) only, which hides this (tool note T1).

---

## 2. Defect classes of round 1

### D-H1. Lives lost in round 1 with a free power in hand: 58 seats with lives < 150; H1 fails 35 (31 counted) [M]

- 53 of the 58 have no defence tower, 5 have an Apprentice ($500) [M].
- Bot: opening A. Lost 13-17 by T(2) on frozen_river (137 in all 5 seats), shallow_river (137 x4), shipyard (133),
  leaky_pipes (134, 138), game (140); 1-7 on ying_yang, moon_landing, interchange, snowfall, water_hazard, swan_lake,
  ice_flow, battle_sands.
- P in those seats lost 0. Two kinds of P:
  - tower first: DUAATBU/0 P: MonkeyFarmer t112 (offset into the round), MonkeyEngineer t493 ($450), cash 950 at
    the end; DUDOLCK/0 P: Apprentice t449; DUDOCCY/0 P: Apprentice t685 + 1-1 by t724; DUEKMVR/0 P: Cobra t742,
    Buccaneer t871, Cobra 1-0 t1091; DUEKSGH/0 P: Buccaneer t653 and t1037.
  - **farm only, spikes only, 0 lives lost on the same map**: DUDOHYH (frozen_river) both recorded players: farm
    t776 / t863, MonkeyFarmer, **spikes at tick 1091 at (175.3, 245.4)** / tick 1186 at (58, 305), farm 1-0 at
    t1447/1448, lives 150 [M, `_ref/DUDOHYH.json`]. The bot in the same chair (slot 1): spikes at tick 609 at
    (129.7, 272.4), lives 137 [M].
- Defect: the spikes' spot (and perhaps tick). Rule: R0 + `spike_draws` (random) + `track_point` on the sent
  route. On frozen_river the bot's spot pops nothing (forecast leak stays 20) [M]; why (other lane, off the natural
  path, wrong side) is [I], not read.
- DUDOLCK/0 (shipyard, the worst seat): **no spikes at all** in rounds 1-2 (`bot_actions` holds no ActivatePower)
  [M]. Cause not read; candidates: `track_point` returns None on shipyard, or the step failed to bind and was
  skipped (`opening_steps` skips an unbindable step silently) [I]. Open defect.
- 13 of the 20 leaked by T(2); the other 7 are still on the field at T(2) and are counted in the frozen hold of
  round 2 [I from 20 - 13; the hold's 29 natural is round 2's bloons plus these].

### D-H2. No tower at the end of round 1 where P has one: H2 fails 81 [M]

- Bot: opening A (and C on temple: DUEKGRF/0 Dart 0-1, hold 26 vs P's Heli 0).
- P: a tower in round 1. Examples (ticks = offset into the round as the fail file prints): DUEKHAP/0 P farm t788,
  **sells it t1308, Heli t1341** (hold 9 vs bot 70); DUDOFVR/0 P Engineer t187, Cobra t491, Cobra 1-0 t1095 (9 vs
  69); DUEKFRG/0 P Cobra t387 + 1-0, second Cobra t1179 + 1-0 (0 vs 20); DUEKMMR/0 P Ninja t554 (0 vs 5);
  DUDOHSR/0 P Tack t588 + 0-2 (7 vs 17); DUEKGRF/0 P Heli t1446 (0 vs 26); DUEKEUL/1 P farm t752 + Sub t1556
  (42 vs 74).
- What the hold loses [M]: mostly NATURAL round-2 bloons, not his sends: DUAATBU/0 29 natural / 0 sent; DUEKFRG/0
  20 / 0; DUEKMMR/0 5 / 0; DUDOHSR/0 17 / 0; with sends: DUEKHAP/0 20 natural + 50 sent; DUDOFVR/0 21 + 48.
- Whether this is a defect of round 1: see section 4. The decision behind it is R0's script (farm, then nothing
  affordable). The real defect it points at is D1.

### D-H3. Economy behind P: H3 fails 26 (24 counted) [M]

Three different causes:

1. **Tower-first line, no farm (about 20 seats)**: the_rift (Engineer 1-0, liquid 1,210 vs P 1,410-1,560),
   shapes (Apprentice, cash 900 idle), riverside (Ace), wattle_resorts (Heli). P: MonkeyFarmer + farm at t768-817 +
   farm 1-0 at t1439-1448, spikes, no tower; P's frozen hold loses 28-77. The bot's line holds round 2 for free;
   P's does not. H3 fails the bot for having bought what H2 demands. Rule: R0's stored line.
2. **Cash idle behind an R0 wait (DUEKMUR/0, DUEKHTB/0, DUCMUMP/1 and the other "cash 670, farm 0-0" seats: at
   least 9 [M])**: on sprinkler / shallow_river the line's next step after the farm is HeliPilot $1,200; R0 holds
   "waiting for $1,200" from t786 to the end of round 1 with $610-670 in hand; R4's farm 0-0 -> 1-0 ($400), which P
   bought at t1448, is never reached. Rule: `rules.py:1113-1116`.
3. **sim_off seats** (DUDOTXX/1: P record cash 1,200, run P 100): not counted.

### D1 (found beside the classes, the largest real cost). The round-1 farm is sold at the start of round 2

8 of 8 games read [M]. $1,100 (+$400) spent, $880 / $1,200 back within ~1,000 ticks, one or two banana payouts
collected. The R4 purchase is justified in the log by `eco_value 978 at end`: a value that assumes the farm stands to
the end of the game, while the same decision's table already carries a hold that fails at +1/+2 with no cash answer.
In DUACGGB/0 the frozen hold lost **0** lives with no tower (the spikes still stand), and R2 still sold the farm:
the trigger is `hold P(death) 0.108 > 0.02` from a weighted hypothetical rush (`worst threat 40xBlueSpaced1|human|+2
p 0.086 pd 1.000`), not from bloons on the field. That is "sell because a rush might come", which the owner ruled
out (quoted in `opponent/instant.py:379`). Round-2 work, but no round-1 opening can be judged while it stands.

### D2. R0 re-buys a farm that R2 sold (DUEKMUR/0, round 2) [M]

After the sale, `opening_steps` sees no farm standing, so `place BananaFarm#1` is "not done" again: t1890-2940
`R0: opening, waiting for $1,100 for open:place BananaFarm#1` with $1,055 idle. `no_farm_rebuy_after_emergency_sale`
guards R4 only.

### Contrast: 4 passing seats [M]

DUACGGB/0 (battle_park), DUACHLE/0 (battle_park), DUDOAGK/0 (swamp), DUEKKHE/0 (ghostly_coast): the same opening A
(spikes t471-615, farm t729-783, farm 1-0 where the round lasted to ~t1470). They pass because the spikes held
round 1 (lives 150) and either P is farm-only as well (DUDOAGK, DUEKKHE: hold 8 and 27, P the same) or the spikes
alone hold frozen round 2 (DUACGGB, DUACHLE: hold 0). A pass here is the luck of the spike draw and of who sat in
the chair, not a different decision.

---

## 3. The 1720 pattern

1. Rule (`match/rounds.py:16-27`, tagged CONFIRMED against the game binary): round r+1 starts at
   `min(host field done + 4.5 s, guest field done message + 4.0 s, host done + 2.0 s if the guest was done,
   start(r) + window + 10 + r)`. A field is done when its natural waves have all spawned and no natural bloon is
   alive (`process_round_end_check`, `:405-422`). Round 1: 359 + 1,361 = 1720, so window(1) = 11.68 s.
2. So T(2) = 1720 whenever NEITHER field has killed (or leaked) its last natural bloon by about tick 1450-1480.
3. Bot games: 124 of 232 at 1720 [M]: 105 of the 177 no-tower seats and 19 of the 55 tower seats. A farm-only bot
   pops its bloons at the spikes, at 85 % of the route, or leaks them: its field finishes when the last bloon
   reaches the far end. The round then ends early only if the seat's own field clears early.
   - DUAATBU/0: bot farm only; the seat (slot 0) also farm only (Farmer, farm t1247). Both fields slow: 1720.
     Run P of the same match: P (Engineer at t493) clears: T(2) = 1383.
   - DUDOFVR/0: bot 1720; run P 1303 (P's Engineer + Cobra).
   - Opposite case, DUDOEKT/0: bot Engineer at tick 9: T(2) = 1317, run P (both pros farm only) 1466.
   - DUEKFRG/0: both 1720 although P has two Cobras: a tower does not guarantee an early clear.
4. Verdict: **the bot's play, correctly simulated; not a simulator defect, not a ladder defect.** Run P's median
   T(2) is 1622 against the record's 1610 [M, table], so the round clock itself is faithful.
5. What it costs or gains [I unless marked]:
   - income payouts run on the match clock (every 360 ticks), not on rounds: no change;
   - farms pay per round: an 8 % longer round 1 is 8 % less farm income per tick, for both players;
   - round-1 bloons are still on the bot's field when round 2 starts and overlap round 2's (the 7 late leaks of
     DUAATBU/0);
   - the ladder's clock correction charges the bot `income x (T_P - T_B) / 360`, about -$73 of liquid at 105
     ticks [M, `table.py:243`]; small against the 3 % margins but it is in every H3 near-miss;
   - the frozen hold of the bot runs to the fail-safe of round 2 as well (end tick 2990 vs P's 2251-2508), so the
     bot's hold window is longer than P's. Same sends, same natural round, so the lives are comparable [I].

---

## 4. The measure

### H2 (frozen hold), as built: not a fair hard fail in round 1. Keep it as a reported line.

1. What it measures in round 1 is "is there a tower": P farm-only seats lose 20-77 in their own frozen hold
   (DUDOLAO/0 64, DUDOVLS/0 77, DUEKMUR/0 68) and P tower seats lose 0-12. The 81 failures are the seats where P
   has a tower and the bot does not. Real reason, yes; but it is the natural round that leaks (section 2), which any
   player answers at the round start with cash in hand.
2. It contradicts H3 seat by seat: the same bot line cannot pass both. Farm-only fails H2 against the 149 P seats
   with a tower; tower-first fails H3 against the 82 farm-only P seats. With the bot's loadout fixed and P's
   loadout different in most seats, "no worse than this P on both" is not reachable by any decision.
3. It penalises exactly the owner's doctrine (farms first, sell to defend), and it does not price what the
   doctrine costs. The real cost is not the frozen leak (the bot is not frozen: DUAATBU/0 lost 4 lives in the real
   round 2, not 29); it is what the bot had to liquidate to hold: the farm, at a $300 loss (D1).
4. Fair version, in order of cost to build:
   - **now**: judge round 1 with the bot acting in round 2, which is simply `--round 2`: H1 at T(3) (lives lost
     in the live round 2 against P's) and H3 at T(3) (liquid after whatever it sold and bought). The frozen hold
     stays in the table as a line and as a reported gap, with its natural / sent split printed.
   - **with L4/L5**: "liquid after the cheapest defence that holds round 2's recorded sends" for bot and P, the
     same search for both. That prices the hold in dollars and removes the tower / no-tower artefact.
   - `HOLD_SLACK` 2 is fine for the sent part; the natural part should be compared only after the cheapest
     affordable answer.
5. Needed before the pass rate means anything: the pro-loadout mode (ROUND_LADDER L3; `tools/ladder_lib/` has no
   `loadout.py`, so it is not built [M]). In own-loadout mode Glue+Heli has no round-1 tower under $1,200 that pops
   a bloon, while P's Engineer costs $450. That gap is loadout, not play.

### H1 (zero slack): wrong by the owner's rule of 2026-11-13. Replace it with a whole-position verdict (4a).

The owner: "some lives lost is ok for more farm upgrades, but make sure you beat all pros in the same situation".
Lives alone never fail a round. What the files say about the 35 seats that H1 failed is in 4a: in round 1 the
lives bought nothing a pro in the same chair did not also have, so they still matter, but as dollars, not as a
veto.

### H3: sound as arithmetic; two notes

1. It is the mirror of H2 (point 2 above); until the hold is priced in dollars it should not hard-fail a seat
   whose bot holds round 2 frozen and whose P does not (20 of the 24).
2. `farm_rate x rounds x 0.98` credits a farm to the horizon. The bot's farms do not live past tick ~1760 (D1).
   On the bot's side H3 at round 1 is therefore too kind; round 2's H3 will show it.

### 4a. The replacement verdict (recommended; nothing changed in the tool)

**Rule.** At T(k+1), with `W = FW + LIFE_PRICE(k) x lives` (FW as H3 computes it, clock-corrected, both horizons):

| # | test | fail when |
|---|---|---|
| V1 whole position | the bot must not be behind P on the whole position | `W_B < W_P - W_EPS` at both horizons |
| V2 never behind on both | | `lives_B < lives_P` and `FW_B < FW_P` (no margin), even if V1 passes |
| V3 it still holds | the hold of round k+1's recorded sends (live or priced, section 4 H2 point 4; frozen only as a reported line) | as H2 |

Fewer lives pass only when `FW_B - FW_P > LIFE_PRICE(k) x (lives_P - lives_B)`. More lives buy a smaller economy
by the same price, so the rule is symmetric and H1 and H3 become one test. Parameters in `LadderParams`:
`LIFE_PRICE_BY_ROUND` (table), `W_EPS` (default 0), `VERDICT = "whole" | "h1h2h3"` (default `whole`; the old tests
stay printed).

**The life price by round, fitted from real effects, not chosen.** One table, used by the ladder AND by the core
(`RuleCoreV2.life_price`, today a flat $20 x 150 / lives "no trusted price yet", `rules.py:571-572`), so the bot is
judged by the price it plays by. Three fits, in the order they become available:

1. **Search indifference (L4)**: for each fixture and round, among the search's final nodes take pairs that differ
   in lives; the price is the forward wealth per life at which the two lines end equal N rounds later (both
   survive the recorded sends; equal `FW` at T(k+1+N)). Median and quartiles per round. This is the definition the
   owner's sentence implies: a life is worth what the best play can earn by spending it.
2. **Defence drills (L5; ROUND_LADDER 2.6.1 item 3)**: dollars of the cheapest holding defence per life it saves,
   per round.
3. **Available today from the records, as the interim and as a cross-check**: over the pool's seats, per round r,
   what a life cost its owner later: for seats that died, the defence dollars they were short when they died,
   divided by the lives they had given away before (lives lost in rounds <= r that a purchase within their cash at
   the time would have saved, by run P forks); for winners' seats the price is bounded above by the cheapest
   purchase they declined while leaking. Needs a small tool over `_ref/` and run P states; not built.

Until one of them exists the table is the core's own $20 (scaled), marked "unfitted", and every count below is
shown beside the price at which it flips.

**Round 1 re-counted under the rule** [M: from the 118 rows of `TABLE_r1.md`, FW at the near horizon; seats that
pass today are not behind on lives and not behind on economy by H3's 3 % margin, so they stay passes; an economy
gap inside 3 % on a passing seat is not visible in the table and is not counted]:

| class | seats | detail |
|---|---|---|
| behind on lives AND on economy (`FW_B < FW_P`) | 2 | DUAGFDM/0 (-3 lives, FW -32), DUDOKDK/1 (-3, -65); both inside H3's 3 %: with the margin, 0 |
| behind on lives only | 33 | lives short 1-17 (median 4); FW ahead $0-1,032, median +$602 |
| ... of those, economy pays for the lives at $20 a life | 24 | break-even price per seat (FW ahead / lives short): DUDOCCY/1 $32, DUAATBU/0 $37, DUDOLCK/0 $47, DUDOCCY/0 $49, DUEKBGA/0 $49, DUEKMVR/0 $55, DUAFLPX/0 $62, DUDOHDE/1 $64, the rest $86 and up. At a life price of $65 the eight seats with 13-17 lives lost are all unpaid |
| ... economy does NOT pay (ahead by less than the lives' price) | 9 | DUDOHYH/1 (+0 for 13), DUEKBGA/1 (+44 for 13), DUDOHSR/1 (+17 for 8), DUEKULT/1 (+40 for 7), DUEKXMS/1 (+40 for 4), DUDOHBO/1 (+0 for 3), DUEKBDD/0 (+60 for 3), DUEKWLS/1 (+0 for 1), DUEKWOO/0 (+0 for 1): P farmed too and lost nothing |
| behind on economy only | 26 (24 counted) | 13 with lives equal, 13 with 2-12 more lives than P; at $20 a life none of the 13 is paid (gaps $214-1,711); at $30 two are (DUDOBLH/1, DUCMUMP/1) |
| paid-for lives but the frozen hold still fails | 21 of the 24 | they have no tower |
| seats the new rule turns from fail to pass | 3 | DUDOPGU/1 (counted), DUEKBGA/0, DUDODKU/1 (not counted) |

So the rule is right and it barely moves round 1: 102 -> 103 of 214. The seats that lost lives are the seats with
no tower, and those fail on the hold.

**What the "ahead on economy" is made of.** The +$600-900 of the farm-only bot against a tower-first P is almost
exactly the farm's credit in FW (farm rate 180 x 5 rounds x 0.98 = $882), plus $10-170 of liquid. That farm is sold
30-70 ticks into round 2 (D1). Counted at what it really returns, the bot is ahead by its liquid only.

**The five worst seats: what the bot got for its lives** [M, fail files; DUDOHDE/1 from the table's FW only]:

| seat | lives B / P | bot liquid, farm rate | P liquid, farm rate, defence | got for the lives |
|---|---|---|---|---|
| DUDOLCK/0 | 133 / 150 | 1,470, 180 | 1,300, 0, 500 (Apprentice) | +$170 liquid, a 1-0 farm; no spikes placed |
| DUDOCCY/0 | 134 / 150 | 1,470, 180 | 1,460, 0, 950 (Apprentice 1-1) | +$10 liquid, a 1-0 farm |
| DUAATBU/0 | 137 / 150 | 1,470, 180 | 1,310, 0, 451 (Engineer) | +$160 liquid, a 1-0 farm |
| DUDOHDE/1 | 137 / 150 | FW 6,296 | FW 5,467 | +$829 FW, of which the farm credit is $882 |
| DUEKMVR/0 | 137 / 150 | 1,550, 120 | 1,395, 0, 1,275 (Cobra 1-0, Buccaneer) | +$155 liquid, a 0-0 farm |

In none of them did the lives buy the farm: the same farm, with 150 lives, is what the farm-only pros on the same
maps have (DUDOHYH, frozen_river: both players, farm 1-0, liquid 1,470, lives 150). The lives were lost to the
spike spot. And in the two whose round 2 was read (DUAATBU/0, DUDOLCK/0) the farm was sold at t1737 / t1785. Net of
round 1 for 13-17 lives: about +$160 of liquid over a P who holds round 2 for free.

**"Beat all pros in the same situation"** needs one more comparison than the pro in the chair: for a farm-only
bot the fair rivals are the farm-only pros on that map (same choice, did they keep more?), for a tower-first bot the
tower-first pros. Print beside P the best recorded seat on the same map with the same opening class (T2's table
gives the classes). By that comparison all 53 no-tower seats with lives < 150 are beaten by a pro who made the
same choice.

### Fact for the owner (not a recommendation)

End of round 1 in run P, 232 seats [M]: tower and no farm 106 (46 %); farm and no tower 82 (35 %); both 43 (19 %);
nothing 1. Winners' table: farms p25/p50/p75 0 / 0 / 1, defence value 1 / 450 / 751. The median winner does not
farm first in round 1. The bot: farm and no tower 177 (76 %), tower and no farm 37, both 18.

---

## 5. Counts over all 232 (from `verdict_r1.json` by pattern; no script was allowed)

| count | value | how |
|---|---|---|
| bot seats with no defence tower at T(2) | 177 | 232 - 55 rows with `def_value` > 0 [M, counted by hand from the grep output; +-1] |
| of the 55 with a tower: with a farm / without | 18 / 37 | [M] |
| bot seats with lives < 150 at T(2) | 58 (53 with no tower, 5 with an Apprentice) | [M, hand count, +-1] |
| no-tower seats that kept 150 lives | 124 | 177 - 53 |
| bot games with T(2) = 1720 | 124 (105 no-tower, 19 tower) | brief's figure; split [M] |
| P at T(2): farm only / tower only / both / nothing | 82 / 106 / 43 / 1 | run P snapshots [M, hand count, +-2] |

**Not done**: the pros' first three purchases with ticks for every seat, and the winners-against-losers split.
Both need a join of `_ref/<match>.json` (112 KB, one line each) with the pool's `won` flag over 116 files, which
cannot be done with single `grep` calls. From the 20 seats read: farm-first pros place the farm at offset
t742-863, a MonkeyFarmer within 100 ticks, spikes at t604-1186 (median about t985), farm 1-0 at t1439-1451;
tower-first pros place the first tower at t187-742 and a second purchase by t1100. A 40-line tool
(`ladder.py openings`: per seat the first three priced actions of round 1 with offsets, class, `won`) gives the
table; brief T2.

---

## 6. Other pinned versions on the ladder

`leak-gate-01c5041-44136fa3`, round 1, 6 processes: run; identical to enact-fix (section 9).
`ans-order-d950d88-44136fa3`: **not run** (time box). Expectation from the code [I]: neither moves round 1, since
neither touches R0, the spike draw or the opening line; leak-gate's `eco_leak_gate` is 25 lives (`rules.py:633` of
that tree) and the round-1 forecast leak is 20, so C1 does not fire in round 1.

---

## 7. Briefs (ranked by seats turned)

Rules for each: one worktree under `wt/` from the enact-fix line; code only; smoke check only; handed to the league
and to `ladder.py run --round 1` then `--round 2`; `ladder.py diff` against enact-fix. Every switch is a
`RuleCoreV2` field read from `params["core"]`. No brief may store a move: candidates come from data, the choice
from forks on the live root (PLAN §5.A.8).

### B1. The opening is chosen by fork, the pros' openings first (H2 81, H3 24, and D1) 

- **What**: replace "the stored line's next step as soon as affordable" by rows. At every decision while
  `rnd <= opening_rounds + 1` the DefenceLab / economy lab is handed, at the head of its queue, the opening
  candidates: (a) for each pool record on this map, P's first three priced purchases of round 1 whose tower types
  are all in our loadout, at their recorded offsets, as one compound row (place rows at `pro_spots`); (b) the
  stored line's next step (today's choice); (c) the cheapest popping tower of the loadout at its pro spot;
  (d) farm-only. Each is forked on the real position to the end of round 2 against the natural rounds and the
  THREAT rows, as every ANSWER row is.
- **Choice**: no new value. Among forked rows: net = forward economy of the row (`eco_value` at `eco_horizon`, with
  B2's survival horizon) - `life_price x 150 / lives x` expected leak to the end of round 2 - cash cost not
  recovered. Largest net; R2 still overrides.
- **Parameters**: `opening_by_fork: bool = True` (off `False` = the script, today); `opening_candidates_max: int =
  6` (0 = off); `opening_fork_share: float = 0.5` of the decision's fork budget (0 = off).
- **Lines that should move**: defence value (bot median 0), hold1 (median 13, worst 82), H2 count, and at round 2
  liquid and lives. Risk named: with Glue+Heli the only popping tower is $1,200; the fork may still choose the
  farm, correctly. Then B2 decides.
- **Files**: `decision_core/opening.py` (candidate builder beside `opening_plan`), `lab/answers.py` (rows),
  `lab/defence.py` (queue head), `decision_core/rules.py` R0.
- **Design decision left to the coordinator**: whether candidates (a) are filtered to winners' seats.

### B2. A farm is priced to the tick the forecast forces its sale (D1; every one of the 177 farm-only seats) 

- **What**: in R0's farm step and R4, when the farm's own row (or the hold after the purchase) fails the floor at
  `+1` / `+2` and no cash answer passes there (only sale-funded rows pass), the farm's value is not `eco_value at
  end` but: payouts collected until that horizon - (price - sale proceeds). Real quantities only: bananas the
  engine pays, the sale loss the engine charges.
- **Parameter**: `farm_value_to_forced_sale: bool = True` (off `False` = today).
- **Lines**: round 2 liquid and farms (the farm is either not bought, or kept); round 1 cash up, farms down where
  the sale was certain.
- **Files**: `decision_core/rules.py` R4 scoring (`:1192-1227`), R0 farm step; `economy/moves.py` `eco_value`
  takes a horizon tick.
- **Beside it, a round-2 brief the coordinator must schedule (not round 1)**: R2's emergency farm sale fires on a
  weighted hypothetical rush with no bloon of it on the field (DUACGGB/0: frozen hold 0, farm sold). Named
  parameter `emergency_sale_needs_rush_on_field: bool`, the rule the live policy already has
  (`ReactionConfig`, `instant.py:379-384`).

### B3. The spikes' spot and tick come from forks (H1 35; 58 seats with lives < 150; worst 133 -> 150)

- **What**: `enumerate_answers` already makes one `power:RedHotSpikes` row at `RHS_FRACTION` of the sent route.
  Make `spike_rows_max` rows: the pros' recorded round-1/2 spike points on this map side (`rec["actions"]`
  ActivatePower with x, y; mirrored by `placement._mirror`), then route fractions 0.5 / 0.65 / 0.75 / 0.85 / 0.95
  on every lane the natural round uses. R0 takes the spikes when the hold's expected leak of the current round is
  above 0 and takes the row with the lowest expected leak (tie: the later one). The random tick and fraction go.
- **Parameters**: `spikes_by_fork: bool = True` (off `False` = the random draw); `spike_rows_max: int = 6`.
- **Lines**: lives (worst 133), lives lost in the round (worst 17, to the winners' p75 of 1), H1 35 -> near 0;
  hold1 falls too where late round-1 bloons were counted in it.
- **First step of the brief, before any code**: say why the frozen_river point (129.7, 272.4) pops nothing and why
  shipyard gets no spikes at all (DUDOLCK/0). If `track_point` is on the wrong path, that is a bug fix with no
  parameter.
- **Human-shape note**: the random draw existed so the bot does not spike at the same pixel every game. Keep the
  jitter as +-N px after the choice, `spike_jitter_px: float = 6.0` (0 = off), only if the jittered point's fork
  still holds.

### B4. R0's wait does not freeze the other rules (H3 cause 2: at least 9 seats; D2)

- **What**: (a) while R0 waits for cash, R3 / R4 / R5 run; a move is taken only if the opening step's purchase
  tick, recomputed from cash and income, moves by no more than `opening_delay_max_ticks`. (b) an opening `place`
  step whose tower type R2 sold this match is done.
- **Parameters**: `opening_delay_max_ticks: int = 360` (off `0` = today: R0 blocks); `opening_rebuys_sold: bool =
  False` (off `True` = today).
- **Lines**: cash (the 670-idle seats), farm rate 120 -> 180 there, H3 -9 or more; round 2 cash idle.
- **Becomes moot** for (a) when B1 is on (the wait is then a row among rows); (b) stays.

### T1. Ladder fail file: print the leak (tool, no play change)

`fail.py` prints `P(death)` only. Add `hold_expected_leak`, lives, the flags and the reason's first clause per
decision line; in the hold block print natural / sent. DUAATBU/0's "P(death) 0.000 all round while 13 lives went"
is this: the forecast said 20 and the file did not show it.

### T2. Ladder: `openings` table and the round-1 verdict with the bot acting

(a) `ladder.py openings`: per seat, P's first three priced actions of round 1 (offset, type, cost), class (farm
first / tower first / both by offset N), `won`; totals winners against losers. (b) `table --round 1` when round 2
snapshots exist: add "live round 2: lives lost B / P" and "liquid at T(3) B / P" and judge H2 on those
(`LadderParams.H2_MODE = "live" | "frozen"`, default `live`). (c) scan: `tools/scan.py --around` cannot read a
ladder folder: `league/scan.py:766-768` looks only in `<league>/logs/<version>/<version>__*.jsonl*` [M, code; not
run]. Give `log_paths` a directory argument.

### B5. One life price by round, for the core and the ladder (the owner's rule)

`RuleCoreV2.life_price_by_round: tuple[tuple[int, float], ...]` (default `((1, 20.0),)` = today's flat price; the
flat `life_price` stays as the off value) and the same table as `LadderParams.LIFE_PRICE_BY_ROUND`; `ladder.py
table` gets the verdict of 4a (`VERDICT`). The fit tool is section 4a items 1-3. B1's and B3's choices already use
this price, so R0 / R3 / R4 trade lives for farm tiers exactly as the owner allows, and no more.

### Rank under the owner's rule (lives alone never fail)

| rank | brief | seats it can turn, round 1 | line |
|---|---|---|---|
| 1 | B2 + B1 (the opening as priced forks; a farm priced to its forced sale) | the 79 whose only failure is the hold (58 hold-only + 21 lives-paid-but-no-hold) and the ~20 tower-first economy failures | hold1, defence value, liquid at T(3) |
| 2 | T2(b) + B5 (verdict of 4a, hold judged live) | re-labels the same 79: how many survive as real is not known until `--round 2` is read | pass rate |
| 3 | B4 (R0's wait) | >= 9 economy-only | cash, farm rate |
| 4 | B3 (spikes by fork) | 9 unpaid-lives seats to pass (11 with the two behind on both); 58 seats gain 1-17 lives at no cost | lives, lives lost |
| 5 | T1 | 0 (reading) | - |

Build order differs from rank: B3 first (small, certain, free lives: it is what "beat the pros in the same
situation" asks of the 53 farm-only seats), then T1 / T2 / B5, then B2, B1, B4(b). L3 (pro loadout) before reading
any hold or economy count as play.

---

## 8. Doubts and things not checked

1. All counts in section 5 were made by hand from grep output; +-1 or 2.
2. Why the frozen_river spikes miss and why shipyard has none: not read.
3. Red Hot Spikes' capacity and lifetime were not read; "placed too early and used up" is not excluded for the
   1-3 life losses.
4. D1's "8 of 8" is 8 games of one loadout; the rate over 177 was not counted.
5. The `eco_value 978 at end` basis was read from the log line only, not from `economy/moves.py`.
6. The frozen hold's longer window for the bot (section 3.5) was not tested for bias.
7. Fail-file ticks of P are "offset placed from this run's T(1)"; reference-file ticks are record ticks. The two
   were not reconciled beyond the examples.
8. Only one fidelity case was looked at (DUDOTXX/1 sim_off); the 18 sim_off seats were not read.
9. `scan.py --around` on a ladder log: judged from code, not run.
10. PLAN §5.A and `docs/PLAN.md` §2 were not re-read in this session; the doctrine is taken from the task brief
    and CLAUDE.md.

## 9. leak-gate on round 1

Run: `ladder.py run --version leak-gate-01c5041-44136fa3 --round 1 --procs 6` (232 games, exit 0, about 13 minutes
with another agent on the machine), then `ladder.py table ... --no-fail-files`. Output under
`game_data/league/ladder/leak-gate-01c5041-44136fa3/own/r1/`.

Result [M]: **identical to enact-fix in round 1.** The round table, all 118 failing rows (same fixtures, same
lives, holds and FW to the decimal), the pass rate (102 of 214; H1 31, H2 81, H3 24) and the five worst are the
same. `ladder.py diff` was not run (the two printed tables were compared by reading). So leak-gate's C1 / C3 / C5 do
not act in round 1 (the gate is 25 lives, the round-1 forecast leak is 20; R0 is untouched). Whether leak-gate
moves rounds 2-5 is not known from this.
