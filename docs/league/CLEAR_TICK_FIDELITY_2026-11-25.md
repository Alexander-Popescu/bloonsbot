# Clear-tick fidelity (2026-11-25)

A field's clear is the tick its round's own top-level bloons are all gone, after every natural wave has spawned
(`match/rounds.py:489-495`, `cpp/full/fs_round.cpp:613-617`). This compares the recorded clears with the simulated
ones. The comparison does not depend on lives. Written by `tools/clear_facts.py`
(`--all P/N --rounds A-B --out F`, then `--table F ...`).

## Definitions

- **Recorded host clear (slot 0)**: the tick of the first `HostStartingARound` the host sends for round r+1 whose
  delay is the host-clear clause. The delay is `host_time` x 60 minus the message tick: 262-280 ticks for "host clear
  +4.5 s", or 110-130 ticks for "both done, host last +2.0 s".
- **Recorded guest clear (slot 1)**: the guest's own `OpponentRoundComplete` for round r.
- **Clear tick into the round**: both clears are measured from the record's round start. The replay is the
  `.btdbreplay` of the record. Client 0 is taken as the host.
- **Simulated clear**: the record replayed by `validity.RecordGame` "base" with the recorded round starts imposed, so
  every round starts in step. Its clear is the first `round_completed` of the field before the next round's start.
  - "Not clear": the simulated field had not cleared when the next round started.
  - "Record never": the record reports no clear for that field-round.
- **Sent**: the opponent's `SendBloons` from 300 ticks before the round start.
  - Rounds 1-4: up to the clear.
  - Rounds 5-20: up to the next round start.
- **Towers**: the record's board at the recorded clear, or at the next start when the record has no clear.
  - Defence excludes Banana Farm, Monkey Bank and Monkey Farmer.
  - Defence value is `league.reference.tower_value`.
- **Held**: the round's own bloons (natural and their children, not sent) alive on the simulated field one tick
  before the recorded next start.

## Rounds 1-4 (105 records)

Field-rounds with a recorded clear: 583. The simulated field was not clear by the next start in 27 of them (4.6 %):
1 / 10 / 8 / 8 in rounds 1-4, 15 of them with sent bloons. Over the 556 with both clears, sim - rec in ticks:

| group | n | median | p10 / p90 | within 10 |
|---|---|---|---|---|
| all | 556 | 0 | -27 / +23 | 370 |
| round 1 | 117 | 0 | -4 / +5 | 102 |
| round 2 | 122 | 0 | -22 / +36 | 77 |
| round 3 | 160 | 0 | -44 / +33 | 100 |
| round 4 | 157 | -1 | -33 / +23 | 91 |
| no sent bloons | 324 | 0 | -13 / +7 | 255 |
| sent bloons | 232 | 0 | -37 / +49 | 115 |

One defence tower and no sent bloons, groups with 7+ cases (n both; median; range; not clear):

| tower | n | median | range | not clear |
|---|---|---|---|---|
| Dartling 0/0 | 77 | 0 | -112..+92 | 2 |
| Heli 0/0 | 21 | +1 | -22..+21 | 0 |
| Engineer 2/0 | 16 | 0 | -34..+103 | 0 |
| Dartling 0/1 | 15 | -1 | -27..+12 | 1 |
| Buccaneer 0/0 | 13 | +1 | -2..+5 | 0 |
| Engineer 1/0 | 12 | -1 | -43..+19 | 0 |
| Engineer 0/0 | 11 | +1 | -2..+3 | 0 |
| Buccaneer 0/1 | 11 | 0 | -137..+137 | 0 |
| Ace 0/0 | 7 | 0 | -44..+30 | 2 |
| Apprentice 1/0 | 7 | -4 | -113..+2 | 0 |
| Apprentice 0/0 | 3 | +1 | 0..+3 | 1 (DUEKUCB/0/r2) |

Single changes to the Apprentice 0/0 were tried on its four field-rounds: range x1.05 and x1.10, cooldown x0.9,
pierce +1, Radius-less projectile radius +2 and +4 px, bolt speed x1.2. None makes DUEKUCB/0/r2 clear near the
record without moving an agreeing case by 100+ ticks. DUEKWVA/0/r2 moves from +1 to anywhere between -149 and +267
(or not clear) under these changes. The cases that fall far off are all-or-nothing: either one bloon gets past a
covered stretch of path and walks on to the next one, or none does.

## Rounds 5-20 (102 records, 2040 field-rounds)

Notes for this table and the next:

- "n both" counts the field-rounds with a recorded and a simulated clear; the next five columns are over those.
- "Not clear" is over the field-rounds with a recorded clear.
- "Record never" is over the field-rounds where the record reports no clear, counting those the simulation clears.

| band | sent | n both | median sim-rec | p10 / p90 | within 10 | within 30 | not clear | sim clears, record never |
|---|---|---|---|---|---|---|---|---|
| 5-8 | all | 676 | 0 | -25 / +25 | 64% | 83% | 18 of 694 (3%) | 9 of 94 |
| 5-8 | sent | 337 | 0 | -44 / +37 | 54% | 74% | 8 of 345 (2%) | 9 of 75 |
| 5-8 | no sent | 339 | 0 | -13 / +12 | 74% | 91% | 10 of 349 (3%) | 0 of 19 |
| 9-12 | all | 658 | 0 | -18 / +23 | 68% | 87% | 4 of 662 (1%) | 7 of 16 |
| 9-12 | sent | 281 | 0 | -27 / +35 | 58% | 81% | 3 of 284 (1%) | 3 of 8 |
| 9-12 | no sent | 377 | 0 | -10 / +18 | 75% | 92% | 1 of 378 (0%) | 4 of 8 |
| 13-16 | all | 341 | 0 | -37 / +30 | 63% | 78% | 5 of 346 (1%) | 1 of 20 |
| 13-16 | sent | 153 | 0 | -40 / +47 | 54% | 75% | 1 of 154 (1%) | 1 of 11 |
| 13-16 | no sent | 188 | 0 | -35 / +24 | 70% | 80% | 4 of 192 (2%) | 0 of 9 |
| 17-20 | all | 203 | 0 | -17 / +16 | 73% | 91% | 1 of 204 (0%) | 0 of 4 |
| 17-20 | sent | 90 | 0 | -13 / +44 | 67% | 87% | 0 of 90 (0%) | 0 of 0 |
| 17-20 | no sent | 113 | 0 | -17 / +10 | 79% | 94% | 1 of 114 (1%) | 0 of 4 |

On this measure the engine tracks the game to round 20. The median is 0 in every band, and the not-cleared share
stays at 0-3 %. With sent bloons on the field the spread is wider (p10/p90 about -40/+40) than without (about
-15/+15).

### The bot's towers: fields whose defence value is at least half Apprentice and Chipper (216 field-rounds)

| band | n both | median sim-rec | p10 / p90 | within 10 | within 30 | not clear | sim clears, record never |
|---|---|---|---|---|---|---|---|
| 5-8 | 76 | -1 | -24 / +24 | 75% | 84% | 0 of 76 | 0 of 6 |
| 9-12 | 69 | 0 | -27 / +21 | 65% | 86% | 1 of 70 | 1 of 1 |
| 13-16 | 44 | 0 | -38 / +35 | 70% | 77% | 0 of 44 | 0 of 0 |
| 17-20 | 19 | -1 | -6 / +8 | 89% | 100% | 0 of 19 | 0 of 0 |

Tier groups with 5+ cases (rounds 5-20). A field-round counts in every group one of its Apprentices or Chippers
belongs to.

| tier group | n both | median | p10 / p90 | within 10 | within 30 | not clear |
|---|---|---|---|---|---|---|
| Apprentice 0/x | 23 | 0 | -2 / +7 | 83% | 91% | 1 of 24 |
| Apprentice 1/x | 33 | 0 | -21 / +21 | 61% | 85% | 0 of 33 |
| Apprentice 2/x | 160 | 0 | -18 / +24 | 74% | 86% | 1 of 161 |
| Apprentice x/0 | 59 | 0 | -6 / +19 | 81% | 88% | 0 of 59 |
| Apprentice x/1 | 77 | 0 | -27 / +18 | 69% | 87% | 1 of 78 |
| Apprentice x/2 | 29 | 0 | -41 / +35 | 62% | 76% | 0 of 29 |
| Apprentice x/3 | 42 | 0 | -3 / +18 | 79% | 88% | 0 of 42 |
| Chipper 0/x | 53 | 0 | -60 / +35 | 53% | 72% | 0 of 53 |
| Chipper 1/x | 17 | -1 | -63 / +4 | 65% | 82% | 0 of 17 |
| Chipper 2/x | 15 | -2 | -63 / +22 | 60% | 73% | 0 of 15 |
| Chipper 3/x | 5 | +4 | -6 / +16 | 80% | 100% | 0 of 5 |
| Chipper x/0 | 60 | 0 | -34 / +24 | 63% | 82% | 0 of 60 |
| Chipper x/1 | 15 | +4 | -60 / +75 | 40% | 67% | 0 of 15 |
| Chipper x/2 | 6 | -2 | -16 / +16 | 67% | 100% | 0 of 6 |
| Chipper x/3 | 5 | -5 | -38 / +4 | 80% | 80% | 0 of 5 |

Chipper fields spread most widely (p10 about -60). The simulated Chipper field clears early more often than late.

### Fields the simulation had not cleared by the recorded next start

No band passes 15 % not cleared, so every case of rounds 5-20 is listed: 28 cases.

Grouped by the hardest of the round's own bloons still on the simulated field (natural and children): plain 21,
regrow 4, camo 3. There is no MOAB-class, ceramic or lead case.

The ten with the most bloons left:

"Top-level" counts the round's own top-level natural bloons still alive. These are the ones that keep the clear
from happening; children do not count toward it.

| record | field | round | sent | defence | held one tick before the recorded start | top-level |
|---|---|---|---|---|---|---|
| DUEKVDD | 1 | 16 | 0 | Boomerang 4/0, Chipper 2/1 | 30 (Yellow 9, Green 7, Black 4, White 3, Red 3, Zebra 2, Pink 2), 261-455 px, camo 2, regrow 7 | Zebra x2 |
| DUDOPKK | 1 | 16 | 0 | Buccaneer 2/3, 2/2, 0/0, Boomerang 2/2 | 22 (Blue 7, Green 5, Yellow 5, Red 3, Zebra 2), 410-933 px, camo 4, regrow 2 | Zebra x1 |
| DUEFLSX | 1 | 7 | 0 | Ace 2/0, Chipper 0/0 | Red 18, 224-782 px | Red x10 |
| DUDODLF | 0 | 6 | 0 | Dartling 0/0, Cobra 1/0 x5 | Red 15, 235-571 px | Red x9 |
| DUDOKRY | 1 | 7 | 0 | Ace 0/0, Chipper 0/0 | Red 15, 245-486 px | Red x4 |
| DUDOVMX | 1 | 16 | 60 | Dartling 2/1 x2, Glue 2/3 | 15 (Red 7, Green 4, Yellow 3, Zebra 1), 429-1000 px, regrow 2 | Zebra x1 |
| DUEFYEU | 1 | 6 | 0 | Apprentice 1/1, Cobra 1/0, Cobra 1/3 | Red 11, Blue 3, 198-775 px | Red x6, Blue x2 |
| DUDOOBH | 0 | 9 | 25 | Dartling 0/1 x2, Cobra 1/0 x3 | 10 (Green 7, Yellow, Red, Blue), 253-607 px, regrow 10 | Yellow x1 |
| DUDOBHC | 1 | 13 | 0 | Engineer 4/0, Spike Factory 1/0 | 9 (Yellow 4, Green 3, Blue 2), 742-987 px, regrow 9 | Yellow x1 |
| DUEKFFT | 0 | 9 | 24 | Apprentice 2/1, 0/1, 0/1 | 9 (Red 3, Yellow 2, Blue 2, Green 2), 462-837 px, regrow 9 | Yellow x1 |

Two kinds of case:

- **Rounds 6-7:** 4 to 10 of the round's own reds, never popped, walking at about 200-780 px (DUEFLSX, DUDODLF,
  DUDOKRY, DUEFYEU). These are the all-or-nothing escapes seen in rounds 1-4.
- **Rounds 9-16:** one or two top-level bloons left, a Zebra or a regrow Yellow, among their children. In 4 cases
  the leftovers are regrow children.

No case leaves a MOAB-class, ceramic or lead bloon.

## Doubts

- The host-clear clause is read from a delay rounded to a few ticks, and client 0 is taken as the host.
- "Not clear" is censored: the simulated clear could fall anywhere after the recorded next start.
- The record has no per-bloon data, so the size of a simulated field's leftovers is not compared with the game's.
- The towers come from the record's actions (`board`), which leaves out power towers.
- Records end at a death or at the end of the capture, so later bands hold fewer records. They are the longer,
  stronger games.
- Some records give no field-round for rounds 5-20 (DUDOCSF, DUDODKE, DUDOEDC, DUEKKKD, DUEKGSV, DUEKSOE,
  DUEKWGM). Either their replay stops before round 6's start or the record has no round-5/6 start; which one was not
  checked.
- "Record never" is large in rounds 5-8 (94 field-rounds). The record has no host-clause message or guest
  `OpponentRoundComplete` for those fields. In most of them (85 of 94) the simulation does not clear either.
- The kind grouping takes the hardest bloon among everything held, children included. The "top-level" column
  names what holds the clear.
