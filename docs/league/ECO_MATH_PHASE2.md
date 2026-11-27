# Economy math for Phase 2 (goldenPlan Task 2.1)

Read from the code and the game data on 2026-11-27, main at `ce47e3c2`. Nothing here was run: every number is read
from a data file or derived by arithmetic from it. The rules the engine composes are `DEFAULT_MODE = "Assault"`,
`DEFAULT_RULESET = "FreePowerups_BoostsOnly"` (`bloonsim/constants.py:208,210`); `Assault.mode`, `FreePowerups.mode`
and `BoostsOnly.mode` override no money, price, sell or unlock rule, so the values below are those of
`game_data/Assets/JSON/GameModeDefinitions/Default/Default.mode` (DM).

Section 8 lists what is unverified and the three choices this document makes that the build must not make again.

## 1. Clock, income, sale

| fact | value | source |
|---|---|---|
| tick | 1/60 s (`DT`), 60 Hz | `bloonsim/constants.py:25-26` |
| income period τ | 6.0 s = 360 ticks; payouts at ticks 360, 720, ... from match start, the remainder carries | DM:56 `GiveCashTimer`; `bloonsim/match/economy.py:5-7,183-188` |
| payout | `income * income_multiplier` added to cash each period | `match/economy.py:188` |
| starting cash / income / lives | 650 / 250 / 150 | DM:4, DM:57, DM:3 |
| income bounds | min 0, no max (`MaxGiveCashAmount` -1) | DM:59-60; `match/economy.py:104-110` |
| round 1 starts | 6 s after match start | DM:23 `InitialRoundDelay` |
| price modifier | 1.0, no per-round price rise | DM:62,64 |
| sale value | `trunc(f32(total_spent) * f32(0.8))`, `total_spent` = charged buy price + charged upgrade prices; a bank adds its balance | DM:63 `SellPriceModifier`; `bloonsim/engine/towers.py:694-707,716-723` |
| send queue | 5 waves on the receiver's side; the engine refuses a send past it, before the cash check | `constants.py:171`, DM:97; `match/sends.py:31-32` |
| payouts in a window | `plan.payouts(gd, timer, ticks)` = `(timer + ticks*DT) // give_cash_timer` | `bloonsim/decision_core/plan.py:216-221` |

**Round length.** The engine has no fixed round length. A round ends when both sides are complete; the earliest is
`spawn_window(round) + 2.0 s` (`economy/ledger.py:165-170` `round_ticks`, `constants.py:110`), the latest the
fail-safe `(spawn_window + FAILSAFE_EXTRA_S + r) * 60`. `plan._length(gd, m)` (`plan.py:203-210`) caches
`round_ticks`; `plan.table_start(gd, m)` (`plan.py:195-200`) sums them from the 360-tick initial delay. Recorded
lengths, 109 pro records, median ticks (`docs/league/SPOT_AND_ROUND_FACTS_2026-11-25.md` section B):

| round | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| ticks | 1077 | 1060 | 1069 | 1467 | 1072 | 1057 | 1563 | 1316 |
| seconds | 17.95 | 17.67 | 17.82 | 24.45 | 17.87 | 17.62 | 26.05 | 21.93 |

The per-round values of `round_ticks` were not computed here (section 8).

## 2. Banana Farm

Base cost 1100 (`TowerDefinitions/BananaFarm.tower:5`). Upgrade prices (`BananaFarm.tower:48-52`): path 1
`400, 1500, 3200, 12500`; path 2 `250, 3500, 2800, 5700`. Weapon `WeaponDefinitions/BananaFarm/BananaFarm.weapon`:
`MaxShots 2` (:8), one Collectable per shot, `MoneyRange [60, 60]`, `MoneyMultiplier 1.0`, `Duration 15` s
(:26-28). Upgrades (`UpgradeDefinitions/BananaFarm.upgrades`): 1/x `MaxShots +1` (:12), 2/x `+4` (:32), 3/x `+8`
(:51), 4/x `MaxShots` replaced by 6 and `MoneyRange [600, 600]` (:62,73); x/1 `Duration +10` (:92), no money; x/2
`MoneyMultiplier 1.5` (:111). Slot 1 adjustments apply only to the Monkey Bank weapon (x/3), which the bot does not
buy. `CollectableIncomeMul` 1.0 (DM:31).

Bananas per round = `MaxShots * MoneyRange mean * MoneyMultiplier` = `ledger.farm_rate(gd, [(type, p1, p2)])`
(`economy/ledger.py:247-251`, `economy/opponent_ledger.py:56-92`). The bot counts `FARM_COLLECT = 0.98` of it
(`plan.py:53`, used at `plan.py:186`).

| tier | shots x $ | bananas / round | total spent | sale value |
|---|---|---|---|---|
| 0/0 | 2 x 60 | 120 | 1100 | 880 |
| 1/0 | 3 x 60 | 180 | 1500 | 1200 |
| 2/0 | 7 x 60 | 420 | 3000 | 2400 |
| 3/0 | 15 x 60 | 900 | 6200 | 4960 |
| 4/0 | 6 x 600 | 3600 | 18700 | 14960 |
| 4/1 | 6 x 600 | 3600 | 18950 | 15160 |
| 4/2 | 6 x 900 | 5400 | 22450 | 17960 |
| 2/2 | 7 x 90 | 630 | 6750 | 5400 |
| 3/2 | 15 x 90 | 1350 | 9950 | 7960 |

Path 2 to x/2 is two steps, 250 then 3500 (3750), the first with no money gain.

**When the bananas come.** The shots are spread over the round: at round start the shot count resets and the
weapon's cooldown is `spawn_window / MaxShots` (`engine/weapons.py:23-25,912-918`, `engine/collectables.py:119-122`).
A farm placed while a round is active starts as at a round start and fires its `MaxShots` in that round
(`engine/towers.py:309-321`). An upgrade during a round rescales the shots fired to the new `MaxShots` and re-spreads
the cooldown (`weapons.py:960-1002`). What a farm still drops this round is `ledger.farm_left(gd, towers)`
(`ledger.py:254-268`). So the farm's cash is per round, not per second; per second it is the round's bananas over
the round's length.

## 3. Eco sends

Files `game_data/Assets/JSON/BloonSetDefinitions/<name>.bloonset`, keys `Cost`, `IncomeChange`, `Quantity`,
`Interval`, `UnlockRound` (lines 4-8 of each). Engine: `match/sends.py:107-179` `quote` (cost, income change,
unlocked), `sends.py:78-85` `unlock_round`.

- Unlocked when the sender's own round counter >= `trunc((UnlockRound + BloonUnlockRoundOffset) *
  BloonUnlockRoundMultiplier)` = file value + 2 (DM:37-38).
- Camo from round 12, regrow from round 8, no offset (DM:39-40; `sends.py:88-92`); camo cost x2.2, regrow x1.8
  (DM:41-42), income change unchanged by either (`sends.py:17-18`).
- Cost and income change are taken at once on purchase (`sends.py:8`). `BloonSpawnIncomeMul` 1.0 (DM:30).
- There is no cooldown. The limit is the queue of 5: the head wave spawns its `Quantity` bloons one `Interval`
  apart and the next wave starts when it ends (`plan.py:472-477`), so a set holds its slot `Quantity * Interval`
  seconds.
- Payback of a send in seconds = `τ * cost / income_change` = `6 * cost / income_change`.

| set | cost | income | $ per +1 | unlock round | slot s | payback s |
|---|---|---|---|---|---|---|
| RedGroup1 | 25 | +1 | 25.00 | 2 | 0.80 | 150.0 |
| BlueSpaced1 | 25 | +1 | 25.00 | 2 | 1.98 | 150.0 |
| BlueGroup1 | 42 | +1.7 | 24.71 | 4 | 0.60 | 148.2 |
| PinkSpaced1 | 42 | +1.7 | 24.71 | 4 | 1.50 | 148.2 |
| GreenGroup1 | 60 | +2.4 | 25.00 | 6 | 0.40 | 150.0 |
| BlackSpaced1 | 60 | +2.4 | 25.00 | 6 | 1.80 | 150.0 |
| YellowGroup1 | 75 | +3 | 25.00 | 8 | 0.30 | 150.0 |
| WhiteSpaced1 | 90 | +3 | 30.00 | 8 | 2.00 | 180.0 |
| PinkGroup1 | 90 | +3.6 | 25.00 | 10 | 0.15 | 150.0 |
| LeadSpaced1 | 90 | +3.6 | 25.00 | 10 | 2.70 | 150.0 |
| WhiteGroup1 | 125 | +5 | 25.00 | 11 | 0.30 | 150.0 |
| ZebraSpaced1 | 125 | +5 | 25.00 | 11 | 1.62 | 150.0 |
| BlackGroup1 | 150 | +6 | 25.00 | 12 | 0.30 | 150.0 |
| RainbowSpaced1 | 150 | +6 | 25.00 | 12 | 1.00 | 150.0 |
| ZebraGroup1 | 220 | +6 | 36.67 | 13 | 0.30 | 220.0 |
| RainbowGroup1 | 550 | +3 | 183.33 | 13 | 0.36 | 1100.0 |
| LeadGroup1 | 200 | +6 | 33.33 | 15 | 0.80 | 200.0 |
| CeramicSpaced1 | 300 | 0 | - | 15 | 1.00 | never |
| CeramicGroup1 | 450 | -5 | - | 18 | 0.20 | never |
| MOABSpaced1 | 1500 | -24 | - | 18 | 5.00 | never |
| MOABGroup1 | 1500 | -56 | - | 20 | 0.50 | never |
| BFBSpaced1 | 2500 | -100 | - | 20 | 4.00 | never |
| BFBGroup1 | 2500 | -140 | - | 22 | 0.60 | never |
| ZOMGSpaced1 | 9000 | -400 | - | 22 | 6.00 | never |
| ZOMGGroup1 | 10000 | -450 | - | 24 | 1.00 | never |

Every eco set the game sells pays back in 148.2 to 150.0 s at best; no later set is cheaper per +1 income.
`plan.eco_set(state, me, gd)` (`plan.py:472-490`) already returns the unlocked set at the round-2 rate ($25 per +1)
or better with the most income per second of queue slot; the build keeps it as the one send chooser. By the table
it returns: rounds 2-3 RedGroup1, 4-5 BlueGroup1, 6-7 GreenGroup1, 8-9 YellowGroup1, 10 and later PinkGroup1 (24.0
income per slot second; BlueGroup1 stays the cheapest per +1 by 1.2%).

## 4. Payback

**General formula** (seconds until the purchase has returned its cost):

    T(option) = cost / gain_per_second
    gain_per_second(eco send)  = income_change / τ                      τ = gd.rules.give_cash_timer
    gain_per_second(farm step) = FARM_COLLECT * Δbananas_per_round / L  L = the round's length in seconds
    an option is a candidate only when T(option) <= H

`H` is the remaining horizon in seconds: `(plan.horizon(gd, rnd, pr) - tick) / 60`, where `plan.horizon`
(`plan.py:189-192`) is the match tick at which round `max(END_ROUND, rnd + MIN_ROUNDS_LEFT)` starts by the rounds
table (`END_ROUND = 19`, `MIN_ROUNDS_LEFT = 4`, `plan.py:45-47`). This is the horizon `plan.economy` already uses
(`plan.py:173-186`); no other table is needed. `L` = `plan._length(gd, max(1, rnd)) / 60`.

A farm's payback in rounds does not depend on `L`: `R = cost / (0.98 * Δbananas)`, and `T = R * L`.

| farm step | cost | Δ bananas / round | R rounds | T at L = 18 s | T at L = 24 s | L where T = 150 s |
|---|---|---|---|---|---|---|
| new farm 0/0 | 1100 | 120 | 9.354 | 168.4 | 224.5 | 16.04 |
| 0/0 -> 1/0 | 400 | 60 | 6.803 | 122.4 | 163.3 | 22.05 |
| 1/0 -> 2/0 | 1500 | 240 | 6.378 | 114.8 | 153.1 | 23.52 |
| 2/0 -> 3/0 | 3200 | 480 | 6.803 | 122.4 | 163.3 | 22.05 |
| 3/0 -> 4/0 | 12500 | 2700 | 4.724 | 85.0 | 113.4 | 31.75 |
| 4/0 -> 4/1 | 250 | 0 | never | never | never | - |
| 4/1 -> 4/2 | 3500 | 1800 | 1.984 | 35.7 | 47.6 | 75.60 |
| 4/0 -> 4/2 (both) | 3750 | 1800 | 2.126 | 38.3 | 51.0 | 70.56 |
| 3/0 -> 3/2 (both) | 3750 | 450 | 8.503 | 153.1 | 204.1 | 17.64 |
| 2/0 -> 2/2 (both) | 3750 | 210 | 18.222 | 328.0 | 437.3 | 8.23 |
| new farm -> 1/0 | 1500 | 180 | 8.503 | 153.1 | 204.1 | 17.64 |
| new farm -> 2/0 | 3000 | 420 | 7.289 | 131.2 | 174.9 | 20.58 |
| new farm -> 3/0 | 6200 | 900 | 7.029 | 126.5 | 168.7 | 21.34 |
| new farm -> 4/0 | 18700 | 3600 | 5.300 | 95.4 | 127.2 | 28.30 |
| new farm -> 4/2 | 22450 | 5400 | 4.242 | 76.4 | 101.8 | 35.36 |

The last column is the round length below which the farm step pays back sooner than the $25-per-+1 send: the
comparison turns on the round's length, so it is computed each time from `plan._length`, not stored.

**Steps that are ranked as a bundle (choice 1 of section 8).** Two steps have no candidate payback of their own:
x/1 (no gain) and a new 0/0 farm (its own payback is longer than its first upgrades'). A step is ranked by the best
prefix of its tower's chain that starts with it:

    T(step) = min over k >= 1 of  sum(cost of the next k steps) / sum(gain_per_second of the next k steps)
    chain of a farm: 0/0, 1/0, 2/0, 3/0, 4/0, 4/1, 4/2   (path 1 to 4, then path 2 to 2)

Only the first step is bought; the next think ranks again. By the table a new farm ranks at 4.242 rounds and x/1
on a 4/0 farm at 2.126 rounds.

**Farm spots.** A new farm is a candidate only while `map_spots.spots(gd, sd).farms`
(`bloonsim/decision_core/map_spots.py:50-109`) has a spot with no farm on it that `maps_ai.placement.legal` accepts.
`farms` is the side's ordered farm centres: the first chosen before the defence spots, the rest packed greedily on
what `DEFENCE_N = 4` spots per defence type leave, until no legal centre is left; its length is the side's farm
capacity. It is computed once per (game data, map, side) on the board of the first call and cached, so a spot can
be illegal later (a tower placed there): the build checks `legal` at use and takes the first spot that passes.

## 5. Hold cash for a farm step, or send eco now

Inputs at a decision: `cash`, `reserve` (section 7), `I` = income per payout, `τ`, `timer` =
`players[me].income_timer` (seconds since the last payout), best farm step `f` with cost `C_f` and payback `T_f`,
best send `s` with cost `c_s` and payback `T_s` (`T = inf` when there is no candidate), horizon `H`.

    surplus = cash - reserve - owed            owed = react.owed(pending, ...) (react.py:131-133)
    n       = 0 if C_f <= surplus else ceil((C_f - surplus) / I)        payouts until the farm step is covered
    wait_s  = 0 if n == 0 else (τ - timer) + (n - 1) * τ

    1. T_f < T_s and n == 0                     -> buy the farm step now
    2. T_f < T_s and 1 <= n <= 2 and wait_s < H * (1 - T_f / T_s)
                                                -> hold: no eco send now (wait_s <= 2τ = 12 s)
    3. otherwise, surplus >= c_s, T_s <= H and the queue has room (plan._room, plan.py:465-469)
                                                -> send floor(surplus / c_s) of s, at most the queue's room
    4. otherwise, T_f <= H and n == 0           -> buy the farm step (eco not a candidate or the queue is full)
    5. otherwise nothing

Rule 2 is the goldenPlan rule (strictly shorter payback and covered within one to two payouts). Its last term is the
exact break-even: X dollars sent now return `X * H / T_s` by the horizon; the same X held `w` seconds and then put
in the farm step return `X * (H - w) / T_f`; holding is ahead exactly when `w < H * (1 - T_f / T_s)`. Example: `T_f`
114.8 s, `T_s` 150 s, `H` 300 s gives 70.4 s, so the 12 s cap binds; near the horizon the break-even term binds
instead. Farm bananas arriving during the wait are not counted in `n` (they shorten the wait, never lengthen it).

Every purchase chosen here still passes the life budget (section 6) and `react.money_step` (`react.py:77-88`: no
economy purchase on a call whose think bought an answer or found the position not holding, or in the round of our
last farm sale).

## 6. Life budget

**Where the numbers are.** `react.run` returns `(lost, hurt, ticks, rollout, at, sent_lost)` (`react.py:142-151`,
return at :325): index 0 is all the lives we lost in the fork, index 5 those lost to bloons he sent
(`Rollout.sent_leaked`, `bloonsim/fast/rollout.py:574-578`, the engine's `leaked_sent_rbe`); natural = `f[0] - f[5]`.
With `sent=True` the fork adds `_EXTRA_LIVES` and runs on past our death, so `f[0]` is the whole leak.

The zero-natural-leak test is in two places, both replaced by one function:

- `react.licensed`, `react.py:128`: `f[0] == f[5] and P.past(f[5], lives, opening, pr) == 0`. Its fork is `run(...,
  ticks=next_end(state, gd, pr), money=False, sent=True)` (`react.py:125-126`): the purchase bought now, to the end
  of the next round (at least `HOLD_TICKS` 1200, on to `RUSH_TICKS` 3600 while a sent bloon is alive).
- `react.defend`, `react.py:601,604-605`: `holds = ... and lost - th <= nat0 and P.past(th, lives, start, pr) == 0`,
  with `nat0` set at :664 to the base fork's natural loss and lowered at :667-672 to the least natural loss of any
  answer the cash pays. Any cash answer that leaks fewer natural lives than doing nothing makes the base fork "not
  hold", which is the purchase seen in the two live traces (1-5 natural lives). The deadline stage `"nat"`
  (:668-669, :673-686) exists only for this.

**The rule** (one function, read by both):

    left      = lives - ceil(f[0] * pr.DEFEND_MARGIN)      (= defend's `after`, react.py:600; 0 when f[0] >= lives)
    natural_ok = left >= max(60, 0.55 * lives)  and  not runaway(rollout)
    licensed   = natural_ok and P.past(f[5], lives, opening, pr) == 0
    defend.holds(lost, th) = (lost == 0 or natural_ok) and P.past(th, lives, start, pr) == 0

`lives` = our lives in the state forked; `left > 0` is "zero death risk" with the bot's own margin (choice 2 of
section 8). In `defend`, `nat0` and the `"nat"` stage go; the existing `after(lost) >= pr.HALF_LIVES` term of `holds`
(:604) is the same question as `left >= max(60, 0.55 * lives)` and is replaced by it. 60 and 0.55 are two new
`plan.Params` fields; `HALF_LIVES = 75` (`plan.py:49`) stays for `plan.spare` / `plan.past` / the powers-and-sales
bar of `defend` (:732-768), which are about sent bloons.

**Regrow runaway from a fork.** The fork's end state has every bloon's flags. `react._camo` (`react.py:407-411`)
reads `sd.bloons.camo`, `.alive`, `.n`; `player._key` (`player.py:452-457`) reads `.sent`; `Rollout.alive_bloons`
(`rollout.py:580-590`) reads `.regrow`. So with `b = rollout.state.sides[me].bloons`, `n = int(b.n)`:

    runaway(rollout) = bool((b.regrow[:n] & b.alive[:n] & ~b.sent[:n]).any())

read at the fork's end: a regrow bloon of the round's own waves still alive at the end of the next round. The
licensed fork ends on a tick cap, so a regrow bloon of the next round's last wave that is about to be popped also
reads as runaway (section 8).

## 7. Defence reserve

Existing functions, all in `bloonsim/decision_core/react.py`:

| function | lines | what it gives | forks |
|---|---|---|---|
| `rushes(ms, sender, gd, budget, pr)` | 812-845 | (words, RBE, cost, stream) of the sends `budget` pays: the `RUSH_N` = 3 sets with most RBE and the largest set of each other damage immunity, each plain / camo / regrow / camo regrow where sold, Bloon Boost appended when ready; unlock by `sends.quote` | 0 |
| `_threats(state, me, gd, until, pr)` | 965-976 | his rows of `rushes` for his cash now and for his cash + his farms' sales + income x payouts in `until` ticks, kept when RBE x `DEFEND_MARGIN` >= our lives | 0 |
| `_counter(state, me, gd, sales, until, pr)` | 946-962 | of `_threats`, the stream that takes most lives from our board; cached per think in `_COUNTER` | 1 per candidate, each `RUSH_TICKS` = 3600 ticks |
| `answers(ms, side, gd, towers, steps, sold, only, spent, pr)` | 414-502 | our answers in order with `cost`, `sells`, `group`, `short`: plan steps, next tier of each standing defence tower, a new tower per type at up to `NEW_SPOTS` = 3 spots, Red Hot Spikes, Tower Boost, then the same paid by farm sales | 0 |
| `powers(ms, side, gd, only)` | 505-526 | the defensive powers the engine takes now (Tower Boost only while a defence tower stands) | 0 |
| `_farm_sales(ms, side, gd)` | 359-365 | (tower id, sale value, words) of our farms, least first (`economy.sells.sell_values`) | 0 |
| `funds(state, me, gd)` | 848-860 | cash added by selling nothing / the farms / every tower | 0 |
| `run(..., his=, stream=, by=him, ours=answer.actions, sent=True)` | 142-325 | one fork of an answer against a stream; `f[0]`, `f[5]` as in section 6 | 1 |
| `defend(...)` | 536-800 | the whole answer search against what is on the track now | 1 + one per answer forked |

`danger.py` holds only the think trigger (`deep_rbe`, `in_danger`, `bloon_rbe`): nothing there lists sends or forks.

Reserve from these, with no new mechanism:

    W        = _counter(state, me, gd, (), until)[1]         his worst affordable rush; [] -> reserve = 0
    base     = run(state, me, gd, his=_sold(_farm_sales(state, him, gd)), stream=W, by=him, sent=True,
                   ticks=pr.RUSH_TICKS)                      our board as it stands
    holds(f) = the hold bar of section 6 on (f[0], f[5])
    reserve  = 0                                             if holds(base)
             = 0                                             if the fork with Tower Boost (powers) holds
             = min over purchases a of answers() whose fork holds of max(0, a.cost - sum(_farm_sales values))
             = the cost of the purchase whose fork loses fewest lives, when none holds

Forks per computation: one per row of `_threats` (at most 4 rows per set kept by `rushes`, two budgets) for `W`,
plus 1 base, plus 1 for Tower Boost, plus one per purchase of `answers` (2 per standing defence tower, up to 3 new
spots per defence type, the plan's open defence steps); each up to 3600 ticks. A think runs every `THINK_TICKS` =
60 ticks, so the reserve cannot be recomputed each think: it is kept and recomputed when its inputs move, the way
`_COUNTER` keys its entry (`react.py:954-957`) and `player._key` (`player.py:445-460`) names a think's inputs: our
towers and tiers, the round, the labels of `_threats`' rows, Tower Boost readiness.

## 8. Unverified, and choices made here

Unverified:

1. Nothing was run. The per-round values of `ledger.round_ticks` (the `L` of section 4) are not in this document;
   the recorded medians of section 1 are the only round lengths given. The search's value games ran rounds 2-4 at
   the fail-safe length, 200-450 ticks over the recorded medians (SPOT_AND_ROUND_FACTS section B), so `L` from
   `round_ticks` (the earliest end) and the length a fork produces differ, and the farm-against-eco comparison of
   section 4 turns on `L` between 16 and 24 s.
2. `eco_set`'s result per round (end of section 3) is derived from the table by hand, not from a call.
3. `runaway` (section 6) reads the fork's end state; it was not read on a fork. It needs `rollout.state` (a full
   export) where `licensed`'s fork today touches only `light_state` during the run, and it can read a late wave's
   regrow bloon as runaway.
4. Whether `bloonsim/live` (overlay, decision log) reads eco steps or `Plan.curve` beyond `plan.words`: the grep
   for `.economy`, `curve`, `eco_target` under `bloonsim/live` found nothing, the overlay's plan panel was not read.
5. The fork count of the reserve (section 7) is a bound from the code, not a measured number.

Choices made here (design, not data), for the coordinator to confirm or change before the build:

1. A farm step is ranked by the best prefix of its chain (section 4). Without it a greedy ranking never places a
   farm at `L` >= 16.04 s (0/0 alone: 9.354 rounds) and never buys x/1.
2. The life budget's lives left use `DEFEND_MARGIN` (`after`), as every other lives bar in `react.py` does.
3. The reserve is 0 when Tower Boost alone holds the worst affordable rush, and farm sale value is subtracted in
   full from a purchase's cost.

## 9. What the Phase 2 build deletes or replaces

`bloonsim/decision_core/plan.py`

| lines | name | read by |
|---|---|---|
| 56-57 | `Params.FARMS_AT_2` | `plan.py:338`; `player.py:708,732` |
| 58-60 | `Params.ECO_BY_ROUND` | `plan.py:355` |
| 61-62 | `Params.ECO_HOLD` | `player.py:651` |
| 63-64 | `Params.FARMS_MODE_LAST_ROUND` | `player.py:703` |
| 69-70 | `Params.ECO_RETRY_TICKS` | `player.py:600,639` (the retry clock of a refused eco step; goes with `_eco_no`) |
| 284-285, 294 | `Plan.curve` | `plan.py:556,558`; `player.py:623,638,642` |
| 332-339 | `from_spots` | `plan.py:347`; `__all__` :588 |
| 342-347 | `plan_for` | `player.py:402`; `tools/smoke.py:65`; `__all__` :588 |
| 350-355 | `farms_first` | `plan.py:347` |
| 358-362 | `high_farm` | `plan.py:354`; `player.py:678,708` |
| 365-374 | `eco_target` | `plan.py:510`; `player.py:642` |
| 496-512 | `actions(..., curve)` and its eco branch | `plan.py:558`; `player.py:643,649`; `react.py:253,460` (buy / upgrade only) |
| 549-550, 556, 558 | `next`'s curve skip and eco handling (:560-564) | `player.py:374`; `react.py:250` |
| 11, 411-412, 582 | the `eco` step kind (stored economy steps) in the table, `done`, `words` | below |
| 313-329 | `load`'s `economy` list | `plan.py:346,381` |

Stored economy steps: every `plans/<map>.json` (47 files) has an `"economy"` list; `park.json` holds 10 eco steps.

`bloonsim/decision_core/player.py`

| lines | name |
|---|---|
| 282-283 | `_eco_no`, `low_off` |
| 382-387 | the dispatch in `_act`: `_late`, `_eco`, `_plan`, `_more` |
| 402-410 | `plan_for` at the first call, the dropped-step note |
| 598-613 | the economy branch of `_step` (its `licensed` call :604) |
| 620-624 | `_past_plan` (also read at :386, :890 and `net_player.py:167`) |
| 626-628 | `_open` |
| 630-665 | `_eco` (`ECO_HOLD` :651, `licensed` :657) |
| 697-708 | `_low` |
| 710-718 | `_plan` |
| 720-739 | `_pick` |
| 741-756 | `_more` (`licensed` :753; also called at `net_player.py:247`) |
| 667-695 | `_late` (`LATE_SET`, Phase 3) reads `high_farm` :678 and is read by `_eco` :647: it has to keep working or move with them |

`bloonsim/decision_core/react.py`

| lines | name |
|---|---|
| 115-128 | `licensed`; the zero-natural-leak test is :128; callers `player.py:604,657,753`, `react.py:268-270` |
| 601, 604-605, 664-672 | `nat0` and the `lost - th <= nat0` term of `defend`'s `holds` |
| 668-669, 673-686 | `defend`'s `"nat"` deadline stage |
| 254-256, 264-271 | `run`'s economy-step play inside a fork (`plan.next`, `money_step`, `licensed`): a fork must play the same economy rule as the live player |

Other readers

| file | lines | reads |
|---|---|---|
| `tools/smoke.py` | 54-69 | `P.plan_for` and "every plan has steps" (`pl.all`) in `step_maps` |
| `tools/smoke.py` | 44-47 | `plan.searchable` against `tools/league_lib/params.json`: its 8 rows (`HALF_LIVES`, `BUFFER_RUSHES`, `DEFEND_MARGIN`, `GOAL_N`, `KILL_MARGIN`, `KILL_AHEAD`, `REACT_PROGRESS`, `REACT_PROGRESS_RBE`) name none of the deleted fields; a new `Params` field needs no row |
| `bloonsim/decision_core/net_player.py` | 167, 247 | `_past_plan`, `_more` |
| `bloonsim/league/script.py` | 235 | `P.eco_set` (kept) |
| `tools/ladder_lib/search.py` | 193-194, 238-244, 427, 633-641, 655, 683, 711, 729, 739, 882, 895, 921, 941-945, 971 | `plan.economy`, `Step("eco", income=)`, `P.eco_set`: the plan search writes and reads economy steps |
| `tools/ladder_lib/game.py` | 500 | `p.economy` |
| `tools/line_probe.py` | 109-137, 177, 234-242, 287, 618-623, 777 | `Step("eco", income=)`, `plan.economy` |
| `tools/plan_vs_pros.py` | 51, 88, 329 | the same |
| `tools/think_probe.py`, `tools/think_trace.py` | 39; 36 | `Step("eco", income=)` |
| `tools/humans.py` | 167 | `pl.economy` |

No file under `tests/` names `ECO_BY_ROUND`, `FARMS_AT_2`, `ECO_HOLD`, `farms_first`, `from_spots` or `plan_for`.
