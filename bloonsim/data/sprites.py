"""Atlas frame sizes the engine reads for gameplay (not for drawing).  [WS9]

The projectile collision radius has a sprite-based default (ES §5.3a, CONFIRMED): when a ``Projectile`` /
``Harpoon`` / ``RBELimitedProjectile`` task has no ``Radius`` key, ``CWeaponFactory::ReadTask`` @0x1000b621e-
0x1000b6241 sets ``Radius = SSpriteInfo+0x2c * 0.5`` for the ``GraphicName`` frame of the ``InGame`` atlas, and
``5.0`` (constant @0x100b0e490) when the task has no ``GraphicName`` (a ``SpriteFile`` scene or nothing).
``SSpriteInfo+0x2c`` is the **untrimmed frame height** ``ah`` times the texture scale
(``SpriteInformation::GetSpriteInfo`` @0x1008ea0b9/@0x1008eae87; ``CTextureManager::GetSpriteScale`` @0x1009201a2:
High textures 0.5), i.e. the frame height in logical units. So ``Radius = ah_High / 4``.

The table holds ``ah`` (px, ``Textures/High/InGame.xml``, via ``assets_local/manifest.json`` ``frames["InGame/<name>"]
.size[1]``, game 6.24) for every ``GraphicName`` value in the 6.24 weapon, upgrade, tower and power files.
"""

from __future__ import annotations

from typing import Any, Mapping

#: Untrimmed frame height (High atlas px) of each InGame frame used as a task ``GraphicName``.
INGAME_FRAME_HEIGHT_PX: dict[str, int] = {
    "banana_box": 58,
    "bananas": 38,
    "bomb_tower_bomb_01": 51,
    "boomerang": 20,
    "boomerang_red": 20,
    "buccaneer_monkey_pirates_harpoon": 15,
    "dart_monkey_dart": 40,
    "dartling_gun_laser": 58,
    "dartling_gun_rocket": 31,
    "engineer_nail": 19,
    "frag_shrapnel": 19,
    "glaive": 53,
    "glaive_red": 53,
    "glue_gunner_glue_green": 24,
    "glue_gunner_glue_yellow": 24,
    "glue_splat": 65,
    "glue_splat_green": 65,
    "grape": 18,
    "ice_shard": 40,
    "monkey_apprentice_dragon_breath_01": 61,
    "monkey_temple_bomb_tower_projectile": 59,
    "monkey_temple_glue_tower_projectile": 38,
    "monkey_temple_ice_tower_projectile": 59,
    "monkey_temple_supermonkey_projectile": 36,
    "ninja_throwing_star": 25,
    "spectre_mortar_bomb": 36,
    "spikeopult_ball": 26,
    "supermonkey_laser_vision_projectile_single": 37,
    "supermonkey_plasma_vision_projectile": 55,
    "supermonkey_sun_god_projectile": 32,
    "supermonkey_tech_terror_projectile": 66,
    "tack_shooter_tack": 23,
    "track_glue": 51,
}

#: Texture scale of the High atlas (``CTextureManager::GetSpriteScale``: Low 1.0, High 0.5, 3 -> 0.5, 4 -> 0.25).
HIGH_TEXTURE_SCALE = 0.5
#: ``Radius`` of a projectile without ``Radius`` and without a ``GraphicName`` frame (constant @0x100b0e490).
NO_SPRITE_RADIUS = 5.0


def default_projectile_radius(params: Mapping[str, Any]) -> float | None:
    """The ``Radius`` the factory gives a projectile task without one (see the module docstring).

    Returns None when ``GraphicName`` names a frame missing from the table (data newer than 6.24)."""
    g = params.get("GraphicName")
    if not g:
        return NO_SPRITE_RADIUS
    h = INGAME_FRAME_HEIGHT_PX.get(str(g))
    if h is None:
        return None
    return float(h) * HIGH_TEXTURE_SCALE * 0.5
