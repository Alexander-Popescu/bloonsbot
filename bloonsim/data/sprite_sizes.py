"""Atlas frame sizes needed by the engine: the default collision radius of a projectile.  [VERIFY]

CONFIRMED rule (``CWeaponFactory::ReadTask`` 0x1000b61d1-0x1000b6241, creation path only): a projectile, harpoon or
RBE projectile without a ``Radius`` key gets

* ``0.5 * SSpriteInfo+0x2c`` when its ``GraphicName`` names a frame of the ``InGame`` atlas
  (``CTextureManager::GetSpriteInfoPtr`` @0x1000b0e2d). [merge] ``+0x2c`` is first ``|h * scale|`` (the trimmed
  cell height, @0x1008ea216), but the function's single exit path overwrites +0x28/+0x2c at 0x1008eae87 with
  ``|(aw, ah) * scale|`` whenever (aw, ah) != (0, 0) (select @0x1008ea103-0x1008ea123).
  ``CTextureManager::CreateSpriteInfoFromElement`` @0x10091bdbc defaults aw/ah to trunc(w)/trunc(h)
  (0x10091c08b-0x10091c098) before reading the optional attributes, so ``+0x2c`` is the **untrimmed** frame height
  ``ah`` times the atlas scale (the VERIFY pass had stopped at the first store; WS9 had it right). The scale is 0.5
  for the High atlases (``CTextureManager::GetSpriteScale`` table @0x100b463c0 = {1, 0.5, 0.5, 0.25}; High = 2 px
  per logical unit, see docs/simulator/assets.md §1.4). So the radius is ``ah_px / 4`` logical units.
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

#: [WS9] Untrimmed frame height ``ah`` (High atlas px, ``Textures/High/InGame.xml``, via
#: ``assets_local/manifest.json`` ``frames["InGame/<name>"].size[1]``, game 6.24) of every task ``GraphicName``.
#: Equal to the trimmed ``h`` above except ``bomb_tower_bomb_01`` (51 vs 41).
UNTRIMMED_HEIGHT_PX: dict[str, int] = {
    "banana_box": 58, "bananas": 38, "bomb_tower_bomb_01": 51, "boomerang": 20, "boomerang_red": 20,
    "buccaneer_monkey_pirates_harpoon": 15, "dart_monkey_dart": 40, "dartling_gun_laser": 58,
    "dartling_gun_rocket": 31, "engineer_nail": 19, "frag_shrapnel": 19, "glaive": 53, "glaive_red": 53,
    "glue_gunner_glue_green": 24, "glue_gunner_glue_yellow": 24, "glue_splat": 65, "glue_splat_green": 65,
    "grape": 18, "ice_shard": 40, "monkey_apprentice_dragon_breath_01": 61,
    "monkey_temple_bomb_tower_projectile": 59, "monkey_temple_glue_tower_projectile": 38,
    "monkey_temple_ice_tower_projectile": 59, "monkey_temple_supermonkey_projectile": 36,
    "ninja_throwing_star": 25, "spectre_mortar_bomb": 36, "spikeopult_ball": 26,
    "supermonkey_laser_vision_projectile_single": 37, "supermonkey_plasma_vision_projectile": 55,
    "supermonkey_sun_god_projectile": 32, "supermonkey_tech_terror_projectile": 66, "tack_shooter_tack": 23,
    "track_glue": 51,
}

#: Atlas scale of the High textures (CTextureManager::GetSpriteScale, eTextureSize High).
HIGH_ATLAS_SCALE = 0.5

#: [RE-BLOONS] Local bounds ``(minX, minY, maxX, maxY)`` (float32, logical units) of each bloon scene
#: (``SpriteFile`` / ``SpriteFilesAtDamageLevels`` of the .bloon files), as ``CCompoundSprite::CalculateBounds(false)``
#: @0x1008e1f48 computes them (start +-100000 @0x100b44740; CalculateCurrentBounds @0x1008e1fee takes the min/max of
#: every actor, shown or not). Per sprite actor (CRenderableTextureObject::GetMinY/GetMaxY @0x10039732c/0x100397380,
#: same for x): ``pos + s*off -/+ |s|*half``, half = 0.5 x the untrimmed frame size x 0.5 (High atlas, SSpriteInfo
#: +0x28/+0x2c); ``off`` from CRenderableTextureObject::SetVerts @0x10083118e: x Alignment 1 -> +half, 2 -> -half;
#: y Alignment 3 -> +half, 4 -> -half; 0 -> 0 (its pixel-snap branch needs +0xe0, cleared by CCompoundSprite::Load
#: @0x1008e1cb7). Per nested compound (CCompoundSprite::GetMaxY @0x100173baa): ``pos + s*bound``.
#: Generated from ``assets_local/manifest.json`` frame sizes and ``Assets/JSON/BloonSprites`` (game 6.24).
#: CONFIRMED for the small bloons (one centred actor size defines both extremes). PROVISIONAL for MOAB-class: the
#: actors' ``Flip`` (1, and 2 on Blimpenginefirecompoundsprite in the *04 scenes) and the animation timelines
#: applied by CCompoundSprite::Load are not modelled (their spacing is 20 either way; only the RayIntersect radius
#: depends on these heights).
BLOON_SCENE_BOUNDS: dict[str, tuple[float, float, float, float]] = {
    "Bfb01.json": (-58.400001525878906, -47.25, 58.400001525878906, 105.25),
    "Bfb02.json": (-58.400001525878906, -47.25, 58.400001525878906, 105.25),
    "Bfb03.json": (-58.400001525878906, -47.25, 65.75, 112.75),
    "Bfb04.json": (-58.75, -47.25, 65.75, 112.75),
    "Moab01.json": (-26.5, -32.5, 20.0, 76.5),
    "Moab02.json": (-26.5, -32.5, 26.799999237060547, 76.5),
    "Moab03.json": (-30.625, -32.5, 30.625, 94.75),
    "Moab04.json": (-30.625, -32.5, 30.625, 94.75),
    "Zomg01.json": (-59.400001525878906, -60.5, 59.400001525878906, 113.0),
    "Zomg02.json": (-59.400001525878906, -60.5, 59.400001525878906, 113.0),
    "Zomg03.json": (-59.400001525878906, -60.5, 68.75, 113.0),
    "Zomg04.json": (-59.400001525878906, -74.75, 68.75, 98.0),
    "black_bloon": (-15.0, -14.25, 15.0, 14.25),
    "blue_bloon": (-15.0, -14.25, 15.0, 14.25),
    "ceramic_bloon": (-15.0, -14.25, 15.0, 14.25),
    "green_bloon": (-15.0, -14.25, 15.0, 14.25),
    "lead_bloon": (-15.0, -14.25, 15.0, 14.25),
    "pink_bloon": (-15.0, -14.25, 15.0, 14.25),
    "rainbow_bloon": (-15.0, -14.25, 15.0, 14.25),
    "red_bloon": (-15.0, -14.25, 15.0, 14.25),
    "white_bloon": (-15.0, -14.25, 15.0, 14.25),
    "yellow_bloon": (-15.0, -14.25, 15.0, 14.25),
    "zebra_bloon": (-15.0, -14.25, 15.0, 14.25),
}


#: [tv2-engineer] ``stageOptions.StageLength`` (seconds, float32 in the game) of the sprite scenes used by Effects that
#: have sub-tasks (their animation end can terminate the effect first: engine.tasks.core.effect_with_tasks).
#: From ``Assets/JSON/WeaponSprites/*.json`` (game 6.24); regenerate after a game update.
EFFECT_STAGE_LENGTH: dict[str, float] = {
    "engineer_trap_spawn.json": 0.2000000029802322,
    "engineer_sentry_spawn.json": 0.45,
    "engineer_sentry_spawn_red.json": 0.45,
    "engineer_foam_puddle_spawn.json": 0.300000011920929,
    "bloon_snipe.json": 0.884548544883728,
}


def default_projectile_radius(graphic_name: str | None) -> float:
    """Radius the engine gives a projectile created without ``Radius`` (rule in the module docstring)."""
    if graphic_name:
        ah = UNTRIMMED_HEIGHT_PX.get(graphic_name)
        if ah is None:
            size = FRAME_SIZE_PX.get(graphic_name)
            ah = size[1] if size is not None else None
        if ah is not None:
            return 0.5 * (ah * HIGH_ATLAS_SCALE)
    return DEFAULT_PROJECTILE_RADIUS
