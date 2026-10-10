"""Power trackers, activation, and the PROFILE phase (ES §9, CONFIRMED unless noted).  [WS4]

* Loadout: ``RulesInfo.forced_powers`` when set (Boosts Only: TowerPower_Boost, BloonPower_Boost,
  TrackPower_RedHotSpikes), minus ``banned_powers``, at most ``maximum_powers``.
* Trackers (``CGameProfile::StartGame``): one per power. ``max_uses = Count`` (3 each). Initial ``elapsed =
  MaxCooldown * POWER_INITIAL_ELAPSED_FRACTION`` (0.5) when HasInitialCooldown, else MaxCooldown.
  * Cooldown = ``max(MaxCooldown - sum(reducer towers), MinCooldown)``, i.e. **30 s** for both boosts.
  * ``PowerCooldownMultiplier`` is never read.
  * ``Update(dt)``: ``if elapsed < cooldown: elapsed += dt`` (float32), every tick from match start (InitialRoundDelay
    included). The first boost is therefore ready at tick 901 with float32 accumulation (ES expects ~900; lldb check
    pending).
  * Red Hot Spikes (MaxCooldown 0) is ready at once.
* Use (``CPowerButton::UsePower``): energy (0), ``CPowerPlayedEvent``, ``tracker.Use`` (uses += 1, elapsed = 0),
  ``global_power_lock = PowerGlobalCooldown`` (0 in Boosts Only). Refused while the lock > 0, the tracker is not
  ready, or uses >= Count.
* Dispatch:
  * Tower Boost: modifier on the caster's towers (live "tower_modifier" task on the caster's field).
  * Bloon Boost: posts a ``bloon_boost`` message; on arrival a ``SpawnModifierInstance`` is added to the
    **opponent's field**.
  * Red Hot Spikes: a placed power tower (``PlacementMode: Tower``, on-path mask rule) that fires its tasks
    and is destroyed.
* PROFILE phase (``CGameProfile::Process``): ``Update(dt)`` for every tracker, ``game_time += dt`` (float64), and
  ``global_power_lock`` countdown (profile+0x240/+0x248; its other uses are UNKNOWN, ES UNKNOWN 10).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import ActionResult, ActivatePower
    from bloonsim.match.config import Loadout
    from bloonsim.match.state import MatchState, PowerTrackerState


def effective_powers(gd: "GameData", loadout: "Loadout") -> tuple[str, ...]:
    """Power TypeNames the player actually has (forced powers override the loadout)."""
    raise NotImplementedError("WS4")


def init_trackers(gd: "GameData", powers: tuple[str, ...]) -> list["PowerTrackerState"]:
    raise NotImplementedError("WS4")


def cooldown_of(ms: "MatchState", gd: "GameData", player: int, power: str) -> float:
    raise NotImplementedError("WS4")


def is_ready(ms: "MatchState", gd: "GameData", player: int, power: str) -> bool:
    raise NotImplementedError("WS4")


def activate_power(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, action: "ActivatePower",
                   seq: int) -> "ActionResult":
    raise NotImplementedError("WS4")


def process_profile(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase PROFILE for player ``ctx.slot``: trackers Update(dt), match clock, global power lock.

    Wave-1 seam default: advances the float64 clock and float32 tracker elapsed values exactly as described, with
    a raw MaxCooldown read from GameData (WS4 replaces it with the reducer-aware cooldown)."""
    from bloonsim.f32 import f32

    assert ctx.slot is not None
    p = ms.players[ctx.slot]
    for t in p.powers:
        cd = f32(gd.powers[t.power].max_cooldown)
        if t.elapsed < cd:
            t.elapsed = f32(t.elapsed + ctx.dt)
    if p.global_power_lock > 0.0:
        p.global_power_lock = f32(p.global_power_lock - ctx.dt)
    p.game_time += ctx.dt


def on_round_start(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Round-start hook for field ``ctx.slot`` (round-scoped power effects; none in Boosts Only)."""
    raise NotImplementedError("WS4")
