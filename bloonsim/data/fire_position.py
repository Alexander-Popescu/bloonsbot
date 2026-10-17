"""[verify1] Tower launch offsets: the ``FirePosition`` custom variable of the tower's compound sprite.

``CBaseTower::SetSprite`` @0x1002b22ec reads the sprite's animation custom variable ``"FirePosition"``
(string @0x100b6d4d7) into tower +0x2d8/+0x2dc (a CVec2, (0, 0) when absent) and stores its angle
``a0 = (float)atan2((double)y, (double)x)``, plus 2*pi when negative, at +0x2e0. ``CBaseTower::GetLaunchPosition``
@0x1002b25ac returns ``position + sqrtf(x*x + y*y) * (cosf(a), sinf(a))`` with ``a = rot(+0xbc) * pi / 180 + a0``,
and ``CWeapon::Fire`` @0x10036de45 passes it to every root task as the fire origin.

Which sprite a tower shows: ``TowerSpriteUpgradeDefinitions/<SpriteUpgradeDefinition>`` (tower key, default
``<Type>.json``) maps the upgrade levels ``"<t1><t2>"`` to an
index into its ``Sprites`` list (a ``TowerSprites/<name>.json`` compound sprite). Towers without that file use the
tower's ``SpriteFile`` / type name. Skins (TowerSkinDefinitions) are not modelled: the default sprite is used.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from bloonsim.data import jsonc


def _load(path: Path) -> Any:
    try:
        return jsonc.load(path)
    except (OSError, ValueError):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


@lru_cache(maxsize=None)
def _sprite_fire_position(root: str, sprite: str) -> tuple[float, float]:
    d = _load(Path(root) / "TowerSprites" / f"{sprite}.json")
    if not isinstance(d, dict):
        return (0.0, 0.0)
    for v in d.get("customvariables") or ():
        # [tv2-sub] CStageLoader::LoadVersion1 @0x10090df87 / LoadVersion0 @0x10090fefa: the variable's name is
        # "VariableName", or "Name" when that is missing / empty (@0x10090e01a); its type "ValueType", else "Type"
        # (@0x10090e0e4). SubmarineBallisticMissileFire / SubmarineFirstStrikeBallisticMissileFire use Name/Type.
        if isinstance(v, dict) and (v.get("VariableName") or v.get("Name")) == "FirePosition":
            val = v.get("Value")
            if isinstance(val, (list, tuple)) and len(val) >= 2:
                return (float(val[0]), float(val[1]))
    return (0.0, 0.0)


@lru_cache(maxsize=None)
def _upgrade_sprites(root: str, file_name: str) -> tuple[dict[str, str], dict[str, int]] | None:
    d = _load(Path(root) / "TowerSpriteUpgradeDefinitions" / file_name)
    if not isinstance(d, dict):
        return None
    sprites = {str(k): str(v) for k, v in (d.get("Sprites") or {}).items()}
    levels = {str(k): int(v) for k, v in (d.get("UpgradeLevels") or {}).items()}
    return sprites, levels


def tower_sprite_name(root: Path | str, tower: str, tier1: int, tier2: int, upgrade_file: str | None = None) -> str:
    """Compound sprite a ``tower`` at upgrade tiers (tier1, tier2) shows (default skin). ``upgrade_file``: the
    tower's ``SpriteUpgradeDefinition`` key (default ``<tower>.json``)."""
    us = _upgrade_sprites(str(root), upgrade_file or f"{tower}.json")
    if us is not None:
        sprites, levels = us
        idx = levels.get(f"{int(tier1)}{int(tier2)}")
        if idx is not None and str(idx) in sprites:
            return sprites[str(idx)]
        if "0" in sprites:
            return sprites["0"]
    return tower


def fire_position(root: Path | str, tower: str, tier1: int, tier2: int,
                  upgrade_file: str | None = None) -> tuple[float, float]:
    """The tower sprite's ``FirePosition`` (world units, unrotated; (0, 0) when the sprite has none)."""
    return _sprite_fire_position(str(root), tower_sprite_name(root, tower, tier1, tier2, upgrade_file))
