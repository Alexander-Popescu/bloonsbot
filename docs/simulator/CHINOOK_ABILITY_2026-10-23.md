# Aircraft abilities through UseAbility: the Heli x/4 Support Chinook (2026-10-23, branch `sim-chinook-ability`)

Follow-up of PERFORMANCE.md §9.16 and NATIVE_GAPS_2026-10-22.md §4.3 ("still open"): the Chinook's crates and
`ChangeSubtaskEnabled` simulated exactly in both engines, but no action could fire the ability (`UseAbility` on the Heli
was `NO_ABILITY`, an aircraft id `NO_SUCH_TOWER`), so neither the bot nor a trace replay could use it.

## 1. The rule (verdict)

* **The ability lives on the aircraft, and the client fires the aircraft's own weapon.** The Heli Pilot's x/4 upgrade
  (`IsAircraftUpgrade`) gives the list aircraft slot 7 `Redeploy.weapon` (RedeployTower) and slot 8
  `VitalSupplies.weapon` (two Collectable roots, `DisabledTasks [1]`, `CooldownTime 60`, `ManuallyFired`, no
  `StartsOnCooldown`, no `MaxShots`). The parent tower's own spec has no ability.
* **Sim rule** (`engine.abilities.use_ability`, `fs_actions.cpp do_ability`): `UseAbility(tower, slot)` on a placed tower
  whose own spec has no ManuallyFired slot fires the ability of its live aircraft. The candidates are the tower's
  aircraft in `children` order whose ManuallyFired slots (no `RedeployTower` root: `aircraft_ability_slots`) list
  `slot` (`slot=None`: each aircraft's first such slot). The engine takes the first candidate whose slot is ready (IDLE,
  enabled); if none is ready, the first candidate, which is then refused `ability_not_ready`. From there the aircraft is
  the user tower, with the same checks as any ability (Deactivated Abilities, `abilities_blocked`, the user's
  `enabled`, IDLE) and the same button path (`begin_firing`: WINDUP, timer 0; the AIRCRAFT phase fires it in the same
  tick, then COOLDOWN 60 s under `Mod.AbilityCooldown`, frozen between rounds like every ability). Refusals:
  `no_ability` (no aircraft, or no aircraft with that slot: Heli below x/4, slot 7 Redeploy), `ability_not_ready`
  (cooldown), `no_such_tower` (the Heli sold: its aircraft goes with it). There is no use counter. The same rule covers
  every aircraft tower: Ace x/4 Ground Zero (aircraft slot 5, `AcePlane/GroundZero.weapon`, 45 s) goes through it
  unchanged.
* **The action names the parent**, as before (the bot's id space; `replay/mapping.py` already maps event 25 with
  `aircraft=1` to `UseAbility(parent, ability_index)` through `sub_to_parent`). An aircraft id is still
  `no_such_tower`.
* **Redeploy is not a UseAbility.** Slot 7 travels as its own message 29 (`TowerCommand("redeploy")`, not modelled:
  RedeployTower is `binary_only`), so the aircraft route leaves it out and `UseAbility(heli, 7)` is `no_ability`.

## 2. Static evidence (game binary `game_data/bin/BTDB-Steam`, `nm` + `otool -tV`)

| address | function | what it shows |
|---|---|---|
| 0x1002b1e14 | `CBaseTower::Init` | tail-calls `RegisterSpecialAbilities` (0x1002b1ec4) |
| 0x1002b1d8a | `CBaseTower::RegisterSpecialAbilities` | `CWeapon::RegisterSpecialAbility` for every weapon slot of the tower (+0x228 vector) |
| 0x10036ce68 | `CWeapon::RegisterSpecialAbility` | returns when the owner tower (`weapon+0x58`) has +0x240 set; a ManuallyFired weapon (+0xf7) not yet registered (+0xf8) sends an event `{tower, weapon}` (the ability lists: `AbilityListHolder::HandleEvent(CTowerAddedManualWeaponEvent)` 0x100566fc6). The weapon is registered with its own tower, the aircraft for an aircraft weapon |
| 0x10033c15e | `CAbilityButton::FireNextWeapon` | the HUD button holds a `std::set<CWeapon*>` (+0x278); it fires the first weapon whose state (+0x60) is 2 (IDLE) and whose `BeginFiring(nullptr)` (vtable +0x80) succeeds, then sends event 25 `SOpponentUsedAbility` with `id = GetUserTower()->+0x110`, `ability_index = GetIndexOfSlot(GetSlotByWeapon(w))`, `aircraft = GetUserTower()->+0x100` |
| 0x10036cedc | `CWeapon::GetUserTower` | `return weapon+0x58`: the weapon's own tower (the aircraft) |
| 0x1002b251e | `CBaseTower::GetIndexOfSlot` | the index in the tower's +0x228 slot vector = the weapon slot (8 for Vital Supplies) |
| 0x10021d4b6 | `CNetworkGameController::HandleEvent<25>` (the receiving mirror) | `aircraft` byte picks the manager (+0x108, the aircraft, else +0xf0); `GetTowerByID(id)`; weapon = `slots[ability_index]`; returns on an index out of range, an empty slot, or weapon type (+0x64) 0xcd / 0xd6; else `BeginFiring(nullptr)` |
| 0x10021d55e | `HandleEvent<29>` (OpponentRedeploy) | looks the id up among the aircraft (`dynamic_cast<CAircraft>`), puts its type-0xcd weapon in cooldown and sets flight mode 0x10 (RedeployTower): 0xcd is the Redeploy weapon, which event 25 skips |

So the button and the network message both address the aircraft and its slot. The sim's action names the parent and
finds the aircraft (the user tower) itself. A refused tap sends nothing: the button skips a weapon that is not IDLE.
One button can hold the same ability of several towers (a `std::set` ordered by pointer). The sim's action names one
tower, so that pointer order is not modelled.

## 3. Trace evidence (swamp Battles TV, `battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace`, v3)

The v3 recorder writes no aircraft and no aircraft weapons: the Heli tower record has `weapons = []` (ticks
3540-3600), so the use is not a shot-count increment. The use is visible as the crate: in one frame, a new
`CCollectableTask` plus a `CEffectTask` (the `SupplyDropAbility.json` effect), both owned by the aircraft, whose id is
the parent's id + 1 (Heli 822 -> 823). Slot 0 (the spectated player) bought a 0/4 Heli 43 times between t3556 and
t8769. Each of the 43 aircraft dropped exactly one crate, and every crate was a cash crate (root 0; the spec's
`DisabledTasks [1]`). Every Heli was sold 13-411 ticks after its crate, always within the 60 s cooldown, and the
crate was collected later with a +3,500 cash step (3647: 489 -> 3989; 1,750 x the Speed Bananza money multiplier).
The one `CChangeSubtaskEnabledTask` the trace shows (t3934, owner 839) is a collection while that Heli still stood
(sold at 4031). The trace never re-uses a cooling aircraft. The cooldown refusal therefore comes from the weapon
spec, not from the trace. The play itself (buy, use at once, sell) relies on a fresh aircraft starting IDLE.

| # | Heli | placed | x/4 | crate (use) | sim crate | sold | trace collected | sim collected | paid |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 822 | 1733 | 3556 | 3601 | 3601 | 3623 | 3648 | 3636 | 3500 |
| 2 | 834 | 3651 | 3665 | 3692 | 3692 | 3713 | 3726 | 3738 | 3500 |
| 3 | 836 | 3729 | 3779 | 3821 | 3821 | 3849 | 3859 | 3871 | 3500 |
| 4 | 838 | 3866 | 3875 | 3899 | 3899 | 4031 | 3935 | 3940 | 3500 |
| 5 | 845 | 4086 | 4096 | 4119 | 4119 | 4144 | 4155 | 4123 | 3500 |
| 6 | 849 | 4302 | 4313 | 4349 | 4349 | 4370 | 4386 | 4384 | 3500 |
| 7 | 851 | 4379 | 4392 | 4409 | 4409 | 4430 | 4443 | 4445 | 3500 |
| 8 | 853 | 4444 | 4454 | 4469 | 4469 | 4490 | 4502 | 4506 | 3500 |
| 9 | 855 | 4519 | 4530 | 4575 | 4575 | 4603 | 4608 | 4612 | 3500 |
| 10 | 857 | 4615 | 4625 | 4647 | 4647 | 4665 | 4679 | 4681 | 3500 |
| 11 | 859 | 4676 | 4687 | 4702 | 4702 | 4723 | 4737 | 4721 | 3500 |
| 12 | 861 | 4732 | 4741 | 4755 | 4755 | 4774 | 4788 | 4792 | 3500 |
| 13 | 863 | 4783 | 4790 | 4802 | 4802 | 4817 | 4836 | 4842 | 3500 |
| 14 | 866 | 4826 | 4836 | 4846 | 4846 | 4862 | 4880 | 4886 | 3500 |
| 15 | 868 | 4871 | 4881 | 4888 | 4888 | 4903 | 4922 | 4928 | 3500 |
| 16 | 870 | 4913 | 4925 | 4934 | 4934 | 4948 | 4969 | 4974 | 3500 |
| 17 | 872 | 4958 | 4967 | 4976 | 4976 | 4990 | 5010 | 5017 | 3500 |
| 18 | 874 | 4998 | 5044 | 5059 | 5059 | 5077 | 5095 | 5098 | 3500 |
| 19 | 876 | 5085 | 5093 | 5100 | 5100 | 5156 | 5133 | 5141 | 3500 |
| 20 | 880 | 5166 | 5177 | 5196 | 5196 | 5219 | 5231 | 5254 | 3500 |
| 21 | 886 | 5464 | 5475 | 5494 | 5494 | 5520 | 5530 | 5498 | 3500 |
| 22 | 889 | 5529 | 5539 | 5550 | 5550 | 5582 | 5585 | 5590 | 3500 |
| 23 | 891 | 5590 | 5600 | 5680 | 5680 | 5700 | 5717 | 5717 | 3500 |
| 24 | 893 | 5709 | 5720 | 5735 | 5735 | 5756 | 5768 | 5773 | 3500 |
| 25 | 898 | 5813 | 5826 | 5840 | 5840 | 6137 | 5874 | 5897 | 3500 |
| 26 | 901 | 6153 | 6162 | 6193 | 6193 | 6214 | 6226 | 6228 | 3500 |
| 27 | 903 | 6220 | 6232 | 6246 | 6246 | 6268 | 6281 | 6304 | 3500 |
| 28 | 906 | 6280 | 6289 | 6300 | 6300 | 6319 | 6334 | 6340 | 3500 |
| 29 | 908 | 6332 | 6344 | 6351 | 6351 | 6369 | 6383 | 6390 | 3500 |
| 30 | 912 | 6417 | 6427 | 6436 | 6436 | 6449 | 6471 | 6477 | 3500 |
| 31 | 915 | 6457 | 6468 | 6477 | 6477 | 6491 | 6511 | 6515 | 3500 |
| 32 | 924 | 6633 | 6646 | 6659 | 6659 | 6683 | 6692 | 6695 | 3500 |
| 33 | 932 | 7386 | 7398 | 7421 | 7421 | 7442 | 7456 | 7457 | 3500 |
| 34 | 934 | 7448 | 7457 | 7474 | 7474 | 7491 | 7509 | 7532 | 3500 |
| 35 | 936 | 7496 | 7513 | 7525 | 7525 | 7545 | 7558 | 7562 | 3500 |
| 36 | 938 | 7548 | 7562 | 7576 | 7576 | 7987 | 7610 | 7632 | 3500 |
| 37 | 951 | 8363 | 8372 | 8393 | 8393 | 8412 | 8427 | 8429 | 3500 |
| 38 | 953 | 8421 | 8431 | 8444 | 8444 | 8467 | 8479 | 8483 | 3500 |
| 39 | 955 | 8478 | 8487 | 8522 | 8522 | 8546 | 8557 | 8574 | 3500 |
| 40 | 958 | 8556 | 8567 | 8579 | 8579 | 8597 | 8615 | 8621 | 3500 |
| 41 | 960 | 8603 | 8614 | 8621 | 8621 | 8637 | 8657 | 8625 | 3500 |
| 42 | 964 | 8684 | 8696 | 8702 | 8702 | 8719 | 8739 | 8741 | 3500 |
| 43 | 966 | 8728 | 8737 | 8743 | 8743 | 8769 | 8777 | 8783 | 3500 |

Column meanings: "crate (use)" = the first frame listing the crate (the derived `UseAbility` stamp is that frame
minus the tick offset 1); "sold" = the first frame without the Heli; "trace collected" = the first frame without the
crate (the +3,500 frame); "sim" columns = the Python engine run below, in trace frames.

**Derivation** (`trace/inputs.py derive_actions`, rule `[sim-chinook-ability]`): a new `CCollectableTask` whose owner
is the aircraft of a placed tower without abilities of its own (v1-v3: owner = parent id + 1; v4: the aircraft
record's `parent_id`), and whose aircraft has a crate ability (`aircraft_crate_slot`: a ManuallyFired, non-Redeploy
slot with a Collectable root, 8 for the Heli x/4), becomes `UseAbility(parent, 8)` at that frame. A crate is new by
(pointer, owner) and not by pointer alone: at 8393 the new crate of aircraft 952 sits at the address of aircraft
943's `CEffectTask` from frame 8392, and a pointer-only test missed it (42 of 43).

**Run** (`bloonsim.trace.diff` on the trace, `--ignore player.cash --ignore player.income --max-ticks 8800 --scan`,
the sim `Match` and the engine's crate fires and collections logged by a scratch hook; Python engine, spectator mode,
about 8 minutes):

* the 43 derived `UseAbility(parent, 8)` are **all accepted** (none rejected);
* the sim's 43 Chinook crates (aircraft slot 8) are fired **in the recorded frame, 43 / 43**, all cash crates;
* each is collected for **3,500**, the recorded cash step;
* still different: crate positions and collection ticks. Crates 1 (3601) and 4 (3899) start at the recorded
  point (0.04 / 0.1 px, field-local after the rect transform). The other 41 start 5-147 px away, because a crate
  starts at its aircraft and a v3 trace records no aircraft position: the FollowPlayer cursor of these Helis is solved
  from fire samples (`heli_gap_plan`; the trace's first divergence is already a Heli dart position at 2973, RUNBOOK §4
  "FollowPlayer aircraft, traces v1-v3"). Because the crates start elsewhere, the sim collects them -32..+23 ticks
  from the recorded collection (0 in 1 case, within 12 in 33 of 43). This is an aircraft-position gap of the v3
  trace, not one of the ability route. A v4 recording (aircraft records) would remove it.
* the diff's own sections (bloons, towers, projectiles, lives, powers, sent queue) do not compare crates; its scan
  over 2973-8800 lists only the projectile and bloon differences the Heli positions cause.

## 4. Exactness (engine vs engine)

Zoo `chinook_ability` (`tests/fast/zoos.py`): `HeliPilot@0/4`, `HeliPilot@2/4` and `MonkeyAce@2/4`, two of each per
field, park round 25, lives 1,000, cash 50,000, 1800 ticks. The prelude `chinook_cooldown@2/4:55` plants the 2/4
aircraft 55 s into their cooldown. The `abilities` entries name the parent (UseAbility through the aircraft route). Timeline:

| tick | action | outcome (both engines) |
|---|---|---|
| +5 | UseAbility(heli / ace) on every Heli and Ace | 0/4 Helis accepted (a 1,750 cash crate each, owned by the aircraft); Aces accepted (Ground Zero); 2/4 Helis `ability_not_ready` |
| +60 | CollectAt grid, both players | cash crates paid, runtime sets `[1] -> [0]` |
| +90 | UseAbility on every Heli | all `ability_not_ready` (cooldown) |
| +120 / +122 .. +126 | player 0 sells its 0/4 Helis during the cooldown, buys them back to 0/4 | fresh aircraft |
| +146 | UseAbility on the re-bought Helis | accepted (the buy / use / sell loop of the swamp trace) |
| +300, +500 | collects | crates paid |
| +420 | UseAbility on every start Heli | 2/4 accepted (cooldown over), player 1's 0/4 `ability_not_ready`, player 0's sold ids `no_such_tower` |
| +600 | UseAbility on every Ace | `ability_not_ready` (45 s) |

`tools/diff_engines.py --zoo chinook_ability --strict --every 1 --ticks 1800`: **all 1800 ticks native, no
divergence**. `tests/fast/test_aircraft_native.py::test_chinook_ability_zoo_every_tick` checks the run every tick
(digest-equal, 0 Python ticks), the accept / reject pattern above on both engines' action results, and the four
crates at +6. The existing zoos `heli_chinook`, `heli`, `heli_pursuit`, `air_sale`, `air_target` and `cobra` stay
strict-exact (1800 ticks, every tick, all native, no divergence). ABI unchanged (19): no struct or pack changed.

## 5. Observation and decision layer

* `TowerView.ability_ready` of a tower without abilities lists its aircraft's route slots
  (`abilities.ability_status`, `fs_obs.cpp ability_ready`; the first aircraft listing a slot reports it). A Heli 0/4
  shows `((8, 0.0),)`, and `((8, 60.0),)` one tick after a use. The Python and native observations agree
  (`tests/decision/test_aircraft_ability.py`).
* `reactions.reaction_catalogue`'s `abilities` reaction now reads `abilities.usable_ability_slots`, so a planted
  board with a Heli 0/4 and an Ace x/4 lists `UseAbility(heli, 8)` and `UseAbility(ace, 5)`, and never slot 7.
* Not done: the catalogue offers the Chinook only inside the defensive `abilities` reaction (fire every ability at
  once, price 2). No eco plan values the 3,500 crate or the buy / use / sell loop the swamp human ran (+3,500 per
  ~25 s, minus the Heli's cost after the sale value). That is a strategy question for the planner owner.

## 6. Still open

* The Redeploy (slot 7, message 29): `TowerCommand("redeploy")` is not modelled (RedeployTower is `binary_only`).
* An aircraft id as the `UseAbility` target stays `no_such_tower`. The action names the parent.
* Several aircraft of one tower: the sim takes the first ready one in `children` order. The button's pointer-ordered
  `std::set` is not modelled (no current tower has two ability aircraft).
* No recording shows a refused re-use (an aircraft used twice within 60 s). The refusal follows the weapon spec and
  the button's IDLE test (0x10033c194).
