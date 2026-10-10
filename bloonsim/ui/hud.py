"""HUD widgets: cash, income + next-tick timer, lives, round, tower shop, upgrade panel, send menu (with
camo/regrow toggles and prices from ``Observation.send_menu``), power buttons (hotkeys 5/6/7), speed controls.  [WS6]
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation


@dataclass(slots=True)
class UiState:
    """Pure UI state (selection, hover, pending placement); never part of the sim state."""

    selected_tower: int | None = None
    placing: str | None = None
    placing_power: str | None = None
    hover: tuple[str, float, float] | None = None
    camo_toggle: bool = False
    regrow_toggle: bool = False
    messages: list[str] = field(default_factory=list)


class Hud:
    def layout(self, width: int, height: int) -> None:
        raise NotImplementedError("WS6")

    def draw(self, surface: Any, obs: "Observation", ui: UiState) -> None:
        raise NotImplementedError("WS6")

    def handle_click(self, pos: tuple[int, int], obs: "Observation", ui: UiState) -> list["Action"]:
        raise NotImplementedError("WS6")
