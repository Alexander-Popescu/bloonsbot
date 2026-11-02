### Pro timing tables for the human-timing layer (2026-11-01)

Input for the live bot's timing layer (`docs/live/ACCOUNT_SAFETY_2026-11-01.md` §4.1: gaps between actions, the
pause before a first upgrade, eco sends, aim). Built by `tools/timing_tables.py` from the real-match dataset
(`game_data/datasets/real_matches`, 320 records) restricted to the pro rooms (`propos.select_records(recs, "pro")`,
the same 285 matches the reaction model `bloonsim/decision/human_reactions.json` is fitted on; all 285 are Battles TV
replay records). Output: `bloonsim/decision/human_timing.json` (keys described in its `meta.keys`). No match runs,
no sim: every number is read off the records.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/timing_tables.py [--dataset DIR] [--out FILE]

Units: seconds = record ticks / 60 (the replay's net-tick clock, 60 per second; Battles has no fast-forward).
Quantiles: `dataset_tables.quantiles` (numpy linear interpolation). Boss arenas are included, as in the reaction
model (timing is not economic).

#### (a) Gap between consecutive spending actions inside a rush window

Spending action = `humanreact.SPEND_TYPES` (place, upgrade, sell, tower ability, power), a power only when defensive
(Tower / Track category), as the reaction model counts it; `TowerCommand` / `SetTargeting` are not spends. Rush window
= `dataset_tables.rush_events` (first spawn to 30 s after the last wave spawned), threat class = the rush `family`
(the class `humanreact.threat_class` returns). A gap is between two consecutive spends of the defender that both lie
in the window; a gap two overlapping rushes share counts once. "Outside" = two consecutive spends of a player that
both lie outside every rush window against that player (round >= 1).

| class | n | p10 | p25 | p50 | p75 | p90 |
|---|---|---|---|---|---|---|
| all (in rush) | 22289 | 0.117 | 0.167 | 0.467 | 2.43 | 7.63 |
| Blimp | 8528 | 0.100 | 0.150 | 0.267 | 0.88 | 2.83 |
| Ceramic | 353 | 0.117 | 0.167 | 0.433 | 1.20 | 3.63 |
| Rainbow | 914 | 0.117 | 0.167 | 0.383 | 1.45 | 3.93 |
| Lead | 1351 | 0.133 | 0.183 | 0.533 | 2.08 | 5.67 |
| BWZ | 3283 | 0.133 | 0.250 | 0.767 | 3.58 | 8.86 |
| YP | 8574 | 0.133 | 0.183 | 0.533 | 2.90 | 8.07 |
| RBG | 1533 | 0.450 | 1.82 | 5.97 | 12.8 | 19.9 |
| outside rush windows | 29162 | 0.117 | 0.167 | 0.533 | 3.70 | 11.8 |

The distribution has two modes: click runs (a quarter of all gaps under 0.17 s, a tenth under 0.12 s: upgrade
chains, hotkeys) and waits of seconds (cash, looking). The harder the rush, the more the gaps sit in the fast mode
(Blimp p75 0.9 s; RBG rushes are barely answered, p50 6 s).

#### (b) Placement to that tower's first upgrade

Per placed tower (player, placement ordinal), the first `UpgradeTower` on it; towers never upgraded are only in
`upgraded_share`.

| tower | upgraded / placed | p10 | p25 | p50 | p75 | p90 |
|---|---|---|---|---|---|---|
| all | 8861 / 10503 | 0.25 | 0.42 | 0.92 | 6.8 | 29.9 |
| BananaFarm | 2265 / 2312 | 0.34 | 0.58 | 1.97 | 8.2 | 17.7 |
| CobraMonkey | 1017 / 1033 | 0.30 | 0.45 | 0.75 | 2.4 | 5.5 |
| Bloonchipper | 657 / 900 | 0.09 | 0.33 | 0.70 | 12.0 | 112 |
| DartlingGun | 717 / 807 | 0.33 | 0.57 | 4.60 | 30.9 | 59.2 |
| MonkeyApprentice | 680 / 708 | 0.27 | 0.40 | 0.73 | 5.2 | 23.1 |
| SuperMonkey | 556 / 579 | 0.27 | 0.38 | 0.68 | 4.9 | 44.6 |
| MonkeyAce | 371 / 379 | 0.05 | 0.07 | 0.35 | 7.5 | 70.5 |
| GlueGunner | 332 / 343 | 0.22 | 0.38 | 0.60 | 1.4 | 5.3 |
| DartMonkey | 320 / 348 | 0.22 | 0.40 | 1.09 | 6.9 | 39.6 |
| BoomerangThrower | 293 / 309 | 0.17 | 0.35 | 0.62 | 4.0 | 18.8 |
| TackTower | 256 / 290 | 0.26 | 0.32 | 0.48 | 2.1 | 18.9 |
| MonkeyBuccaneer | 216 / 229 | 0.47 | 0.65 | 5.55 | 25.1 | 53.3 |
| MonkeyEngineer | 194 / 211 | 0.10 | 0.19 | 0.60 | 5.7 | 23.3 |
| SniperMonkey | 190 / 198 | 0.30 | 0.90 | 3.75 | 35.5 | 113 |
| NinjaMonkey | 158 / 164 | 0.30 | 0.40 | 0.73 | 1.8 | 20.0 |
| SpikeFactory | 145 / 157 | 0.30 | 0.37 | 0.70 | 4.7 | 14.6 |
| BombTower | 135 / 149 | 0.07 | 0.08 | 0.25 | 1.0 | 4.8 |
| HeliPilot | 114 / 125 | 0.10 | 0.25 | 1.33 | 26.3 | 108 |
| MonkeySub | 106 / 107 | 0.48 | 0.57 | 1.93 | 18.7 | 77.4 |
| MortarTower | 75 / 79 | 0.40 | 0.53 | 0.90 | 3.5 | 42.4 |
| MonkeyVillage | 45 / 70 | 0.29 | 0.67 | 3.60 | 18.8 | 47.7 |
| IceTower | 19 / 25 | 0.28 | 0.43 | 0.88 | 1.3 | 42.6 |
| MonkeyFarmer | 0 / 979 | - | - | - | - | - |

Most first upgrades follow the placement within a second (pooled p50 0.9 s): a pro places when the cash for the
first tier or two is there and clicks on. The long tail (p90 30 s) is towers placed early and upgraded rounds later.

#### (c) Eco sends

Eco send = `dataset_tables._is_eco_send` (income per dollar >= 0.035), one row per `SendBloons` message of the
record's `sends`; gap = consecutive eco sends of one player; same set = same bloonset, camo and regen flags.
89718 eco sends.

| gap | n | p10 | p25 | p50 | p75 | p90 |
|---|---|---|---|---|---|---|
| all | 89196 | 0.117 | 0.167 | 0.200 | 0.383 | 1.13 |
| same set | 85242 | 0.117 | 0.167 | 0.200 | 0.333 | 0.88 |
| different set | 3954 | 0.467 | 1.09 | 3.78 | 24.6 | 55.5 |

Burst share (an eco send whose previous or next eco send of that player is under 0.5 s away): **0.89**; share of
gaps under 0.5 s: 0.80. Pros eco by clicking one send button about five times a second, pause, and click again; a
switch to another set is 4 s after the last send of the old one (median).

#### (d) Dartling Gun / Mortar aim

Available: the pro records are replays, and the replay carries every aim-point message of the player
(`OpponentTargetPositionChanged`, mapped to `SetAimPoint` in `inputs/<match_id>.json`, absolute game coordinates =
tower position + the message's offset; `bloonsim/replay/mapping.py`). Tower life = placement to sale or the record's
last tick; per-tower rates only for towers standing at least 60 s. A gesture = a run of messages with gaps of at
most 30 ticks (the client sends the point about every 12 to 14 ticks while it moves). Distances in game pixels.

| | Dartling Gun | Mortar |
|---|---|---|
| towers / aim messages / tower minutes | 807 / 36427 / 4216 | 79 / 566 / 207 |
| towers with any aim message | 47 % | 100 % |
| messages per minute, all towers (p10 / p50 / p90; n) | 0 / 0 / 37.1 (689) | 0.29 / 1.39 / 8.1 (33) |
| messages per minute, aimed towers | 0.47 / 14.6 / 58.7 (341) | same as above |
| gestures per minute, aimed towers | 0.42 / 6.2 / 14.4 | 0.28 / 1.28 / 7.5 |
| move per message, px (p10 / p25 / p50 / p75 / p90) | 2 / 6 / 20 / 63 / 129 | 4 / 8 / 18 / 78 / 134 |
| move per gesture, px (p10 / p25 / p50 / p75 / p90) | 13 / 33 / 77 / 135 / 185 | 5 / 9 / 19 / 71 / 137 |
| messages per gesture (p50 / p90) | 1 / 7 | 1 / 2 |
| gesture length, s (p75 / p90) | 0.45 / 1.35 | 0 / 0.48 |

Half the Dartlings are never re-aimed after placement; the other half are steered a lot (six gestures a minute,
77 px each, drags up to a second). Mortars are re-aimed about once a minute by a short click (one message, 19 px).

#### Caveats: what the tables cannot see

* **No mouse paths, no clicks, no hold times.** The replay carries the game's messages, not the input device: a
  placement is one message whatever the cursor did, a hotkey and a click look the same, and a press's hold time is
  not recorded. The "Mouse path" and "Click shape" items of §4.1 cannot be fitted from this dataset; the aim drags
  (d) are the only cursor trajectory in it, sampled at the client's ~0.2 s send cadence.
* **Ticks are message arrival times** (`bloonsim/replay/record.py`: a decision's tick comes from its arrival), so
  network jitter and batching blur gaps under about 0.1 s; two clicks can arrive in one tick (23 same-tick upgrades of
  one tower in the pro set).
* **Pro rooms only** (ZOMG Superdome, BFB Colosseum, boss arenas, tournaments), no rank filter (replays carry no
  rank). Mixed rulesets of those rooms are pooled.
* **(a) is a mixture**: the gaps include waits for cash, so the slow mode is the economy, not the hand. The reaction
  delay to the first spend is in `human_reactions.json`, not here.
* **(b)** counts only towers that were upgraded; a tower placed and sold unupgraded is in the denominator only.
* **(d)**: Mortar has 33 towers of 60 s or more; the per-tower rates are thin. Why half the Dartlings never send a
  message (default aim kept, or a mode that does not send) is not visible in the replay.

#### How the timing layer should read this

Sample gaps from these tables instead of fixed or hand-picked lognormals. Inside a run of planned actions (an
upgrade chain, a reaction burst) draw from the fast part of (a) for the threat class (about 0.1 to 0.5 s: p10 to p50),
so the §4.1 floor of 150 ms is above about a fifth of pro gaps and can drop to about 100 ms; the seconds-long tail is set
by cash and decisions, not by the layer. A first upgrade right after a placement waits the tower's (b) quantile
(pooled p50 0.9 s, farms 2 s, Dartling 4.6 s), shorter than the 1 to 3 s §4.1 guessed. Eco goes out as bursts of
clicks on one button 0.12 to 0.38 s apart (p10 to p75 of the same-set gap), with the jitter on the burst start rather
than on every send; switching sets takes seconds. A Dartling the bot steers should move in short drags (one to seven
messages ~0.2 s apart, ~80 px) a few times a minute; a Mortar is re-aimed by a single click about once a minute.
