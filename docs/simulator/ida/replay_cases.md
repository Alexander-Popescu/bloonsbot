# Replay cases: seats whose sim lives leave the record's in rounds 1-5

Base validity run of the pool (`tools/validity_seats.py --run`, 12 parts, files `game_data/league/smoke/vs_b1..12.json`
in the `ida-bloon` worktree, code at 3fa53496): 34 records, 68 seats.

| band | seats | median | worst | seats with a difference |
|---|---|---|---|---|
| rounds 1-5 | 68 | 1.0 | 17 | 42 |
| rounds 6-10 | 68 | 5.5 | 52 | 58 |

Largest round-5-end differences (sim - record): DUDODGR/0 -17, DUDOPKK/1 -16, DUEKKVK/0 +15, DUEKCRA/0 -11,
DUAFLPX/0 -9, DUEKWXS/0 -9, then DUDOKRY/1, DUDOLAO/1, DUDOPGU/0 -7.

Skipped for powers outside the bot's rules: DUDOPKK/1 (SabotagePower_KnockOut at t2163, first difference t2694),
DUEKWXS/0 (TrackPower_LightningBolts at t4993, first difference t5123).

## DUEKCRA/0 shapes (-11 at the end of round 5)

- Board: MonkeyFarmer 0/0 (100,24), BananaFarm 2/0 (96,61), MonkeyApprentice (142,184), First; 0/1 (Fireball) in
  round 2, 1/1 from t3203. Sim and record boards agree; no refusals, no powers but DualEcoBoost (t1754).
- t2786 (round 2, the round's last bloons): the sim loses 1 life to a round Red that entered the track as a child
  (first seen past the track start); the record has no loss until t2896. From there each wave loses the same
  bloons within a few ticks in both (round 3 sends: 13 Red, 18 Blue), with the sim 1-3 lives behind; at the end
  of round 3 sim 131, record 133.
- Status: unknown. The record carries lives only, not which bloon the game popped; the sim's extra leak is a Red
  child near the track end (a Blue popped late by the Fireball / bolt). Next step: the sim's pops of that Blue
  (tick, distance, which weapon) against the Apprentice's 0/1 weapons (Fireball AoE range 72 on impact, bolt
  pierce 3).

## DUDODGR/0 the_rift (-17 at the end of round 5)

- Board at the first part (t3930, round 4): MonkeyFarmer, MonkeyAce 0/0 (157,177) Any, BananaFarm (the
  Bloonchipper was sold at t3144). The only defence is a 0/0 Ace.
- Round 4 is a rush the seat mostly leaks in both (record 142 -> 102 over t3813-4189); the sim leaks the same
  bloons a few ticks earlier or later, differing by 1 at t3930 (Green 785 sent leaked in the sim).
- Status: unknown; aircraft (Ace) behaviour, outside this audit's area (`docs/simulator/ida/aircraft.md`).

## DUEKKVK/0 shallow_river (+15 at the end of round 5)

- Board at t4668 (round 4): BananaFarm 1/0 (217,23), MonkeyAce 0/0 (111,196) Any with recorded TowerCommand inputs
  (t3257-3276, t4556-4571), Bloonchipper 0/0 (132,131) Strong (placed t3737, target set t4229), MonkeyFarmer.
- First part in round 2 (t2651, -1), then in round 4 the sim leaks fewer: at t4668 sim 112 / record 108; at +120
  sim 109 / record 102. Round 4: the sender's PinkSpaced1 groups (21 Pinks) and the round's Reds / Greens / Blues;
  the sim pops 19 of 21 Pinks whole, leaks children (Red / Blue) only.
- Status: identified as the Chipper + Ace pair holding better in the sim; not pinned. To pin it: whether the Ace's
  TowerCommand inputs (flight path) are replayed, and the Chipper's grabs per tick against the Pink spacing.

## Not done (time box)

DUAFLPX/0 (-9, Apprentice; EcoChoke at t3138, an eco power) and DUDOKRY/1 (-7) were not run. No fix was made, so
there is no before / after.
