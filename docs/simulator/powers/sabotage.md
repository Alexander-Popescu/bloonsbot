# Sabotage powers in the simulator

Status of the 13 powers of category `Sabotage` (BTD Battles 1 Steam 6.24). Data: `PowerDefinitions/SabotagePower_*.power`,
`WeaponDefinitions/SabotagePower/*.weapon`, `TowerDefinitions/SabotagePower.tower` (an agent tower with no weapon of
its own). Background and counter-play: [research/powers/sabotage.md](../../../research/powers/sabotage.md).

Code: `bloonsim/engine/tasks/powers_sabotage.py` (handlers, message, effect queries; its module docstring cites every
address). Tests: `tests/powers/test_sabotage_powers.py`.

## How a cast reaches the victim

1. Player 0 sends `ActivatePower(power)` (Knock Out: `ActivatePower(power, target_tower_id=...)`).
   `match.powers.activate_power` checks, in this order: loadout, **Power Lock on the caster**, uses, global power
   lock, cooldown, and (Knock Out) the target. It then uses the power (`uses += 1`, `elapsed = 0`, global lock).
2. It posts a `sabotage_power` NetMessage (`{power, caster, target, x, y, target_tower_id}`). This is network event 51
   (`SOpponentPlayedAPower`). The game also fires the power on the caster's *mirror* of the victim, which the sim
   does not simulate.
3. The message is delivered `network_latency_s` later, in the NETWORK phase of a later tick. The power weapon's task
   tree then runs on the **victim's own field** (`CPowerFactory::FirePowerTasks`). Every effect starts at delivery.
4. The live tasks are processed in the victim's TASKS phase from the delivery tick on. `elapsed += dt` (float32)
   counts real time, between rounds too, and the effect ends at `elapsed >= Duration`. A `Duration` of D seconds
   therefore lasts `n` TASKS passes, where `n` is the first count with `n` float32 additions of dt reaching D: 109
   for 1.8 s, 330 for 5.5 s, 480 for 8 s, 600 for 10 s, 721 for 12 s, 901 for 15 s. The last pass is at tick
   `arrival + n - 1`.

Uses (`Count`) and cooldown (`MaxCooldown`/`MinCooldown`, initial half charge) come from the `.power` file through
the generic tracker (ES §9.1). No COBRA reducer applies to Sabotage.

## Per power

"Task tree" lists the non-cosmetic tasks (the `Effect` tasks are visual only).

| Power | Status | Task tree | Effect as implemented | Evidence |
|---|---|---|---|---|
| Slow | done | `TowerModifier` Range 100000, level 1, 8 s, Cooldown/FireDelay x1.17647, new towers no, moving no | Every victim tower and aircraft that exists at arrival: cooldown and fire delay x1.17647 (attack rate x0.85). A running cooldown changes at once. A second cast stacks multiplicatively. Towers placed later are not slowed. | ES §6.2, §9.2. `CApplyTowerModifierTask::AddModifier` @0x100398be8 (Stackable default true) |
| Long Slow | done | same, 12 s | as Slow, for 12 s | data |
| Extra Slow | done | same, 8 s, x1.3333 | attack rate x0.75 | data |
| Tower Blindness | done | `TowerModifier` 12 s, TargetRange / ProjectileLifetime / ProjectileCutOff x0.40 | Range x0.4 (targeting and range-scaled tasks). Lifetime and cut-off of projectiles fired during the window x0.4 (fire-time snapshot, ES §6.2). There is no camo or targeting ban. | data, `engine.projectiles` snapshot reads |
| Cripple | done | `TowerModifier` 8 s, Cooldown/FireDelay x1.3333, TargetRange/ProjectileLifetime/ProjectileCutOff/PoppingPower x0.75 | as above. Pierce `PoppingPower` is truncated to an int after the multiply (2 becomes 1). | ES §6.2 |
| Sell Freeze | done | `DisableUIFeature` DurationTime 12, DisableSellingTowers | The victim's `SellTower` is rejected (`SELL_BLOCKED`) for 12 s, for every tower, including ones bought during the window. Upgrades, abilities and powers are unaffected. | `CDisableUIFeatureTask` @0x10022d956..0x10022dd9c, `CGame::HandleEvent` @0x100218aec / @0x100218b36 (profile counter +0x368), Sell button @0x100669920 / @0x1006cac3f |
| Eco Nerf | done | `AddCashMult` x0.5, DurationTime 12, MoneySourceBlacklist [] (mask 0xffff) | Every cash gain of the victim is x0.5 for 12 s: income ticks, sells, banana and bank collection, power/task cash, pops. Two casts multiply (x0.25). | `CAddCashMultTask` @0x100152632..0x100152e02, `CGameProfile::AddMoney` @0x10024e97e, `GetMoneyMult` @0x10024e9bc |
| Eco Choke | done | `AddCashMult` x0.0, 5.5 s, blacklist SellTower, Task, Tax, PerPop, PerLeak | Income ticks, banana collection and bank withdrawals give 0 for 5.5 s. Sells, power/task cash, tax, pops and leaks are unaffected. | as Eco Nerf. Source flags: see the AddMoney callers in the module doc |
| Price Gouge | done | `UITowerCostMult` x1.5 (15 s) + `TowerModifier` Cost x1.5, level 8, ReplacesPriorityLevel, 15 s, new towers **yes**, moving **yes** | (a) Upgrades of existing towers cost `round5(price x1.5)`. (b) A tower placed in the window costs `round5(price x1.5)`, because the placing tower holds the Cost modifier from `CTowerMovedEvent`. It keeps one Cost modifier (moved + spawned do not stack), so its upgrades cost x1.5 too. (c) Placing needs `cash >= trunc(prototype price x1.5)` (the greyed tower button, `CanAffordTower`), else `INSUFFICIENT_CASH`. (d) Sell values follow the price actually paid. | `CUITowerCostMultTask` @0x1000f3102.., `CTowerSelectionScreen::GetTowerPrice` @0x100576f24, `CanAffordTower` @0x100576e96, `buy_tower` @0x10053d749 (no UI mult), `move_tower` @0x10053a031 (moved event 0x10053a149), moved handler @0x100399746 |
| Deactivated Abilities | done | `DisableUIFeature` 15 s, DisableAbilities | The victim's `UseAbility` is rejected (`ABILITIES_BLOCKED`) for 15 s. Ability cooldowns keep recharging. Abilities already running are unaffected. | counter +0x360. `CAbilityButton::Process` @0x10033c2b8 |
| Knock Out | done | `TowerModifier` Range 5 (3.125 world units) at the picked tower, level 1, 8 s, IsFunctionallyEnabled [true, false] | `target_tower_id` must be one of the victim's towers that is not an aircraft, power tower or sold tower, else `POWER_INVALID_TARGET` (no use spent). The tower (and its aircraft) is disabled for 8 s: no weapon processing at all (no targeting, firing, farm production, or cooldown/ability recharge) and it does not spot for other towers. A village stops buffing; nearby towers are re-combined without its aura and get it back when it is re-enabled. A tower-sourced timed modifier (e.g. an Overclock it gave) is removed while it is disabled and re-applied at re-enable. The victim can still sell, upgrade and retarget it. | `CPowerButton::HandleEvent(CPickedTowerTargetEvent)` @0x1004664ee, `GetValidTowers` @0x1004a193c, `CBaseTower::ProcessWeapon` @0x1002b2d96 (0x1002b2ddb, 0x1002b309d), `RecombineTowerModifiers` 0x10016db5c, `CApplyTowerModifierTask::Process` 0x10039a4b6..0x10039a4f4 |
| Team Tower Stun | done | `TowerModifier` Range 100000, level 1, **1.8 s** (data; the visual and description say 1.7), IsFunctionallyEnabled [true, false], moving **yes** | Every victim tower and aircraft is disabled for 1.8 s (109 TASKS passes). A tower placed during the stun is also disabled until it ends, and so is an aircraft launched during it (moved event). | as Knock Out. Moved event: `move_tower` 0x10053a149, `CAircraft::UpdateMotion` 0x10029e8f9 |
| Power Lock | done | `DisableUIFeature` 10 s, DisablePowers (DisableAbilities false) | The victim's `ActivatePower` is rejected (`POWER_LOCKED`) for 10 s, before the uses and cooldown checks. Powers already running (Tower Boost, slows, ...) keep going. | counter +0x364. `CPowerButton::Process` @0x100464e5b, `ButtonPressed` 0x100464f8a |

All three `DisableUIFeature` flags are per-profile counters in the game: they are incremented at FireAt and
decremented at Terminate. Overlapping casts therefore nest; the feature comes back when the last one ends. The sim
derives the same answer from the alive tasks.

## Boolean modifiers

The game stores a boolean pair as `(override, value)`. Per modifier, in stack order, the rule is
`x = value if override else x` (`CTowerFactory::ReadTowerModifier` 0x1000a0fab, `CModifierStack::CalculateIsFunctionallyEnabled`
@0x1002b837c). `[true, false]` therefore disables the tower. The generic `engine.modifiers.apply_flag` reads pairs as
`x and a or b`, which would leave the tower enabled, so `powers_sabotage.functionally_enabled` implements the game's
rule. `apply_flag` is left unchanged: it gives the same result for every other boolean pair in the 6.24 data (all of
them are `[true, true]`).

## Fast path

`bloonsim.fast.bridge.check_supported` already refuses unknown NetMessage kinds and every live task that is not a
projectile, so a state with a `sabotage_power` message in flight or a live sabotage task runs on Python (tested).
Nothing is left behind when the effects end.

## Shared-file edits (for the manual merge)

| File | Edit |
|---|---|
| `bloonsim/engine/tasks/__init__.py` | one import line for `powers_sabotage` |
| `bloonsim/engine/modifiers.py` | `TowerModifierTask.moving_power` and `.src_enabled` fields (digested only when not default, so goldens are unchanged). `fire_tower_modifier` sets `moving_power`. `process_tower_modifier_task` calls `powers_sabotage.on_modifier_task_process`. `combine_auras` skips a disabled aura source. |
| `bloonsim/engine/towers.py` | `process_tower`: no weapon processing while not functionally enabled |
| `bloonsim/engine/weapons.py` | spotter loop skips disabled towers |
| `bloonsim/match/economy.py` | `add_cash` multiplies by `powers_sabotage.money_multiplier` |
| `bloonsim/match/powers.py` | `activate_power`: Power Lock check, TargetTower target, `Sabotage` category posts `sabotage_power` |
| `bloonsim/match/match.py` | `_do_sell` (Sell Freeze), `_do_ability` (Deactivated Abilities), `_do_place` (UI gate, `on_tower_placed`), `tower_price` (placing Cost pairs) |
| `bloonsim/match/network.py` | one docstring table row |

## Open questions

- **Abilities of a knocked-out tower.** Activating one is not gated by `IsFunctionallyEnabled`: none of its 7
  readers is ability code. The ability weapon itself is not processed while the tower is disabled. Whether a
  `UseAbility` on a disabled tower still fires its effect at once is not traced. The sim keeps its existing ability
  path (allowed).
- **Generic ModifyMovingTowers.** `ModifyMovingTowers` defaults to **true** (ctor @0x100397fa8). Tower-sourced
  TowerModifiers without the key (for example Overclock's children) also pick up towers that are dragged or placed
  into their range in the game. The sim applies the moved-tower rule only to power tasks (Team Tower Stun, Price
  Gouge). This is outside the sabotage scope.
- **Knock Out on overlapping towers.** The 3.125-unit radius can also catch another tower whose centre lies within
  it (e.g. a sentry on its parent's spot). The sim follows the radius, as the game does. Whether that ever happens
  in practice is untested.
