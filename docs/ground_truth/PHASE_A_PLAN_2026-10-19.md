# Phase A plan: close the Battles-layer economy against real traces (2026-10-19)

Scope: ROADMAP Phase A items A0-A14 (`docs/ROADMAP.md` lines 125-175), goal G1 (a) of
`docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`. Written against main `bf0ade2` from the seven traces on disk, the
tool runs listed in section 2 (all read-only), and the ES / CONFORMANCE / audit docs. Rules: `docs/AGENT_RULES.md`.

Short version: with the traces already on disk, A4 is done, A6 (G2) and A9 close now, A2, A3, A7 and A10 close in
part now, A14's T3 and T5 need no recording, and A0 is pure tooling. Everything that still needs the user fits in
**two recording sessions of under 30 minutes** (a private match pair and one Sandbox sitting), plus an optional
Battles TV batch. Section 0 is the request list; nothing else in this document needs the user.

---

## 0. Recording request list (for the user)

Record with `python3 -I tools/venv_run.py . tools/trace/launch_traced.py --wait` (RUNBOOK §3). The recorder is
v4 (aircraft recorded). **Build the recorder once more before session P if branch `sim-a-rec` has landed** (bank
balance field, section 4.5): `python3 -I tools/venv_run.py . tools/trace/build.py --regen`. Session S needs no
rebuild and can be done first.

### Session S: Sandbox, one sitting, about 25 minutes (closes R1, R2, R3, R5, R6, R7, R8, T8, the farm half of A12, the Sandbox half of A10)

Map **park** (R7 needs park), Sandbox, any loadout (Sandbox offers all towers and all powers).

1. **Farm and bank over rounds (A10 Sandbox part, A12 farm table), 6 min.** Place one Banana Farm, upgrade it to
   2/0; place a second farm and upgrade it to 0/3 (Monkey Bank). Press the HUD *start round* button for rounds 1
   through 6, letting each round run out. Collect bananas by hovering (recorded); **once, around round 4, click the
   bank** to withdraw. Do not place other towers near them.
2. **Red Hot Spikes on camo bloons (R1), 2 min.** Spawn camo Reds and camo Blues from the Sandbox HUD, drop Red Hot
   Spikes on the track in front of them with no other tower in range. Repeat once.
3. **Lightning Bolts and Juggerlanche (R5, R6), 2 min.** With a dozen bloons on the track, use Lightning Bolts
   twice and Juggerlanche three times.
4. **Engineer sentries (R2, R3), 5 min.** Sell everything. Place an Engineer 0/0 next to the track, spawn a steady
   stream of Reds, let five or six sentries live their full 25 s. Then, while a sentry is firing, sell the Engineer.
5. **Heli pursuit of regrow bloons (R8), 2 min.** Heli Pilot with Pursuit (path 2 tier 2 and up), spawn regrow
   Reds / Blues, let a sentry-free field with only the Heli pop and re-grow them for a minute.
6. **Track placement (R7), 1 min.** Try to place a Dart Monkey with its centre on the park track (two or three
   spots on the dirt path); a placement that the game accepts is the finding.
7. **24+ towers (T8), 4 min.** Place 24 or more cheap towers on one field, including two Dart Monkeys at exactly the
   same y (place one, then another directly left or right of it on the same grid row) and a Dart Monkey plus a Tack
   Shooter at the same y. Leave the match normally.

### Session P: private match vs your own second account, about 30 minutes (closes A1 private row, A2, A3 cost, A5, A7, A8, A10 money, A11; confirms A4 on a receiver)

Two matches, map **park**, **Assault** with the **Boosts Only** rules if the private lobby offers them (otherwise
Assault with Tower Boost, Bloon Boost and Red Hot Spikes chosen as the three powers on both accounts). Record from
this Mac with `--allow-private-match` (read-only; never queue for matchmaking in that session; if both clients run on
this Mac, launch both through `launch_traced.py`).

- **P1, your account creates the lobby (host), play to round 18 if the match lasts, at least 15, about 15 min.**
  On your account: a 2/0 Banana Farm by round 3, a 0/3 Monkey Bank by round 8 (keep both; click the bank once
  around round 12), an eco send on every round from round 1 (use at least ten different send types over the match:
  Red, Blue, Green, Pink, Yellow, Black, White, Zebra, Lead, Rainbow, Ceramic), **toggle camo on the first round the
  camo button lights up and send one camo and one regrow send in that round** (A8), Tower Boost twice while towers
  are firing, Bloon Boost twice while a send is spawning, Red Hot Spikes twice (once in front of camo bloons the other
  account sends), a Heli Pilot 0/0 left in FollowPlayer for a minute with the mouse moving over the field (A11). On
  the second account: eco sends too, camo Reds around round 10, and **one MOAB at round 18** (A9's round rule on an
  authoritative receiver).
- **P2, the second account creates the lobby, 6-8 rounds, about 8 min.** Same loadouts; both accounts send a few
  bloons and buy a tower or two; no need for powers. This records the host-slot swap (A5: `match.local_slot` is 1).

### Session T (optional, after S and P): Battles TV with the v4 recorder, 3 default-rules matches, about 25 minutes

Only for A7's second Tower Boost window on a mirror and the dataset (RUNBOOK §10). Prefer matches whose loadouts
show Tower Boost and no Heli (a Heli fire gap ends the clean diff region early). If P1 contains two full Tower
Boost windows, session T is not needed for Phase A.

---

## 1. Trace inventory (what is on disk, `game_data/traces/`)

Measured with `bloonsim.trace.diff --info` and a one-pass scan (scratch `inventory.py`, read-only) on 2026-10-19.
"Authoritative slot" = the slot whose `player.income_timer` is recorded (the local `CPlayerGameController`), i.e.
whose cash and income are the real ledger. On a spectator (Battles TV) **both** fields are mirrors: cash / income
are network copies, `income_timer` is NaN on both slots, `timer` records are the host's messages converted by
latency (`max(0.0001, hostTime - myGameTime)`, ES §2.4), so they verify combat, queue timing and powers, not the
ledger.

| # | File | Mode / rules | fmt | Auth. slot | Ticks | Rounds (first frame) | Farms / banks | Powers used (frames) | Sends seen in the queues (distinct set, camo, regrow) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `validation/btdb_20261017_162657_park_Training_m1` | Training + **Assault** + Tutorial, park | v2 | 0 | 643 | none (round 0) | none | none | none | Aborted before round 1; shows the Assault training loadout (Dart, Tack, Bomb; powers RHS, Tower Boost, Bloon Boost) |
| 2 | `validation/btdb_20261017_163257_park_Training_m1` | Training + **Defense/Practice**, park | v3 | 0 | 2369 | 1 (911), 2 (2191); timers (1, 6.0) from frame 1, (2, 22.675) at 911, **(2, 2.0) at 2070** | none (one Tack) | none (trackers present) | none (Defense: no sends) | Slot 1 (CPU) runs **no rounds** and its cash is paid from frame 1 while slot 0's controller starts at frame 552 ("tap to start"); income 75; 6 payouts on slot 0 |
| 3 | `btdb_20261016_234936_p95937_m1` (top level) | Sandbox (no `setup`; fitted) | v1 | 1 | 2632 | none | none | none | none (HUD spawns) | Apprentice 4/2, Glue; a sent MOAB at max_health **100** (frame 1213) |
| 4 | `btdb_20261017_001524_p99111_m1` (top level) | Sandbox, snowy_castle | v1 | 1 | 6907 | none | none | none | HUD spawns | Verified clean on all 6907 ticks (ES "Verified", `tests/trace_real/test_verify1_sandbox.py`). MOAB-class: MOAB **100** (465), BFB **350** (499), ZOMG **2000** (513) = half; **children** MOAB **200** (2938), BFB **700** (4744) = full |
| 5 | `validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1` | Sandbox, wattle_resorts | v2 | 1 | 36005 | 1 (4330), 2 (6186) via the HUD button | 2 farms to 4/2 (tiers only, no rounds while they stood) | none | HUD spawns | All 22 tower types, max 8 towers at once; `tests/trace_real/test_verify2_sandbox.py` |
| 6 | `validation/btdb_20261017_213437_bloon_circles_Sandbox_m1` | Sandbox, bloon_circles | **v4** | 1 | 4703 | none | none | none | HUD spawns | One Heli 3/0 (FollowPlayer / LockInPlace / Pursuit), clean on all 4703 ticks (RUNBOOK §4) |
| 7 | `battles_tv/btdb_20261017_163720_mine_Arena_m1` | Arena + FreePowerups, mine, spectating | v3 | none (mirrors) | 21249 | 1-19 (360, 1543, ..., 20978); 41 host timers on slot 0 frames (shifted: 22.525 for 22.675, 4.4 / 3.9 / 1.88 for 4.5 / 4.0 / 2.0) | slot 0: 3 farms to 2/0 | slot 0: **RHS 5433, 8204, 8836; Tower Boost 10817, 18570; Bloon Boost 20058**; slot 1: Range Boost 21218 (tracker only) | 12 distinct on slot 0's field (Red 8, Pink 3, Blue 6, Black 3, Green 5, Yellow 5 regrow, Lead 2 regrow, Rainbow 1 regrow, Black 3 regrow, Ceramic 1 regrow, Rainbow 3 regrow, MOAB regrow), 5 on slot 1's (Red, Black, Yellow regrow, MOAB regrow, Ceramic); **no camo**; queue up to 5 | Sent MOAB at round 18 with max_health **100** on both fields; **clean through tick 11600 at `bf0ade2`** (section 2) |
| 8 | `battles_tv/btdb_20261017_170603_park_Arena_m1` | Arena + FreePowerups, park, spectating | v3 | none | 23251 | 1-20 (360 ... 23153); 47 host timers | slot 0: 5 farms to 2/x and 0/4 (bank, BIA), 2 Farmers; slot 1: 6 farms to 0/4, 1 Farmer | slot 0: Monkey Acid 1965, 4423, 16968; Dual Eco Boost 5618, 10895; slot 1: Dual Eco Boost 4120, 7945, 12563 | 5 distinct on slot 0's field, 9 on slot 1's (Red, Blue, Green, Yellow, Lead, Zebra, Pink, MOAB, White); **no camo, no regrow** | Sent MOAB at round 19 with max_health **100**; bank weapon timing already pinned (`tests/verify/test_bank_income_round_start_trace.py`) |
| 9 | `battles_tv/btdb_20261017_164552_swamp_Arena_m1` | Arena + FreePowerups + **Speed + Bananza**, swamp, spectating | v3 | none | 33627 | 1-34 (360 ... 33394); 89 host timers | 22 and 38 farms (to 4/2), 5 + 7 Farmers | slot 0: **RHS 182, 657, 982; Bloon Boost 1438, 11984, 20225; Tower Boost 2861, 19812, 31283**; slot 1: RHS 346, 627, 935; Bloon Boost 1348, 3577, 31051 | slot 0's field: Red, Blue, Green, Black, ZOMG x24 (round 32); slot 1's field: Red, Blue, Pink, **Lead 4 camo+regrow (round 14), Rainbow 3 camo+regrow (round 14), ZOMG camo+regrow x17 (round 32)**; queue up to 6 | Only trace with camo sends (Bananza economy, x2 keys). Sent ZOMG / MOAB / BFB at rounds 32-34 at **full health x freeplay factor** (ZOMG 5600 / 7200 / 8800 = 4000 x 1.4 / 1.8 / 2.2; BFB 1260 / 1540; MOAB 360 / 440). Clean through tick 2973 (24 Helis need v4) |

Memory note said "7 traces"; there are 9 files, two of them (1, 3) with nothing to verify beyond `--info`. All 9
read with `--info` (frames for both slots, increasing ticks); traces 2-9 have a non-zero round or Sandbox spawns.
The live importer gate (`tests/live/test_memobs_trace.py::test_gate_full_battles_tv_traces`) runs on mine and
park; `test_gate_mine_first_3000_ticks` on mine.

A1 status by match type: Tutorial/offline = yes (trace 2; Assault variant only aborted), Sandbox = yes (4, 5, 6),
Battles TV = yes (7, 8, 9), **private match = missing** (session P). Update 2026-10-21: private match recorded
(session P, `private_wattle_P1`, the guest client; §6 rows 2-7, 10, 11, 14, 15, 19 for what it closed).

## 2. Measurements made for this plan (read-only, main `bf0ade2`)

1. `diff --scan` on trace 2 (Training, Practice): `tick offset 552; frames compared: 3636 (up to trace tick 2369)`.
   The auto offset aligns trace round 1 (frame 911) with the sim's (frame 359). The scan lists **13 distinct
   differences, none of them on slot 0's `player.*`**: slot 0's `cash`, `income` and `income_timer` match on all
   1818 compared frames at tolerance 1e-5, through 5 income payouts (75 each, 6 s apart) and the Tack purchase at
   frame 1252. Everything listed is the Practice-mode CPU side the sim does not model: `552 s1 player.cash real=725
   sim=650` (the CPU's controller ran from frame 1, the player's from 552), `911 s1 round.round real=0 sim=1`
   (Defense: no rounds on the CPU field), and consequences (`2191 s0 round.round real=2 sim=1`: the real round 2
   came from the `(2, 2.0)` timer added at 2070 because the guest side counts as complete, the sim waited for its
   own slot 1 round; `2274 s1 player.lives real=150 sim=149`).
2. `diff --ignore player.cash --ignore player.income --max-ticks 11600` on trace 7 (mine): **NO DIVERGENCE, 23200
   frames**. This covers the three RHS uses (5433, 8204, 8836), the first Tower Boost (10817; window to 11537 with
   an Apprentice 2/4, three farms, a Glue Gunner and a Heli boosted), rounds 1-10, every sent wave to tick 11600 (both
   queues, 10 distinct send types), and `powers.*.elapsed/uses` on both slots for 11600 ticks. The derivation note
   says `49 SHostStartingARound arrivals ... (9 seen by the reseed only: their timer was dropped by AddTimer)`.
3. Tracker read on trace 7, slot 0 (scratch `g2_ready_tick.py`): Tower Boost and Bloon Boost `elapsed` =
   29.96644 (frame 898), 29.98310 (899), **29.99977 (900), 30.01644 (901)**. The sim's trackers reach 29.99977 at its
   frame 899 and 30.01644 at its frame 900; the diff's standard offset for these traces is 1 (`auto offset: trace
   round 1 at frame 360, sim at frame 359`), so the two agree frame for frame. **G2 = 901 float32 updates**, as ES
   §9.1 computes; "900" is wrong.
4. Inventory scan on all nine files (table above), including the `timer` records: they exist only in slot 0 frames
   (`tools/trace/recorder.cpp:629`, `if (slot == 0 && gs)`), which is also what `trace/sim_export.py:146-148`
   writes.

## 3. Item by item, A0-A14

Legend: **NOW** = closable with the traces on disk; **PART** = partly now, the rest from a listed session;
**REC** = needs a recording. Tool invocations are from the repo root through `tools/venv_run.py`. The statuses below
are the 2026-10-19 plan; what sessions S and P closed since is in the §6 checklist (and the ROADMAP status lines).

| Item | What it asks | Status | Evidence on disk / what is missing |
|---|---|---|---|
| **A0** Diff covers the Battles layer | `canonical` includes the round-start timers; a non-Sandbox sim-vs-sim test shows a planted cash / income-timer / power-tracker / round-timer error as the first divergence; the diff prints which Battles-layer fields were compared | tooling, **NOW** | Design in section 4. Depends on H2 (done, `tests/conftest.py` `needs_trace`) |
| **A1** One trace per match type | `--info` passes for each | **PART** | Tutorial (2), Sandbox (4-6), Battles TV (7-9) exist; private match from session P. RUNBOOK §9 rows to be filled with the file names |
| **A2** Income timer carry (ES §2.3) | payouts tick-exact over at least 5 rounds in a Tutorial or private trace | **PART** | NOW: trace 2, slot 0, 5 payouts over 2 rounds, `income_timer` compared exactly (section 2.1). 5+ rounds: P1 (slot 0 or 1 whichever is local; `income_timer` recorded) |
| **A3** Send cost and eco | cash and income after every send, 10+ send types incl. camo and regrow | **PART** | NOW, eco only, as a ledger: on a mirror the income is a batched network copy (mine slot 1: 66 income changes for 48 sends) but its end value is exact, so `income(end) - income(start) == sum of quote(set, camo, regrow).eco over the derived SendBloons` (plus Eco-power deltas on park) can be asserted on mine (both slots: 12 + 5 distinct sets, regrow included), park (5 + 9, two Dual Eco Boost users) and swamp (camo+regrow Lead / Rainbow / ZOMG under `BloonSpawnIncomeMul` 2). Cost: a mirror's cash is `SetCash`-synced, so **cost per send needs P1** (authoritative `player.cash` compared at every tick; camo and regrow sends at their unlock round) |
| **A4** Queue head tick (G4) | done | done | `e07945b`; re-confirmed by measurement 2 (every send to 11600 on both mine queues). P1 confirms on an authoritative receiver for free |
| **A5** Round-start rule and host slot (ES §2.4, UNKNOWN 13) | round starts tick-exact for rounds 1-15 in a private match, host recorded for both accounts | **REC** (P1 + P2) | Single-client rule visible now: trace 2 shows the fail-safe `window + 10 + r` (22.675 at 911) and the **+2.0 s branch** (2070 -> round 2 at 2191 = 2070 + 120 + 1), and the mirrors show 4.5 / 4.0 / 2.0 minus latency. Exact two-client ticks, which timer wins, and the host slot: P1 (`match.local_slot` 0) and P2 (`local_slot` 1). The AddTimer drop (a timer that fires later than an existing one for the same round is not added) is real: measurement 2 note |
| **A6** Boost ready tick (G2) and Tower Boost first active tick (G3) | first-ready tick (900 vs 901) and boosted tick count (720 vs 721) read from a trace; the sim matches | **NOW** | G2: measurement 3 (trace 7 frames 900 / 901: 901 updates). G3: measurement 2 (window 10817-11537 compared on every tick: weapon `state`, `timer`, `shots` of five boosted towers, with the modifier removed at `elapsed >= 12.0`); swamp's 2861 window is cut at 2973 by the Helis. Test: section 5, `sim-a-powers` |
| **A7** All three Boosts Only powers | a trace that uses each power at least twice diffs clean through the effect window | **PART** | NOW: RHS 6 uses inside the swamp clean region (182, 657, 982, 346, 627, 935) and 3 on mine (placement, spread seed 0, persistence across rounds); Bloon Boost 2 windows on swamp (1348, 1438: spawn window, children copy, `BloonSpeedBoostEffect`); Tower Boost 1 window on mine (10817) + 112 ticks of the swamp 2861 window. Missing for the letter of "twice": a **second full Tower Boost window** (P1, or a session-T trace), and **RHS on camo bloons** (R1, session S). Scope (own towers only), duration 12 s, cooldown 30 s and stacking are inside the mine window |
| **A8** Camo and regrow unlock offset | first purchasable round of each modifier matches `BloonUnlockRoundOffset` handling | **REC** (P1; a Training Assault match would also do) | Bounds now: regrow purchasable by round 8 (mine 9727, Yellow regrow), camo by round 14 (swamp 11685, Bananza rules). The menu state is not recorded, so only a send bought **in the unlock round** proves the value; P1 asks for it. Sim: `match/sends.py:87-91` (`camo_regrow_unlock_offset_applies = False`) |
| **A9** Sent-MOAB half health | sent MOAB before round 30 at half top-layer health, children at full | **NOW** | Trace 4: MOAB 100 / BFB 350 / ZOMG 2000 on spawn, children MOAB 200 / BFB 700 (frames 465, 499, 513, 2938, 4744; already inside the clean full-trace diff of `test_verify1_sandbox`); the round rule on real matches: mine 20301 / 20422 and park 21491, sent MOABs at rounds 18-19 with max_health 100; **the other side of the rule** on swamp: sent ZOMGs at round 32-34 at full health times the freeplay factor (5600 = 4000 x 1.4). Test: an explicit scan test over these frames plus a unit check of the sim's spawn health for (round 18, MOAB) and (round 32, ZOMG, freeplay 1.4). P1's round-18 MOAB is a bonus on an authoritative receiver |
| **A10** Farm and bank payouts | farm cash and bank balance diff clean over 5 rounds with a 2/x farm and a bank | **PART** | NOW: farm shot timing, spread, re-spread on upgrade, Farmer collections and the bank weapon's round-start cycle are inside the clean mirror regions (mine three farms to 11600; park banks pinned by `tests/verify/test_bank_income_round_start_trace.py`, `test_farm_upgrade_trace2.py`). Missing: **money**. On a mirror cash is synced; the **bank balance is not recorded at all** (weapon record fields `recorder.cpp:137`, no balance; `btdb_layout.json` has no bank offset). Two routes: (a) recorder v5 adds the balance (`CWeapon` field written by `AddFunds` @0x10036e1d8, paid by `GivePlayerBankedMoney` @0x10036e23c; section 4.5, branch `sim-a-rec`, **before session P**), compared as `towers.*.weapons.*.balance`; (b) without a recorder change, derive the click withdrawal from the cash jump (`inputs.py` "bank withdrawal: not derived") and assert the jump equals the sim's balance. Recommend (a) with (b) as the fallback for S/P traces recorded before v5. Authoritative cash per shot: P1 and the Sandbox session (cash deltas while above 300000) |
| **A11** Heli under the cursor outside Sandbox | a non-Sandbox trace with a FollowPlayer Heli diffs clean | **REC** (P1) | Sandbox v4 trace 6 is clean; mirrors have no cursor (solved from fire samples). P1 records the local cursor (v3 `cursor_x/y`) and the aircraft target (v4) |
| **A12** Farm vs eco in Sandbox | table of cash per round, farm-first vs eco-first; says which of `meta.json` and `research/strategy/build_orders.md` is right | **REC** (S step 1) + arithmetic | Sandbox sends are free HUD spawns with no eco (`CSandboxHud::SendBloons`), so the **eco side cannot be measured in Sandbox**; it is the send table's `IncomeChange` values, verified by the A3 ledger. The farm side (bananas per round for 0/0, 1/0, 2/0 and the bank's interest, from the recorded cash deltas) comes from S step 1. The table is then farm cash per round (measured) vs eco cash per round (verified arithmetic) |
| **A13** Record results | ES "Verified" entries for A2-A12, CONFORMANCE gaps / knobs closed, `semantics-v1` moved per engine change | doc work per branch | Each branch below owns its entries (ES §2.3 / §2.4 / §6.4 / §8 / §9, CONFORMANCE G2 / G3 / pending-test rows for `farm_between_rounds`, `bank_interest_order`, `host_slot`, `track_power_seed`) |
| **A14** Audit recordings and trace tests | verdicts for R1-R8, T3, T5, T8 | **PART** | NOW: **T3** (swamp field 1, ticks 11800-11960, Ninja 911 slots 0-2, forced-bloon replay in the style of `tests/verify/test_dartling_park_empty_field.py`) and **T5** (scan the three TV traces for Strong-mode target mismatches). Session S: R1, R2, R3, R5, R6, R7, R8, T8. **R4** (lifetime while disabled) needs an opponent stun power, which Boosts Only forbids: only from a FreePowerups private match; mark "not closable under the target rules" unless the user plays one |

Why not Training as the economy source: trace 2 shows that Practice/Defense gives one-sided rounds and a per-slot
start offset (section 2.1). The Assault training variant (trace 1's rules: Training + Assault + Tutorial) may be
two-sided with sends, but it was aborted before round 1 and the tutorial may pause the round timer. If the user
has no second device for session P, a 10-minute Training **Assault** match to round 12 (farm by round 3, bank by
round 8, sends every round, camo/regrow in their unlock round, each power twice) is the fallback for A2, A3, A6, A7,
A8 and A10; A5's two-client branches and A11 would stay open. The diff then needs the slot-qualified ignore of
section 4.3 for the CPU side.

## 4. A0 design: timers, power trackers and the sent queue compared outside Sandbox

### 4.1 What is already compared

`bloonsim/trace/view.py:82-91`: `player` (cash, income, income_mult, lives, income_timer, global_cd), `round`
(round, active, window), `powers` ({name: elapsed, uses}), `sent_queue` (bloon, count, timer, interval, camo,
regen), then bloons / towers / aircraft / projectiles. `diff.py:286` `SANDBOX_IGNORE = ("player.cash",
"player.income", "powers")`, `diff.py:290` `SPECTATOR_IGNORE = ("player.global_cd",)`. The `timer` records are
parsed (`reader.py:39` `Frame.timers`, `reader.py:113-114`) and exported (`sim_export.py:146-148`) but
`canonical` drops them. The income timer, trackers and queue are therefore already compared on every non-Sandbox
trace (measurement 2 compared them for 11600 ticks on mine); what A0 adds is the timers, the planted-error proof and
the printed field list.

### 4.2 Changes

1. **`view.py`**: add a `timers` section between `round` and `powers`: `SECTIONS` (line 40) becomes `("player",
   "round", "timers", "powers", "sent_queue", ...)`; in `canonical` after line 85:
   `view["timers"] = sorted(({"round": int(t["round"]), "threshold": float(t["threshold"]), "elapsed":
   float(t["elapsed"])} for t in fr.timers), key=lambda t: (t["round"], t["threshold"]))` (sorted because the game's
   vector order after `AddTimer` is not guaranteed to match the sim's list order; a sim-vs-sim test keeps the
   order anyway). `_label` (line 230) gets `"timers": "round timer"`. Docstring lines 7-16 list the section. About 12
   lines.
2. **`diff.py`**: `SPECTATOR_IGNORE = ("player.global_cd", "timers")` (line 290) with the reason: a mirror's timers
   are the host's messages converted by latency (mine: 22.525 for 22.675, 4.4 for 4.5), and the spectator config has
   no scheduler (its `HostStartRound` adds a `recorded` timer, `match/rounds.py:254`). `SANDBOX_IGNORE += ("timers",)`:
   Sandbox has no `CGameScreen` timers while the sim's HUD start adds a `recorded` one (same line). Add
   `battles_layer_note(ignore) -> str` that prints `battles layer compared: player.cash player.income ... round.*
   timers powers sent_queue` minus the ignored paths, appended to `notes` after line 732 and returned in
   `DiffReport.notes` (so tests can assert it). About 25 lines.
3. **Slot-qualified ignore** (needed for the Training trace's CPU side and for any later one-sided trace):
   `--ignore 's1:player.cash'` applies only to slot 1. In `run_diff` (line 449) split `ignore` into global and
   per-slot patterns once (`_ignore_for_slot(ignore, s)`); `view.ignored` is unchanged. About 10 lines.
4. **`match/rounds.py` timer list semantics** so the sim's list equals the game's: (a) `AddTimer` drop
   (`rounds.py:94` appends unconditionally; docstring line 32 says "all kept"): skip the new timer when an existing
   timer for the same round fires no later (`existing.threshold - existing.elapsed <= new.threshold`, float32), ES
   §2.4 "the earliest one wins" and measurement 2's "9 ... dropped by AddTimer"; the fired round's start tick is
   unchanged, so this is digest-neutral; (b) removal tick of fired / stale timers (`rounds.py:151`, `:243`) checked
   against trace 2 frames 2190-2192 (the `(2, 22.675)` fail-safe must vanish in the frame the round starts) and the
   update order (`UpdateRoundStartTimer` runs before both games, so a frame's `elapsed` already includes that tick's
   dt: trace 7 frame 1 has `(1, 6.0)` at 0.0167). 10-20 lines; if (b) needs a phase move, it is an engine change
   with its own golden commit.
5. **Planted-error test** `tests/trace/test_diff_battles_layer.py` (new, sim-vs-sim, no real trace): export a
   non-Sandbox scripted park match like `tests/trace/test_trace_selfdiff.py:41-72` with powers in the loadout
   (default ruleset = Boosts Only forced powers) and an `ActivatePower("TowerPower_Boost")` after tick 901 (the
   tracker's first ready frame; `uses` 0 -> 1); then re-encode the exported trace with one planted value
   (`Trace.records()` -> `writer.TraceWriter.records`, a 25-line helper `plant(src, dst, tick, slot, rtype, field,
   fn)`), run `run_diff` against it and assert `rep.first.path` and `rep.tick`: `player.cash` (+1 at 1200),
   `player.income_timer` (+0.5 at 1300), `powers.TowerPower_Boost.elapsed` (-1 at 950) and `.uses` (+1 at 960),
   `timers[0].elapsed` (+0.1 at 400) and `timers.length` (one timer record removed at 1000), `sent_queue[0].timer`
   (+dt at 1735), `round.round` (+1 at 1900). Plus `test_battles_layer_note_lists_fields` (no Sandbox: lists
   `timers`; Sandbox config: says not compared) and `test_sandbox_and_spectator_ignore_timers`. About 150 lines, a few
   seconds each (2300 ticks).
6. **Real-trace regression** `tests/trace_real/test_training_park_economy.py` (`needs_trace(trace 2)`): `run_diff`
   in scan mode with `s1:player.*`, `s1:round.*`, `s1:bloons`, `s1:player.lives` ignored, assert no `s0 player.*`
   and no `s0 timers` difference from 552 to 2069 (before the +2.0 timer the sim cannot reproduce without a Defense
   mode), and separately assert the recorded timers `(2, 22.675) at 911` and `(2, 2.0) at 2070` against ES §2.4.
   This is the A2 partial evidence (5 payouts) and the first A5 evidence.
7. **Docs**: RUNBOOK §4 paragraph "The round-start timers are recorded ... not yet compared (ROADMAP A0)" and §9
   "Round-start timers are not compared yet" rewritten; ROADMAP A0 ticked; ES §2.4 gets the AddTimer drop line.

Size: about one agent-day; files owned: `bloonsim/trace/view.py`, `bloonsim/trace/diff.py`, `bloonsim/match/rounds.py`
(timer list only), the two test files, the three docs. Goldens: expected unchanged (section 4.2.4a); if 4b moves a
phase, one golden commit named after it and `semantics-v1` stays until a trace confirms the tick.

### 4.3 Recorder v5 (branch `sim-a-rec`, for A10)

Append to the `weapon` record a `balance` field (the Monkey Bank's banked money, the `CWeapon` member that
`AddFunds` @0x10036e1d8 adds to and `GivePlayerBankedMoney` @0x10036e23c pays out; the implementer reads the offset
from those two functions and adds it to `gen_layout.py` `EVIDENCE` with the instruction), NaN for weapons without
`MaxMoney`. Files: `tools/trace/recorder.cpp` (schema line 137 and the weapon emitter), `gen_layout.py`,
`bloonsim/trace/format.py` (`VERSION = 5`, `SUPPORTED_VERSIONS`, the appended field: older traces decode through
their header schema, `format.py:25`), `reader.py` (nothing: fields come from the header), `sim_export.py:224`
(write `t.bank` for the bank weapon, `engine/weapons.py:887`), `view.py` weapons dict (`balance`, NaN-tolerant:
`close()` treats NaN as "not recorded"), `tests/trace/test_trace_format.py` (schema sync test). About half a day
plus the offset discovery. The user rebuilds once (`build.py --regen`, expects `310/310 static checks passed` plus the
new one) before session P. Without it, A10's money closes through route (b) of the A10 row.

## 5. Work split (disjoint `sim-a*` branches, Opus implementers)

Every branch: unit tests only (`docs/AGENT_RULES.md` §1), one trace diff at a time, `needs_trace` on every
real-trace test, goldens only in their own commit naming the engine change (H4), `semantics-v1` moves only on a
trace-verified change. A test whose recording does not exist yet is written against a named pending path in a new
`tests/trace_real/_traces.py` registry (`TRACES = {"training_park_practice": "validation/btdb_20261017_163257_...",
..., "private_park_P1": PENDING("session P1, see docs/ground_truth/PHASE_A_PLAN_2026-10-19.md")}`); `needs_trace`
then skips with the session name as the reason, and the constant is filled in the commit that records the verdict.
No test guesses a value a missing trace would supply.

| Branch | Items | Files owned | Tests added (all under `tests/`) | Needs a trace that is missing? | Size | Depends on |
|---|---|---|---|---|---|---|
| **`sim-a0-diff`** | A0, A2 (partial), first A5 evidence | `bloonsim/trace/view.py`, `bloonsim/trace/diff.py`, `bloonsim/match/rounds.py` (timer list only), `docs/ground_truth/RUNBOOK.md` §4 / §9, ROADMAP A0, ES §2.4 AddTimer line | `trace/test_diff_battles_layer.py` (planted errors, note, ignore lists), `trace_real/test_training_park_economy.py` (trace 2), `trace_real/_traces.py` registry | No | 1 day | H2 (done) |
| **`sim-a-econ`** | A2 (full), A3, A8, A9, A10, A12, A13 entries for them | `bloonsim/match/sends.py` (only if the ledger finds an eco error), `bloonsim/engine/collectables.py` / `weapons.py` (only if P1 finds a farm / bank money error), `bloonsim/trace/inputs.py` (bank-withdrawal derivation, route (b)), ES §2.3 / §6.4 / §8.1, CONFORMANCE pending rows `farm_between_rounds`, `bank_interest_order` | `trace_real/test_send_eco_ledger.py` (mine, park, swamp; **now**), `trace_real/test_sent_moab_health.py` (traces 4, 7, 8, 9; **now**), `trace_real/test_unlock_round_bounds.py` (regrow <= 8, camo <= 14; **now**), `trace_real/test_private_park_economy.py` (P1: `diff` with no economy ignores through round 15, cash per send, farm and bank money; **pending P1**), `trace_real/test_sandbox_farm_table.py` (S step 1: cash deltas per round for the 2/0 farm and the bank, writes the A12 table numbers into the test's docstring and ES; **pending S**) | P1 for cost / 5-round income / bank money, S for the farm table; the pending tests skip with the session name | 2 days now, +1 day after P1 and S | `sim-a0-diff` for the timers and slot ignore (the ledger and health tests do not need it) |
| **`sim-a-powers`** | A6, A7, A13 entries, CONFORMANCE G2 / G3 closed | `docs/simulator/CONFORMANCE.md` G2 / G3 rows, ES §9.1 / §9.2 / §9.4 "Verified" lines, `bloonsim/engine/*` only if a window diverges | `trace_real/test_boost_ready_tick_mine.py` (frames 900 / 901 of trace 7 vs the sim tracker; seconds; **now**), `trace_real/test_tower_boost_window_mine.py` (`diff.main` with `--max-ticks 11560`, `@slow`, about 5 min; **now**), `trace_real/test_battles_tv_speed_bananza.py` extended with a second test to `--max-ticks 2973` (6 RHS, 2 Bloon Boost windows; `@slow`; **now**), `trace_real/test_private_park_powers.py` (P1: each power twice through its window, RHS on camo; **pending P1**) | A second Tower Boost window and RHS-on-camo: P1 (or S step 2 for the camo pile) | 1 day now, +0.5 after P1 | none |
| **`sim-a-audit`** | A14 (T3, T5 now; T8, R1-R8 verdicts after S / P), fixes the recordings confirm | `docs/review/python_reference_audit_2026-10-18.md` verdict column, `tools/trace/scan_strong_ties.py` (T5 scanner, read-only), engine files named by the confirmed items (`engine/towers.py` sentry removal, `engine/tasks/core.py` chain target, `engine/placement.py` draw sort), each with its own golden commit | `verify/test_ninja_sabotage_swamp.py` (T3 forced-bloon replay; **now**), `analysis/test_strong_mode_ties_scan.py` (T5, `@slow`; **now**, becomes a `verify/` replay when it finds a case), `trace_real/test_sandbox_audit_session.py` (R1, R2, R3, R5, R6, R7, R8, T8 from the S trace, one test per item; **pending S**) | S for R1-R3, R5-R8, T8; R4 not closable under Boosts Only | 1.5 days now, +1 after S | none (T5 reads the traces only) |
| **`sim-a-rec`** | recorder v5 bank balance (A10 route a) | `tools/trace/recorder.cpp`, `gen_layout.py`, `bloonsim/trace/format.py`, `sim_export.py`, `view.py` weapons dict only, `tests/trace/test_trace_format.py` | schema sync test, a v4-trace read test (balance NaN), a sim-export round trip with a bank | No (the user rebuilds once before P) | 0.5 day | none; must land **before session P** to be useful |

Merge order: `sim-a-rec` first (so the user can rebuild before P), then `sim-a0-diff`, then `sim-a-econ`,
`sim-a-powers`, `sim-a-audit` in any order. Engine changes expected from this wave: AddTimer drop (digest-neutral),
possibly the timer removal tick, and whatever the eco ledger, the Training timers or P1 reveal; each gets its own
golden commit and, when trace-verified, a `semantics-v1` move.

## 6. Goal G1 (a) done-when checklist (coordinator ticks)

| # | Item | Evidence (test file) | Trace |
|---|---|---|---|
| 1 | A0 timers in `canonical`, planted errors caught, field list printed | `tests/trace/test_diff_battles_layer.py` | sim export (none) |
| 2 | A1 one trace per match type, RUNBOOK §9 rows filled | RUNBOOK §9 table + `tests/trace_real/_traces.py`. **Private row filled 2026-10-21** (session P, `private_wattle_P1`: wattle_resorts, ClassicRules + Private, the guest client) | traces 2, 4-9 + P1 (done) |
| 3 | A2 income payouts exact over 5+ rounds | `test_training_park_economy.py` (2 rounds) + `test_private_park_economy.py`. **Done 2026-10-21**: 49 payouts over 17 rounds, `income_timer` exact on every frame (session P) | 2 + P1 (done) |
| 4 | A3 eco per send (12+ types, regrow, camo x Bananza) | `test_send_eco_ledger.py` | 7, 8, 9 |
| 5 | A3 cost per send incl. camo and regrow | `test_private_park_economy.py`. **Cost done 2026-10-21** (27 local sends of 9 sets exact, session P); camo / regrow cost: the local player bought none (the opponent's camo regrow sends are seen on the receiver only) | P1 (cost done; camo / regrow cost open) |
| 6 | A4 head ticks in its arrival tick, on an authoritative receiver | `test_engine_spawning::test_sent_wave_head_ticks_in_its_arrival_tick` + `test_private_park_economy.py`. **Done 2026-10-21** (P heads 1869 / 6387 / 13079 / 13195) | 9 + P1 (done) |
| 7 | A5 round-start rule rounds 1-15, host slot both ways | `test_training_park_economy.py` (single client, +2.0 branch) + `test_private_park_economy.py` (P1, P2). **Guest half done 2026-10-21** (P: 17 round starts tick-exact on both slots from the host's converted messages, the guest's own `(1, 6.0)`, no fail-safe; `trace/test_client_mode.py`); the host half needs P2 | 2 + P1 (done) + P2 (open) |
| 8 | A6 G2 = 901 updates | `test_boost_ready_tick_mine.py` | 7 |
| 9 | A6 G3 boosted window tick count | `test_tower_boost_window_mine.py` | 7 |
| 10 | A7 RHS x2, Bloon Boost x2, Tower Boost x2 clean through their windows | `test_battles_tv_speed_bananza.py` (to 2973), `test_tower_boost_window_mine.py`, `test_private_park_powers.py`. **Session P 2026-10-21 does not add to the letter**: the private lobby ran ClassicRules (the loadouts' own powers), the local Monkey Glue and Improved Bloon Boost uses are clean, the opponent pressed nothing; the test skips with that reason | 9, 7; P1 (ClassicRules only) |
| 11 | A8 camo / regrow unlock round | `test_unlock_round_bounds.py` (bounds) + `test_private_park_economy.py` (exact). **Upper bound tightened 2026-10-21**: the opponent's camo regrow sends arrive in round 12 = the sim's camo unlock round; the exact lower bound still needs a local camo send in the first lit round | 7, 9, P1 (bound) |
| 12 | A9 sent MOAB half health, children full, full above round 30 | `test_sent_moab_health.py` | 4, 7, 8, 9 |
| 13 | A10 farm shots / spread / bank cycle | `tests/verify/test_farm_upgrade_trace2.py`, `test_bank_income_round_start_trace.py` (exist) | 8, 9 |
| 14 | A10 farm cash and bank balance over 5 rounds | `test_private_park_economy.py` (+ `balance` field from recorder v5 or the withdrawal derivation). **Sandbox half done 2026-10-21** (S: `test_sandbox_farm_table.py`, balance every tick, withdrawal derived [s-bank], rounds 1, 2, 4); the non-Sandbox half waits for P1. **Non-Sandbox half done 2026-10-21** (P: the 1/3 bank's balance every frame with cash compared, deposits 15, truncated interest, the MaxMoney cap 5000 reached at 16995 and held; the withdrawal was not clicked in P) | P1 + S (done; withdrawal outside Sandbox open) |
| 15 | A11 FollowPlayer Heli outside Sandbox | `test_private_park_powers.py`. **Done 2026-10-21** (P: FollowPlayer 10049-13860 on the recorded v4 target, LockInPlace, Pursuit; exact on every frame) | P1 (done) |
| 16 | A12 farm-vs-eco table in ES "Verified" | `test_sandbox_farm_table.py` + ES table. **Farm half done 2026-10-21** (table written into ES §6.4: 7 × 60 per round for 2/0, bank 694 / 763 / 780); the eco half is the §8.1 arithmetic | S (done) |
| 17 | A13 ES / CONFORMANCE / `semantics-v1` entries for each closed item | doc diff per branch | - |
| 18 | A14 T3, T5 verdicts | `verify/test_ninja_sabotage_swamp.py`, `analysis/test_strong_mode_ties_scan.py` | 9, 7-9 |
| 19 | A14 R1-R3, R5-R8, T8 verdicts (R4 marked not closable under Boosts Only) | `test_sandbox_audit_session.py` + audit doc verdicts. **Done 2026-10-21 for R1 (confirmed), R3 (confirmed, fixed [s-sentry]), R5 (first bolt no bloon, fixed [s-bolt]), R6 (slot 0.0), T8 (matches, no tie)**; R2, R7, R8 no data in S / S2, the tests skip with the top-up each needs. **R8 done 2026-10-21 from session P** (the pursuit follows a regrown bloon: P 16809 / 17039; fixed [p-pursuit] Python + C++, `verify/test_heli_pursuit_regrow.py`, `test_private_park_powers.py`) | S + S2 + P (R2, R7 open) |

## 7. Open points and risks

- **Second device.** Session P needs the second account on another machine or a second Steam instance. If that is
  not available soon, the Training Assault fallback (section 3, last paragraph) covers items 3, 5, 8-11 and 14 except
  the two-client parts of A5 and A11.
- **Private lobby rules.** If the private lobby cannot select Boosts Only, Assault with the three powers chosen
  manually gives the same economy (the Boosts Only mode keys only force the power list and `PowerGlobalCooldown 0`,
  ES §9.1); note which rules were used in the RUNBOOK row.
- **Timer removal tick (4.2.4b)** is the one place A0 may turn into an engine change; trace 2 decides it.
- **A12 as worded** ("farm vs eco in Sandbox") cannot be measured as an experiment in Sandbox because Sandbox sends
  carry no eco; the plan replaces the eco half with the ledger-verified send table. The ROADMAP text should be
  amended when A12 closes.
- **Dataset.** Not touched here; session T traces also feed RUNBOOK §10.
