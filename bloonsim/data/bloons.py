"""Bloon definitions (``BloonDefinitions/*.bloon``; list from ``BloonDefinitions/CacheList.json``).  [WS1]

Research: research/bloons.md. Notes:
* ``MOAB.bloon`` is absent from CacheList.json but MOAB rounds exist; load it anyway (rounds.md OQ 7).
* ``TestBloon.bloon`` is not in CacheList and must not be loaded.
* RBE is the file value (already includes children); lives lost on leak = file RBE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class BloonDef:
    name: str  # "Red" ... "ZOMG" (file stem)
    initial_health: float  # InitialHealth (HP of this layer)
    rbe: int  # RBE (file value; lives lost on leak)
    children: tuple[str, ...]  # ChildBloons, file stems in order
    base_speed: float  # BaseSpeed x f32(9/14) as the game stores it (data.units.scale_bloon_speed; 70 -> 45)
    speed_multiplier: float  # SpeedMultiplier
    radius: float  # Radius (projectile collision); default Scale * 13 when absent (ES §0)
    hit_addon: float  # HitAddon x 0.625 (world units, ES §1.5): added to tower range and AoE radius (§4.3, §5.5)
    damage_immunity: frozenset[str]  # DamageImmunity (membership tests only)
    status_immunity: frozenset[str]  # StatusImmunity
    is_moab_class: bool  # type flag >= constants.MOAB_CLASS_MIN_FLAG (MOAB/BFB/ZOMG)
    can_go_underground: bool  # CanGoUnderground (default true; MOAB-class false) (ES §0, §3.2)
    rotate_to_path_direction: bool | None
    draw_layer: str | None  # DrawLayer ("Air" for MOAB-class)
    scale: float | None  # Scale (visual)
    raw: Mapping[str, Any] = field(default_factory=dict)


    @property
    def type_flag(self) -> int:
        """Bloon type bit (ES §0)."""
        from bloonsim.constants import BLOON_TYPE_FLAGS

        return BLOON_TYPE_FLAGS[self.name]


BLOON_DIR = "BloonDefinitions"
#: Default Scale when a file has neither Radius nor Scale. Unreached in 6.24 data (every file sets Radius).
_DEFAULT_SCALE = 1.0
#: ES §0: Radius defaults to Scale x 13.
_RADIUS_PER_SCALE = 13.0


def _stem(file_name: str) -> str:
    return file_name[:-len(".bloon")] if file_name.endswith(".bloon") else file_name


def parse_bloon(name: str, raw: Mapping[str, Any]) -> BloonDef:
    from bloonsim.constants import BLOON_TYPE_FLAGS, MOAB_CLASS_MIN_FLAG
    from bloonsim.data.units import scale_bloon_speed, scale_hit_addon

    scale = raw.get("Scale")
    if "Radius" in raw:
        radius = float(raw["Radius"])
    else:
        radius = (float(scale) if scale is not None else _DEFAULT_SCALE) * _RADIUS_PER_SCALE
    return BloonDef(
        name=name,
        initial_health=float(raw["InitialHealth"]),
        rbe=int(raw["RBE"]),
        children=tuple(_stem(c) for c in raw.get("ChildBloons", ())),
        # [verify1] CBloonFactory::Create @0x100082bb3 reads BaseSpeed with the float32 9/14 scale (70 -> 45)
        base_speed=scale_bloon_speed(raw["BaseSpeed"]),
        speed_multiplier=float(raw.get("SpeedMultiplier", 1.0)),
        radius=radius,
        # [merge] ES §1.5: CBloonFactory::Create @0x100082dfd reads HitAddon with the 0.625 scale (MOAB 45 -> 28.125)
        hit_addon=scale_hit_addon(raw.get("HitAddon", 0.0)),
        damage_immunity=frozenset(raw.get("DamageImmunity", ())),
        status_immunity=frozenset(raw.get("StatusImmunity", ())),
        is_moab_class=BLOON_TYPE_FLAGS[name] >= MOAB_CLASS_MIN_FLAG,
        can_go_underground=bool(raw.get("CanGoUnderground", True)),
        rotate_to_path_direction=raw.get("RotateToPathDirection"),
        draw_layer=raw.get("DrawLayer"),
        scale=float(scale) if scale is not None else None,
        raw=raw,
    )


def load_bloons(root: Path) -> tuple[dict[str, BloonDef], tuple[str, ...]]:
    """Return (defs by name, rank order Red..ZOMG).

    Rank order = ascending ``constants.BLOON_TYPE_FLAGS`` (CONFIRMED, ES §0): Red, Blue, Green, Yellow, Pink, Black,
    White, Lead, Zebra, Rainbow, Ceramic, MOAB, BFB, ZOMG.

    Loaded set: the CacheList files plus every bloon reachable from them through ``ChildBloons`` (this is how
    ``MOAB.bloon``, absent from CacheList, gets in). ``TestBloon`` is never reachable.
    """
    from bloonsim.constants import BLOON_TYPE_FLAGS
    from bloonsim.data import jsonc

    d = Path(root) / BLOON_DIR
    todo = [_stem(f) for f in jsonc.load(d / "CacheList.json")["Files"]]
    raws: dict[str, Mapping[str, Any]] = {}
    while todo:
        name = todo.pop(0)
        if name in raws or name == "TestBloon":
            continue
        raws[name] = jsonc.load(d / f"{name}.bloon")
        todo.extend(_stem(c) for c in raws[name].get("ChildBloons", ()))
    order = tuple(sorted(raws, key=lambda n: BLOON_TYPE_FLAGS[n]))
    return {n: parse_bloon(n, raws[n]) for n in order}, order
