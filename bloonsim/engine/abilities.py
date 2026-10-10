"""Activated tower abilities (weapons with ``ManuallyFired: true``).  [WS4]

The weapon's ``CooldownTime`` is the ability cooldown. With ``StartsOnCooldown``, the first use waits one full
cooldown. ``AbilityCooldown`` modifiers (Energy Beacon x0.7) apply. Deactivated Abilities (sabotage) blocks use.
Readiness is visible to the owner only (VisibilityConfig).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.state import MatchState


def ability_slots(gd: "GameData", tower_type: str, p1: int, p2: int) -> tuple[int, ...]:
    """Weapon slots that are abilities for this combo."""
    raise NotImplementedError("WS4")


def use_ability(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, tower_id: int,
                slot: int | None) -> "RejectReason | None":
    """Fire an ability now; returns None on success or the rejection reason."""
    raise NotImplementedError("WS4")
