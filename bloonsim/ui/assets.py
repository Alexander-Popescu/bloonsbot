"""Game art: sprite definitions from ``game_data`` (JSON) and textures extracted to ``assets_local/``.  [WS6]

``game_data/Assets/JSON`` holds the sprite *definitions* (``TowerSprites/``, ``BloonSprites/``,
``TowerSpriteUpgradeDefinitions/``, map ``.props``). The textures are still inside the game's encrypted
archive. Extract them read-only with ``tools/extract_jet.py`` (prefix filter) into the git-ignored
``assets_local/``. Never modify the Steam install. The atlas/frame format is UNKNOWN until inspected.
Missing art falls back to vector shapes, so the UI always works.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class AssetStore:
    json_root: Path
    textures_root: Path | None  # assets_local/... or None (shape fallback)
    cache: dict[str, Any] = field(default_factory=dict)  # pygame Surfaces (never stored in sim state)

    def map_background(self, map_name: str, side: str) -> Any:
        raise NotImplementedError("WS6")

    def tower_sprite(self, type_name: str, p1: int, p2: int) -> Any:
        """Via TowerSpriteUpgradeDefinitions UpgradeLevels["<p1><p2>"]."""
        raise NotImplementedError("WS6")

    def bloon_sprite(self, type_name: str, camo: bool, regrow: bool, damage_stage: int = 0) -> Any:
        raise NotImplementedError("WS6")


def find_textures_root() -> Path | None:
    raise NotImplementedError("WS6")
