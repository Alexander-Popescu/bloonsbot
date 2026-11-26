"""Tower, upgrade and weapon definitions.  [WS1]

Files (research/towers/_schema_group_a.md §1-6, _schema_group_b.md §1-4):
* ``TowerDefinitions/<TypeName>.tower`` (list: ``TowerDefinitions/CacheList.json``; also aircraft/sub-towers and
  power "towers" such as ``TrackPower_RedHotSpikes.tower``; ``TestTower`` is excluded from play).
* ``UpgradeDefinitions/<TypeName>.upgrades`` (8 entries: path 1 t1..t4 then path 2 t1..t4).
* ``WeaponDefinitions/<TypeName>/<file>.weapon`` (folder = TypeName of the tower that owns the weapon).
* ``TowerSpriteUpgradeDefinitions/<SpriteUpgradeDefinition>``: ``UpgradeLevels`` keys = the legal combos.

Weapons are exposed as a generic tree: :class:`WeaponSpec` (root fields) with :class:`TaskSpec` children
(``type`` + every other field in ``params`` + ``children`` from the nested ``Tasks``). The engine dispatches on
``TaskSpec.type`` through ``bloonsim.engine.tasks``; unknown types never break loading.

Read-only convention: ``params``/``raw`` are plain dicts (picklable) and must never be mutated after loading.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from bloonsim.data.mask import Footprint


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """One node of a weapon task tree."""

    type: str  # task "Type" (Projectile, MultiFire, AreaOfEffect, Damage, StatusEffect, ...)
    params: Mapping[str, Any]  # every field except "Type" and "Tasks" (Movement stays a nested dict)
    children: tuple["TaskSpec", ...] = ()


@dataclass(frozen=True, slots=True)
class WeaponSpec:
    """A weapon after upgrade resolution (or as loaded, for base weapons)."""

    file: str  # e.g. "DartMonkey.weapon"
    folder: str  # WeaponDefinitions/<folder>
    params: Mapping[str, Any]  # root fields except "Tasks" (TargetRange, CooldownTime, FireDelayTime, ...)
    tasks: tuple[TaskSpec, ...]

    def nominal_interval(self) -> float:
        """``CooldownTime*CooldownTimeMultiplier + FireDelayTime*FireDelayTimeMultiplier`` (multipliers default 1).
        Nominal seconds only. The engine rounds each phase up to whole ticks (ES §6.1, ``engine.weapons``)."""
        p = self.params
        cd = float(p.get("CooldownTime", 0.0)) * float(p.get("CooldownTimeMultiplier", 1.0))
        fd = float(p.get("FireDelayTime", 0.0)) * float(p.get("FireDelayTimeMultiplier", 1.0))
        return cd + fd

    def walk(self):
        """Every TaskSpec in the tree, depth first, in file order."""
        stack = list(reversed(self.tasks))
        while stack:
            t = stack.pop()
            yield t
            stack.extend(reversed(t.children))

    def to_raw(self) -> dict[str, Any]:
        """Rebuild the JSON-shaped dict (fresh, mutable copy)."""
        return weapon_to_raw(self)


@dataclass(frozen=True, slots=True)
class TowerDef:
    type_name: str
    base_cost: float
    # placement (research/maps/placement.md §3, §5)
    can_be_placed_on_land: bool
    can_be_placed_in_water: bool
    can_be_placed_on_path: bool
    can_be_placed_anywhere: bool
    can_be_overlapped: bool
    use_radius_placement: bool
    placement_radius: float
    placement_w: float
    placement_h: float
    # targeting / weapons
    can_target_camo: bool
    targeting_mode: str
    available_target_modes: tuple[str, ...]
    default_weapons: tuple[str, ...]  # slot -> file ("" = empty)
    active_weapon_slots: tuple[bool, ...]
    fires_weapons_in_sequence: bool
    firing_sequence: tuple[tuple[int, ...], ...]
    placement_firing_sequence: tuple[int, ...]
    aircraft_list: tuple[str, ...]
    duration: float | None  # temporary towers (PhoenixPlane 23 s)
    # upgrades
    upgrade_names: tuple[tuple[str, ...], tuple[str, ...]]  # [path][tier-1]
    upgrade_prices: tuple[tuple[float, ...], tuple[float, ...]]  # [path][tier-1], per tier (not cumulative)
    legal_combos: frozenset[tuple[int, int]]  # from TowerSpriteUpgradeDefinitions UpgradeLevels
    sprite_upgrade_definition: str | None
    raw: Mapping[str, Any] = field(default_factory=dict)
    #: [WS1] listed in TowerDefinitions/CacheList.json (False: loaded because it exists, e.g. power towers)
    listed: bool = True
    #: [WS1] WeaponDefinitions/<folder> holding this tower's weapons (= TypeName)
    weapon_folder: str = ""

    def footprint(self) -> "Footprint":
        """Placement footprint for :func:`bloonsim.data.mask.mask_allows` / ``footprints_overlap``."""
        from bloonsim.data.mask import Footprint

        return Footprint(
            in_water=self.can_be_placed_in_water, on_land=self.can_be_placed_on_land,
            on_path=self.can_be_placed_on_path, anywhere=self.can_be_placed_anywhere,
            can_be_overlapped=self.can_be_overlapped, use_radius=self.use_radius_placement,
            radius=self.placement_radius, w=self.placement_w, h=self.placement_h,
        )

    @property
    def has_upgrades(self) -> bool:
        return any(self.upgrade_names[0]) or any(self.upgrade_names[1])


@dataclass(frozen=True, slots=True)
class UpgradeDef:
    """One entry of ``<TypeName>.upgrades`` (kept raw; resolution lives in ``data/upgrades.py``)."""

    tower: str
    path: int  # 0 or 1
    tier: int  # 1..4
    name: str
    is_aircraft_upgrade: bool
    tower_upgrades: tuple[Mapping[str, Any], ...]  # TowerUpgrade / TowerUpgrades
    weapon_upgrades: tuple[Mapping[str, Any], ...]  # WeaponUpgrade / WeaponUpgrades
    raw: Mapping[str, Any] = field(default_factory=dict)


TOWER_DIR = "TowerDefinitions"
UPGRADE_DIR = "UpgradeDefinitions"
WEAPON_DIR = "WeaponDefinitions"
SPRITE_UPGRADE_DIR = "TowerSpriteUpgradeDefinitions"
_TASK_SKIP = ("Type", "Tasks")


def parse_task(node: Mapping[str, Any]) -> TaskSpec:
    """Convert one raw task dict (with nested ``Tasks``) into a :class:`TaskSpec`."""
    return TaskSpec(
        type=str(node.get("Type", "")),
        params={k: v for k, v in node.items() if k not in _TASK_SKIP},
        children=tuple(parse_task(c) for c in (node.get("Tasks") or ()) if isinstance(c, Mapping)),
    )


def task_to_raw(t: TaskSpec) -> dict[str, Any]:
    import copy

    d: dict[str, Any] = {"Type": t.type}
    d.update(copy.deepcopy(dict(t.params)))
    if t.children:
        d["Tasks"] = [task_to_raw(c) for c in t.children]
    return d


def weapon_from_raw(raw: Mapping[str, Any], folder: str, file: str) -> WeaponSpec:
    return WeaponSpec(
        file=file,
        folder=folder,
        params={k: v for k, v in raw.items() if k != "Tasks"},
        tasks=tuple(parse_task(t) for t in (raw.get("Tasks") or ()) if isinstance(t, Mapping)),
    )


def weapon_to_raw(w: WeaponSpec) -> dict[str, Any]:
    import copy

    d = copy.deepcopy(dict(w.params))
    if w.tasks or "Tasks" in d:
        d["Tasks"] = [task_to_raw(t) for t in w.tasks]
    return d


def load_weapon(root: Path, folder: str, file: str) -> WeaponSpec:
    """A ``.weapon`` file in world units: the keys the game scales by 0.625 at load are scaled here once
    (``data.units``, ES §1.5)."""
    from bloonsim.data import jsonc
    from bloonsim.data.units import scale_weapon_raw

    return weapon_from_raw(scale_weapon_raw(jsonc.load(Path(root) / WEAPON_DIR / folder / file)), folder, file)


def load_weapons(root: Path) -> dict[tuple[str, str], WeaponSpec]:
    """Every ``.weapon`` file under ``WeaponDefinitions/<folder>/`` (sorted). The game loads weapons by path
    on demand; its CacheList is incomplete (e.g. MonkeyBankIncome.weapon is missing), so the folders decide."""
    d = Path(root) / WEAPON_DIR
    out: dict[tuple[str, str], WeaponSpec] = {}
    for folder in sorted(p.name for p in d.iterdir() if p.is_dir()):
        for f in sorted(p.name for p in (d / folder).iterdir() if p.suffix == ".weapon"):
            out[(folder, f)] = load_weapon(root, folder, f)
    return out


def _strip_ext(name: str, ext: str) -> str:
    return name[:-len(ext)] if name.endswith(ext) else name


def _legal_combos(root: Path, sprite_def: str | None) -> frozenset[tuple[int, int]]:
    from bloonsim.data import jsonc

    if not sprite_def:
        return frozenset()
    p = Path(root) / SPRITE_UPGRADE_DIR / sprite_def
    if not p.is_file():
        return frozenset()
    levels = jsonc.load(p).get("UpgradeLevels", {}) or {}
    return frozenset((int(k[0]), int(k[1])) for k in levels if len(k) == 2 and k.isdigit())


def _pairs(v: Any, conv) -> tuple[tuple, tuple]:
    v = v or [[], []]
    a = tuple(conv(x) for x in (v[0] if len(v) > 0 else ()))
    b = tuple(conv(x) for x in (v[1] if len(v) > 1 else ()))
    return a, b


def parse_tower(root: Path, raw: Mapping[str, Any], file_name: str, raw_by_name: Mapping[str, Mapping[str, Any]],
                listed: bool) -> TowerDef:
    """``raw_by_name``: every loaded .tower raw (for the aircraft sprite fallback)."""
    name = str(raw.get("TypeName", _strip_ext(file_name, ".tower")))
    sprite = raw.get("SpriteUpgradeDefinition")
    aircraft = tuple(_strip_ext(str(a), ".tower") for a in (raw.get("AircraftList") or ()))
    if not sprite and aircraft and aircraft[0] in raw_by_name:
        # MonkeyAce / HeliPilot carry no sprite definition; their upgrades are aircraft upgrades and the combo
        # list is the aircraft's (AcePlane.json / HeliPilotAircraft.json).
        sprite = raw_by_name[aircraft[0]].get("SpriteUpgradeDefinition")
    dw = tuple(str(w) for w in (raw.get("DefaultWeapons") or ()))
    active = raw.get("ActiveWeaponSlots")
    fseq = raw.get("FiringSequence") or ()
    dur = raw.get("Duration")
    return TowerDef(
        type_name=name,
        base_cost=float(raw.get("BaseCost", 0) or 0),
        can_be_placed_on_land=bool(raw.get("CanBePlacedOnLand", False)),
        can_be_placed_in_water=bool(raw.get("CanBePlacedInWater", False)),
        can_be_placed_on_path=bool(raw.get("CanBePlacedOnPath", False)),
        can_be_placed_anywhere=bool(raw.get("CanBePlacedAnywhere", False)),
        can_be_overlapped=bool(raw.get("CanBeOverlapped", False)),
        use_radius_placement=bool(raw.get("UseRadiusPlacement", False)),
        placement_radius=float(raw.get("PlacementRadius", 0) or 0),
        placement_w=float(raw.get("PlacementW", 0) or 0),
        placement_h=float(raw.get("PlacementH", 0) or 0),
        can_target_camo=bool(raw.get("CanTargetCamo", False)),
        targeting_mode=str(raw.get("TargetingMode", "") or ""),
        available_target_modes=tuple(str(m) for m in (raw.get("AvailableTargetModes") or ())),
        default_weapons=dw,
        active_weapon_slots=tuple(bool(a) for a in active) if active is not None else tuple(True for _ in dw),
        fires_weapons_in_sequence=bool(raw.get("FiresWeaponsInSequence", False)),
        firing_sequence=tuple(tuple(int(i) for i in g) for g in fseq),
        placement_firing_sequence=tuple(int(i) for i in (raw.get("PlacementFiringSequence") or ())),
        aircraft_list=aircraft,
        duration=float(dur) if dur is not None else None,
        upgrade_names=_pairs(raw.get("Upgrades"), str),
        upgrade_prices=_pairs(raw.get("UpgradePrices"), float),
        legal_combos=_legal_combos(root, sprite),
        sprite_upgrade_definition=str(sprite) if sprite else None,
        raw=raw,
        listed=listed,
        weapon_folder=name,
    )


def load_towers(root: Path) -> dict[str, TowerDef]:
    """Every .tower listed in CacheList.json plus aircraft/sub-tower/power towers referenced by others.

    Implementation: the CacheList files first (CacheList order), then every other ``.tower`` file in the folder
    (sorted; power towers and the generic power agents are not in the CacheList). ``TestTower`` is loaded but
    is not a player tower (see :func:`player_towers`).
    """
    from bloonsim.data import jsonc

    d = Path(root) / TOWER_DIR
    listed = list(jsonc.load(d / "CacheList.json")["Files"])
    others = sorted(p.name for p in d.iterdir() if p.suffix == ".tower" and p.name not in listed)
    raws: dict[str, tuple[str, Mapping[str, Any], bool]] = {}
    for f in listed + others:
        if not (d / f).is_file():
            continue
        raw = jsonc.load(d / f)
        raws[str(raw.get("TypeName", _strip_ext(f, ".tower")))] = (f, raw, f in listed)
    by_name = {n: r for n, (_, r, _) in raws.items()}
    return {n: parse_tower(root, raw, f, by_name, lst) for n, (f, raw, lst) in raws.items()}


def _as_list(u: Mapping[str, Any], single: str, multi: str) -> tuple[Mapping[str, Any], ...]:
    out: list[Mapping[str, Any]] = []
    if isinstance(u.get(single), Mapping):
        out.append(u[single])
    for x in u.get(multi) or ():
        if isinstance(x, Mapping):
            out.append(x)
    return tuple(out)


def load_upgrades(root: Path, towers: Mapping[str, TowerDef]) -> dict[tuple[str, int, int], UpgradeDef]:
    """Key: (tower type, path 0/1, tier 1..4).

    Every tower with an ``UpgradeDefinitions/<TypeName>.upgrades`` file (the CacheList there is incomplete).
    Entries are matched to (path, tier) by ``Name`` against the tower's ``Upgrades`` table; an entry the table
    does not name is ignored, and a named upgrade without an entry is absent from the result.
    """
    from bloonsim.data import jsonc

    out: dict[tuple[str, int, int], UpgradeDef] = {}
    for name, t in towers.items():
        p = Path(root) / UPGRADE_DIR / f"{name}.upgrades"
        if not p.is_file():
            continue
        entries = [e for e in (jsonc.load(p).get("Upgrades") or ()) if isinstance(e, Mapping)]
        # CUpgradeFactory::Create @0x1000a9e5c: emplace by Name, then the entry's fields are assigned: the last
        # entry of a Name wins
        by_name: dict[str, Mapping[str, Any]] = {str(e.get("Name", "")): e for e in entries}
        for path in (0, 1):
            for tier, un in enumerate(t.upgrade_names[path], start=1):
                e = by_name.get(un)
                if e is None:
                    continue
                out[(name, path, tier)] = UpgradeDef(
                    tower=name, path=path, tier=tier, name=un,
                    is_aircraft_upgrade=bool(e.get("IsAircraftUpgrade", False)),
                    tower_upgrades=_as_list(e, "TowerUpgrade", "TowerUpgrades"),
                    weapon_upgrades=_as_list(e, "WeaponUpgrade", "WeaponUpgrades"),
                    raw=e,
                )
    return out


def player_towers(towers: Mapping[str, TowerDef], upgrades: Mapping[tuple[str, int, int], UpgradeDef]) -> tuple[str, ...]:
    """Towers a loadout can hold: listed in the tower CacheList, ``BaseCost > 0``, and with upgrades
    (22 in 6.24). Excludes sub-towers (sentries, aircraft: BaseCost 0), consumables and TestTower."""
    have_upg = {k[0] for k in upgrades}
    return tuple(n for n, t in towers.items()
                 if t.listed and t.base_cost > 0 and n in have_upg and t.type_name != "TestTower")
