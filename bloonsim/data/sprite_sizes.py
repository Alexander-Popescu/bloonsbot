"""Atlas frame sizes needed by the engine: the default collision radius of a projectile.  [VERIFY]

CONFIRMED rule (``CWeaponFactory::ReadTask`` 0x1000b61d1-0x1000b6241, creation path only): a projectile, harpoon or
RBE projectile without a ``Radius`` key gets

* ``0.5 * SSpriteInfo+0x2c`` when its ``GraphicName`` names a frame of the ``InGame`` atlas
  (``CTextureManager::GetSpriteInfoPtr`` @0x1000b0e2d). ``+0x2c`` is ``|h * scale|``, the **trimmed** cell height
  ``h`` times the atlas scale (``SpriteInformation::GetSpriteInfo`` @0x1008ea1f9-0x1008ea216, called from
  ``CTextureManager::CreateSpriteInfoFromElement`` @0x10091c1d8). The scale is 0.5 for the High atlases
  (``CTextureManager::GetSpriteScale`` table @0x100b463c0 = {1, 0.5, 0.5, 0.25}; High = 2 px per logical unit, see
  docs/simulator/assets.md §1.4). So the radius is ``h_px / 4`` logical units.
* ``5.0`` (constant @0x100b0e490) otherwise: a ``SpriteFile`` scene (compound sprite) or no graphic at all.

An upgrade that edits the task later (``ReadTask`` in upgrade mode, flag ``-0x2c``) never recomputes it: the radius
comes from the graphic the task had in the weapon file that created it.

``FRAME_SIZE_PX`` holds (w, h) of the trimmed ``InGame`` cells (``x y w h`` in ``Textures/High/InGame.xml``) for every
``GraphicName`` used in the 6.24 weapon and upgrade files. Generated from ``assets_local/manifest.json``
(``frames["InGame/<name>"].rect``) by the verification agent; regenerate after a game update.
"""

from __future__ import annotations

#: Default radius when no InGame frame is found (SpriteFile scenes, no graphic): constant @0x100b0e490.
DEFAULT_PROJECTILE_RADIUS = 5.0

FRAME_SIZE_PX: dict[str, tuple[int, int]] = {
    "banana_box": (49, 58),
    "bananas": (50, 38),
    "bomb_tower_bomb_01": (38, 41),
    "boomerang": (35, 20),
    "boomerang_red": (36, 20),
    "buccaneer_monkey_pirates_harpoon": (80, 15),
    "dart_monkey_dart": (12, 40),
    "dartling_gun_laser": (23, 58),
    "dartling_gun_rocket": (21, 31),
    "engineer_nail": (5, 19),
    "frag_shrapnel": (12, 19),
    "glaive": (50, 53),
    "glaive_red": (50, 53),
    "glue_gunner_glue_green": (11, 24),
    "glue_gunner_glue_yellow": (11, 24),
    "glue_splat": (66, 65),
    "glue_splat_green": (66, 65),
    "grape": (14, 18),
    "ice_shard": (10, 40),
    "monkey_apprentice_dragon_breath_01": (38, 61),
    "monkey_temple_bomb_tower_projectile": (30, 59),
    "monkey_temple_glue_tower_projectile": (17, 38),
    "monkey_temple_ice_tower_projectile": (36, 59),
    "monkey_temple_supermonkey_projectile": (36, 36),
    "ninja_throwing_star": (25, 25),
    "spectre_mortar_bomb": (18, 36),
    "spikeopult_ball": (26, 26),
    "supermonkey_laser_vision_projectile_single": (12, 37),
    "supermonkey_plasma_vision_projectile": (49, 55),
    "supermonkey_sun_god_projectile": (45, 32),
    "supermonkey_tech_terror_projectile": (59, 66),
    "tack_shooter_tack": (9, 23),
    "track_glue": (43, 51),
}

#: Atlas scale of the High textures (CTextureManager::GetSpriteScale, eTextureSize High).
HIGH_ATLAS_SCALE = 0.5


def default_projectile_radius(graphic_name: str | None) -> float:
    """Radius the engine gives a projectile created without ``Radius`` (rule in the module docstring)."""
    if graphic_name:
        size = FRAME_SIZE_PX.get(graphic_name)
        if size is not None:
            return 0.5 * (size[1] * HIGH_ATLAS_SCALE)
    return DEFAULT_PROJECTILE_RADIUS
