### Pro replay player fidelity: refusals by input kind, 2026-10-31

Branch `pro-replay-fidelity`. `ProReplayPlayer.refused_by` is now keyed `<reason>:<input kind>` (`players/pro.py`
`input_kind`; `stats()["refused_by_kind"]`, with `refused_by` still the per-reason sum; the harness summary carries
both). Measured on 15 records (7 maps: interchange, snowy_castle, yellow_brick, the_rift, park, battle_sands,
offside), each replayed once in one process with **the pro player on both seats** (each record's two slots, their
loadouts and recorded sides, record rules), so 30 slots, 14129 inputs. Diagnosis only: no evaluation was run.
Records: DUAXCUA DUDOKEW DUDOASB DUDODGR DUDOUGM DUAGFDM DUDOMCS DUDOAVB DUDOYBF DUEKTYD DUEFRCU DUEKFTC DUEKDHC
DUDOLAP DUEKFFT (the last ten picked for aircraft, abilities and target-tower powers).

| refusal (`reason:kind`) | before | after | cause | status |
|---|---|---|---|---|
| `invalid_argument:command` | 394 | 394 | Ace `flight_mode FollowPath / Patrol` (4 records): the sim's Ace has no `AvailableFlightModes` (only `HeliPilotAircraft.tower` lists any), so `aircraft.available_modes` is empty | engine / extractor gap, left |
| `queue_full:send` | 121 | 121 | held send button past the 60-tick retry window | expected |
| `no_such_tower:command` | 61 | 61 | `move_target` on a raw recorded aircraft id (the Ace's build-time target, carrier planes, Phoenix): engine-spawned sub-towers have their own sim ids | replay-side gap, left |
| `no_such_tower:upgrade` | 6 | **0** | ordering: an upgrade recorded just before the sale of the same tower waited for cash, the free sale went first, the upgrade was then bought on a sold tower | **fixed (g)** -> `dropped_by["sold"]` 6 |
| `no_such_tower:targeting` | 7 | 7 | Engineer sentries' targeting (raw ids 11384+) | known gap, left |
| `power_invalid_target:power` | 7 | 7 | Knock Out: the recorded pick is a position in the recorded opponent's field, `target_tower_id` is the decoder's constant 48271 | needs an opponent-board pick, left |
| `no_ability:ability` | 5 | 5 | the ability's upgrades were still waiting for cash at its recorded tick | (f) makes it wait; all 5 upgrades were then dropped at the cash cap, so still refused (cash, not order) |
| `unsupported:command` | 5 | 5 | `switch_hand` | engine gap (`TowerCommand` not implemented) |
| `power_not_ready:power` | 1 | 1 | Eco Choke cooldown (timing) | left |
| **total** | **607** | **601** | | |

The 80-game run's 174 `invalid_argument` are most likely this Ace pattern (that run kept no per-game detail): no
ability, placement, targeting or power got `invalid_argument` in these 30 slots. The recorded Ace sequence repeats every ~4 s as `flight_mode FollowPath`,
`flight_mode Patrol`, `flight_path 0`; in the sim the Ace stays on FollowPath and the `flight_path 0` steps are
accepted no-ops. Even with Patrol available, the sim refuses `flight_path` outside FollowPath, so the decode of
event 24 for the Ace (path screen open / close?) is the likelier question; a trace of an Ace path change settles it.

Fixes in `players/pro.py` (no engine change):
- **(g) a sale supersedes**: when the `SellTower` of tower k is submitted, the earlier inputs on k still waiting are
  dropped (`dropped_by["sold"]`), and so is any input on k after the sale was accepted. DUDODGR slot 0: upgrade -6
  recorded at 19482 and sale at 19583; four upgrades of -11 at 19865-19905 and its sale at 19954.
- **(f) per-tower order**: an ability, a bank withdrawal, a targeting mode beyond First / Last / Close / Strong or a
  `flight_mode` on tower k waits while an earlier upgrade of k is still waiting or has no result (an upgrade may
  grant it; `dropped_by["order"]` at the cap). Aim points, aircraft move targets / patrols / paths and the tier-0
  targeting modes keep their recorded ticks. DUEKFTC slot 1: ability on -11 at 27869 after four upgrades of -11
  between 27828 and 27852.

Left open: whether the Ace flight modes are a missing engine mode set or a misread event (engine / replay owner);
Knock Out targets (the open-loop player does not read the opponent's board; it would need the nearest opponent
tower to the recorded pick, mirrored into the opponent's frame); raw aircraft and sentry ids (needs the sim's
sub-tower creation order). Tests: `tests/players/test_pro_replay_player.py` (keyed counter, (g), (f) and the
tier-0 inputs that do not wait).
