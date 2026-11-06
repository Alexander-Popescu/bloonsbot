# Loadout meta and the lottery tower (2026-11-05)

Two owner questions after 20 real Battle Arena matches (E10). Data: the real-match dataset
(`game_data/datasets/real_matches`, 320 records, 306 pro player-matches by the loadout table's own selection:
`loadouts._pro_players`, rooms ZOMG / BFB / BFB Club / tournament, boss rooms out, players dead before round 10 out),
the loadout table `bloonsim/decision/loadouts.json`, the pro lines `bloonsim/decision/plans/pro/`, and the E10
session logs `game_data/live_sessions/e10_match*/{summary.json,act.jsonl}`. Scripts: the scratchpad's
`pro_loadouts.py`, `ds_lottery2.py`, `live_fourth.py` (one pass each over the repo's own readers).

Reading the numbers: a "player-match" is one side of one recorded match; win rates are over player-matches with a
known winner. Tier paths are `path0-path1` tiers of the player's most-upgraded non-farm tower. Samples are small
(the whole pro pool is 153 matches), so anything under n 10 is a hint, not a rate.

## 1. Loadouts that win without the Ace

### 1.1 Where the current line stands

| key | n | W-L | win rate | main defence (most common tier path) | farms / banks median | median win round |
|---|---|---|---|---|---|---|
| BananaFarm+Bloonchipper+MonkeyAce (ours) | 27 | 12-15 | 0.44 | MonkeyAce 3-2 (7), 2-0 (4), 2-3 (4) | 4 / 1 | 21 |

Per pick, over the 306 pro player-matches: MonkeyAce is in 38 and wins 0.39 (15-23), the worst of the common
towers (BoomerangThrower 0.59 n 81, CobraMonkey 0.54 n 53, DartlingGun 0.53 n 107, MonkeyBuccaneer 0.53 n 32,
GlueGunner 0.51 n 81, BananaFarm 0.51 n 207, Bloonchipper 0.48 n 84, MonkeyApprentice 0.47 n 50; HeliPilot 0.76 n 25
is an aircraft; SuperMonkey 0.32, SniperMonkey 0-8). Aircraft vs none, farm lines only: air 28-24 (0.54, n 52, the
Heli carries it), no air no manual-aim 38-41 (0.48, n 80), no air with Dartling / Mortar 40-35 (0.53, n 75).

### 1.2 Candidates: no aircraft, no manual-aim tower, a farm (the bot's constraints)

Every row has a pool line (`plans/pro/_pool/<key>.json`); "map lines" = per-map line files with recorded spots.

| key | n | W-L | win rate | maps (top) | median win rd / loss rd | farms / banks med | towers med | first farm rd | main defence tier paths | map lines | bot can play now |
|---|---|---|---|---|---|---|---|---|---|---|---|
| BananaFarm+Bloonchipper+MonkeyApprentice | 22 | 13-9 | 0.59 | battle_sands 5, shapes 3, interchange 3, pinball_wizard 2, supermonkey 2, +7 | 15 / 15 | 3.5 / 1 | 11.5 | 1 | Apprentice 2-3 (9), 2-1 (4), 2-2 (4) | 12: baggage_claim, battle_sands, cards, industrial_zone, interchange, pinball_wizard, riverside, shallow_river, shapes, snowy_castle, supermonkey, ying_yang | yes: pool + 12 map lines, verdicts ok, Apprentice trace-verified in the sim (audit §Ninja/Apprentice traces) |
| BananaFarm+MonkeyEngineer+SpikeFactory | 11 | 7-4 | 0.64 | the_rift 3, wattle_resorts 2, cards 2, +4 | 20 / 18.5 | 4 / 0 | 20 | 3 | SpikeFactory 4-2 (2), 2-4 (2), Engineer 2-3 (2) | 7: cards, frozen_river, mountain_pass, shapes, temple, the_rift, wattle_resorts | line yes; blockers: 20 towers a game (sentries / spike piles), Spike spots are track-end positional, no Chipper (every Chipper fix / spot table idle) |
| BananaFarm+Bloonchipper+BoomerangThrower | 7 | 4-3 | 0.57 | 7 maps, 1 each | 22.5 / 13 | 3 / 1 | 15 | 2 | Boomerang 4-2 (2), 2-3 (2), 2-4 (2) | 7: cards, indoor_pools, industrial_zone, mountain_pass, snowy_castle, supermonkey, the_rift | line yes; n too small to rank above the Apprentice; Boomerang itself is the best ground pick (0.59 n 81) |
| BananaFarm+MonkeyApprentice+MonkeyBuccaneer | 4 | 3-1 | 0.75 | water maps only (ying_yang, riverside, indoor_pools, swan_lake) | 15 / 14 | 3 / 0 | 10.5 | 2 | Apprentice 2-3 (2) | 4 | water maps only |
| BananaFarm+Bloonchipper+MonkeyBuccaneer | 3 | 2-1 | 0.67 | snowy_castle 2, swan_lake | 24 / 19 | 5 / 2 | 16 | 1 | Buccaneer 4-2 (2) | 2 | water maps only |
| BananaFarm+DartMonkey+SuperMonkey | 5 | 2-3 | 0.40 | temple 3 | 17.5 / 29 | 4 / 1 | 18 | 1 | DartMonkey 2-3 (3) | 3 | weak |
| BananaFarm+MonkeyApprentice+SuperMonkey | 6 | 1-4 | 0.20 | 6 maps | 46 / 30.5 | 12.5 / 2 | 42 | 1 | Apprentice 2-3 (3) | 6 | weak, late-game only |

Excluded by the owner's rules: BananaFarm+DartlingGun+GlueGunner (45, 21-24, 0.47), BoomerangThrower+CobraMonkey+
DartlingGun (29, 17-11, 0.61), BananaFarm+BoomerangThrower+DartlingGun (18, 12-6, 0.67), BananaFarm+BombTower+
DartlingGun (8, 4-4): Dartling is manual-aim. BananaFarm+GlueGunner+HeliPilot (9, 8-1, 0.89; Heli 3-2 / 4-2) is the
strongest line in the data but an aircraft (Pursuit follows bloons, still a flight path over the track).

### 1.3 Ranking and recommendation

1. **BananaFarm+Bloonchipper+MonkeyApprentice**: recommended. The largest no-aircraft sample (22), 0.59 against
   the Ace line's 0.44 in the same rooms, and it keeps two of our three towers: the farm policy, the Chipper spots,
   the Chipper fixes and targeting all carry over; only the Ace's rung changes. The Apprentice is a ground tower with
   no flight state (match 15's broken forecasts), a fixed pro spot (matches 17 / 19), no path change to enact. Pro
   pattern: farm round 1, Apprentice round 2 then its path-1 tier, Chipper round 3 on Strong, Apprentice to 2-3
   (the cards line `plans/pro/cards/BananaFarm+Bloonchipper+MonkeyApprentice.json`: farm, farm tier, Apprentice,
   Apprentice p1, Chipper, Strong, Chipper tier); 3-4 farms, one Bank, about 11 towers a game; wins come early
   (median round 15: the rush line, not the late game).
   Blockers: per-map spots exist for 5 of the 16 maps E10 drew (battle_sands, cards, riverside, supermonkey,
   ying_yang); the other 11 fall back to the pool line's coverage spots, the failure mode of matches 17 and 19
   (the Ace line covers 9 of 16). Our one Apprentice match (match 3, concrete_alley) is no evidence: every placement
   failed in the enactor's first week.
2. BananaFarm+Bloonchipper+BoomerangThrower: the fallback to test next (7 games, 4-3; the Boomerang's 0.59 over
   81 picks is the best ground tower in the data; 4-2 late).
3. BananaFarm+MonkeyEngineer+SpikeFactory: 7-4 but 20 towers a game and track-end spike positioning: against the
   owner's "fewer towers, more upgrades".

Open item for the owner: HeliPilot lines (8-1 with the Glue) are the best numbers in the dataset; they are
aircraft, so left out of the ranking on the question's premise.

## 2. The lottery (random fourth) tower

### 2.1 What the pros do

The pro rooms do not roll a fourth tower: 0 of 282 ZOMG / BFB / BFB Club records have `lottery_tower` (every
player holds exactly 3 towers; the table's `lottery_seen` is empty on every pro row). The roll is a lower-arena
lobby rule: Ceramic / Ceramic Club (10 records), Current Tournament (4), Lead Club (3), White (1), 1 ZOMG, plus two
of our own private recordings. Over those 20 records (39 player-matches, our opponents' level, not ZOMG level):

- placed 29 of 39 (74 %); win rate placed 14-11 (0.56), not placed 3-7 (0.30);
- when placed it is a real tower: median top tier 6 (a 2-4 / 4-2), first placed round 0-14 for most, several
  players make it their main defence (Apprentice x36 placed over 80 rounds, Glue x34, Ninja x13);
- by type (placed / seen, wins when placed): Apprentice 5/5 (3-1), Ninja 3/3 (3-0), Ace 3/3 (2-1), Sub 2/3 (1-1),
  Sniper 2/4 (1-1), SuperMonkey 2/3 (0-2), Spike 2/2 (1-1), Heli 2/2 (0-1), Buccaneer 1/1 (1-0), Tack 1/1 (1-0),
  Glue 1/2 (1-0), Bomb 1/3, Dart 1/2 (0-1), Ice 1/1 (0-1), Village 1/1 (0-1); never placed: Dartling 0/1,
  Boomerang 0/1.

### 2.2 What the bot did (E10, 17 decided matches; `act.jsonl` effects)

The line never holds the fourth tower (`loop.line.towers` is always the three picks); every fourth-tower placement
came from the fixes (scan / threat / kill / reaction), which see the whole loadout (`follow_loadout`). Mortar
(3 matches) was never placed by the owner's rule.

| match | map | 4th | placed | spend on it (towers + tiers) | share of tower spend | result |
|---|---|---|---|---|---|---|
| 4 | supermonkey | NinjaMonkey | 6 | $10,900 | 45 % | loss r25 |
| 6 | glacier | DartMonkey | 5 | $5,215 | 45 % | loss r18 |
| 8 | battle_river | MonkeySub | 1 | $2,950 | 60 % | loss r5 |
| 9b | park | BombTower | 3 | $14,550 | 43 % | loss r34 |
| 10b | yellow_brick | CobraMonkey | 2 | $5,200 | 16 % | loss r23 |
| 14 | battle_sands | IceTower | 3 | $2,475 | 6 % | loss r25 |
| 20 | farmyard | NinjaMonkey | 1 | $1,700 | 6 % | loss r16 |
| 2 | frozen_river | MonkeyEngineer (Dartling line) | 1 | $450 | 9 % | loss r16 |
| 5 | ying_yang | MonkeySub | 1 | $2,950 | 17 % | win r21 |
| 13 | swamp | MonkeyApprentice | 1 | $8,850 | 18 % | win r28 |
| 18 | wattle_resorts | MonkeyEngineer | 3 (3 sold) | $5,800 | 26 % | win r16 |
| 17 | cards | BombTower | 3 (1 sold) | $7,550 | 28 % | win r21 |
| 11 | mine | TackTower | 0 | - | 0 | win r17 |
| 12 | battle_sands | MortarTower (banned) | 0 | - | 0 | win r19 |
| 7c | ying_yang | MortarTower (banned) | 0 | - | 0 | win r19 |
| 15 | battle_sands | MortarTower (banned) | 0 | - | 0 | loss r30 |
| 16 | riverside | MonkeyVillage | 0 | - | 0 | abandoned r19, leading 147-73 |
| 19 | cards | none rolled | - | - | - | loss r12 |

Placed: 4-8 (0.33). Not placed: 3-1 (+1 abandoned while leading). The split that matters is the spend share:
all four matches where the fixes put over 40 % of the tower budget into the lottery tower lost (5-6 copies of a
$200-$500 tower, matches 4 and 6; a $14.5k Bomb pile, 9b), the four matches at 17-28 % with one upgraded copy
(or copies sold again) all won. Matches 1 and 3 (Sniper, Mortar) are from the first enactor days and carry no
information.

### 2.3 Verdict and rule

The lottery tower neither helps nor hurts by itself: it hurts the way we use it. The fixes treat it as the
cheapest marginal defence (no pro spot, no tier path, no line step), so under pressure they scatter copies of it
instead of buying the line's tiers, the exact "too many towers, focus on upgrades" complaint. The pros at this
level place it in 74 % of games and win more when they do, but as one tower upgraded to tier 6.

Rule (b with a budget and a type gate), the data for each clause above:

1. The line never places the fourth tower (as today). It enters only through the scan / kill / threat picks.
2. One copy. A second copy of the lottery type is not a candidate while the line's main defence tower is below
   its line tier; a further copy never (matches 4, 6, 9b: 5-6 copies, 43-45 % of the budget, three losses).
3. Budget: its cumulative spend stays under 25 % of the tower spend while the line's rungs are open (the four
   wins sat at 17-28 %; the losses at 43-60 %).
4. Upgrades over copies: once placed, its tier path is the pro path of the type (Ninja 4-2, Bomb 3-0 then 4-2,
   Sub 4-2, Apprentice 2-3, Engineer 2-3, Buccaneer 3-2, Tack 2-3, Glue 2-3 / 2-4, Spike 4-2), so the upgrade
   preference of `scan.prefer_upgrade` applies to it like a line tower.
5. Type gate from the pro data: take Ninja, Apprentice, Sub, Bomb, Engineer, Buccaneer (water), Tack, Glue,
   Spike, Boomerang, Ice; skip DartMonkey (pick 0.38, pros place it 1/2 and lose, our match 6), SniperMonkey
   (0-8 as a pick, 2/4 placed), SuperMonkey (0.32, 0-2 placed), MonkeyVillage (0.35, 0-1); Dartling and Mortar
   stay banned; HeliPilot and Ace follow the aircraft decision of section 1.

Never placing it (a) is wrong on the pro data (0.30 vs 0.56 at this level) and would also drop the two wins
where the Bomb / Engineer carried the mid game. Treating it per type exactly as the pros (c) has no sample behind
it yet (1-5 games per type); the type gate above is the usable part of it.
