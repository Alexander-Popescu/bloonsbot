"""Test fakes for WS3 until WS1 (data) and WS2 (bloons) land (WORK_BREAKDOWN §3).

* :class:`FakeGD`: the slice of ``GameData`` the engine reads (``bloons``, ``bloon_order``, ``towers``,
  ``weapons``, ``rules``, ``resolved()``, ``map()``), filled by hand or from real files.
* :func:`load_weapon_file` / :func:`load_tower_def` / :func:`mini_resolve`: a **test-only** reader of the real
  ``game_data`` JSON (lenient JSON, TaskSpec trees, and a small incremental upgrade applier). WS1 owns the real
  loader and resolver; these exist only so WS3's timing tests can use the real numbers before WS1 merges.
* :func:`add_bloon`: appends one row to a ``BloonTable`` (all columns), as WS2's ``append`` will.
* :class:`Sim`: a minimal tick driver: fake BLOONS (pop marked bloons, move, rebuild the grid) -> TASKS ->
  TOWERS -> CLEAN_TARGETS for slot 0. ``mark_damage`` and ``side_routes`` are monkeypatched by the fixture.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from bloonsim.constants import DT
from bloonsim.data.bloons import BloonDef
from bloonsim.data.rules import RulesInfo
from bloonsim.data.towers import TaskSpec, TowerDef, WeaponSpec
from bloonsim.data.upgrades import ResolvedTower
from bloonsim.engine.phases import StepContext
from bloonsim.engine.state import SideState
from bloonsim.f32 import f32
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.state import MatchState, PlayerState
from bloonsim.rng import RngStreams
from bloonsim.unknowns import UnknownsConfig

# ------------------------------------------------------------------------------------------------ bloons

#: (name, rbe, health, radius, hit_addon, immunities, moab)
_BLOONS = [
    ("Red", 1, 1, 7.0, 0.0, ("Juggernaut", "MOABMauler", "Foam"), False),
    ("Blue", 2, 1, 7.0, 0.0, ("Juggernaut", "MOABMauler", "Foam"), False),
    ("Green", 3, 1, 7.0, 0.0, ("Juggernaut", "MOABMauler", "Foam"), False),
    ("Yellow", 4, 1, 7.0, 0.0, ("Juggernaut", "MOABMauler", "Foam"), False),
    ("Pink", 5, 1, 7.0, 0.0, ("Juggernaut", "MOABMauler", "Foam"), False),
    ("Black", 11, 1, 5.0, 0.0, ("Explosive", "Juggernaut", "MOABMauler", "Foam"), False),
    ("White", 11, 1, 5.0, 0.0, ("Ice", "Juggernaut", "MOABMauler", "Foam"), False),
    ("Lead", 23, 1, 7.0, 0.0, ("Piercing", "Fire", "Juggernaut", "MOABMauler"), False),
    ("Zebra", 23, 1, 7.0, 0.0, ("Ice", "Explosive", "Juggernaut", "MOABMauler", "Foam"), False),
    ("Rainbow", 47, 1, 7.0, 0.0, ("Juggernaut", "MOABMauler", "Foam"), False),
    ("Ceramic", 104, 10, 8.0, 0.0, ("MOABMauler", "Foam"), False),
    ("MOAB", 616, 200, 25.0, 45.0, ("Juggernaut", "Foam"), True),
    ("BFB", 3164, 700, 35.0, 65.0, ("Juggernaut", "Foam"), True),
    ("ZOMG", 16656, 4000, 45.0, 65.0, ("Juggernaut", "Foam"), True),
]


def fake_bloons() -> tuple[dict[str, BloonDef], tuple[str, ...]]:
    defs = {}
    for name, rbe, hp, r, ha, imm, moab in _BLOONS:
        defs[name] = BloonDef(name=name, initial_health=float(hp), rbe=rbe, children=(), base_speed=70.0,
                              speed_multiplier=1.0, radius=r, hit_addon=ha, damage_immunity=frozenset(imm),
                              status_immunity=frozenset(), is_moab_class=moab, can_go_underground=not moab,
                              rotate_to_path_direction=None, draw_layer=None, scale=None)
    return defs, tuple(n for n, *_ in _BLOONS)


# ------------------------------------------------------------------------------------------------ lenient JSON


def _strip(text: str) -> str:
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\":
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def load_json(path: Path) -> Any:
    return json.loads(_strip(path.read_text(encoding="utf-8-sig")))


def parse_task(node: dict) -> TaskSpec:
    params = {k: v for k, v in node.items() if k not in ("Type", "Tasks")}
    return TaskSpec(type=node.get("Type", ""), params=params,
                    children=tuple(parse_task(c) for c in (node.get("Tasks") or ())))


def weapon_from_dict(raw: dict, file: str = "w.weapon", folder: str = "Fake") -> WeaponSpec:
    params = {k: v for k, v in raw.items() if k != "Tasks"}
    return WeaponSpec(file=file, folder=folder, params=params,
                      tasks=tuple(parse_task(t) for t in (raw.get("Tasks") or ())))


def load_weapon_file(root: Path, folder: str, file: str) -> WeaponSpec:
    return weapon_from_dict(load_json(root / "WeaponDefinitions" / folder / file), file, folder)


def tower_def_from_raw(raw: dict) -> TowerDef:
    return TowerDef(
        type_name=raw["TypeName"], base_cost=float(raw.get("BaseCost", 0)),
        can_be_placed_on_land=bool(raw.get("CanBePlacedOnLand", False)),
        can_be_placed_in_water=bool(raw.get("CanBePlacedInWater", False)),
        can_be_placed_on_path=bool(raw.get("CanBePlacedOnPath", False)),
        can_be_placed_anywhere=bool(raw.get("CanBePlacedAnywhere", False)),
        can_be_overlapped=bool(raw.get("CanBeOverlapped", False)),
        use_radius_placement=bool(raw.get("UseRadiusPlacement", False)),
        placement_radius=float(raw.get("PlacementRadius", 0) or 0), placement_w=float(raw.get("PlacementW", 0) or 0),
        placement_h=float(raw.get("PlacementH", 0) or 0), can_target_camo=bool(raw.get("CanTargetCamo", False)),
        targeting_mode=raw.get("TargetingMode", "First"),
        available_target_modes=tuple(raw.get("AvailableTargetModes", ())),
        default_weapons=tuple(raw.get("DefaultWeapons", ())),
        active_weapon_slots=tuple(raw.get("ActiveWeaponSlots", ())),
        fires_weapons_in_sequence=bool(raw.get("FiresWeaponsInSequence", False)),
        firing_sequence=tuple(tuple(g) for g in raw.get("FiringSequence", ())),
        placement_firing_sequence=tuple(raw.get("PlacementFiringSequence", ())),
        aircraft_list=tuple(raw.get("AircraftList", ())), duration=raw.get("Duration"),
        upgrade_names=(tuple(), tuple()), upgrade_prices=(tuple(), tuple()), legal_combos=frozenset(),
        sprite_upgrade_definition=raw.get("SpriteUpgradeDefinition"), raw=raw)


def load_tower_def(root: Path, name: str) -> TowerDef:
    return tower_def_from_raw(load_json(root / "TowerDefinitions" / f"{name}.tower"))


# ------------------------------------------------------------------------------------------------ mini resolver


def _adjust(dst: dict, delta: dict) -> None:
    for k, v in delta.items():
        if k == "RequiresMinUpgradeCounters":
            continue
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _adjust(dst[k], v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(dst.get(k), (int, float)):
            dst[k] = dst[k] + v
        elif isinstance(v, list) and isinstance(dst.get(k), list):
            dst[k] = dst[k] + v
        elif k != "Type":
            dst.setdefault(k, v)


def _replace(dst: dict, new: dict) -> None:
    for k, v in new.items():
        if k == "RequiresMinUpgradeCounters":
            continue
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _replace(dst[k], v)
        else:
            dst[k] = v


def _select_by_type(root: dict, t: str) -> list[dict]:
    level = list(root.get("Tasks") or [])
    while level:
        hits = [n for n in level if n.get("Type") == t]
        if hits:
            return hits
        level = [c for n in level for c in (n.get("Tasks") or [])]
    return []


def mini_resolve(root: Path, tower: str, seq: tuple[int, ...], aircraft: str | None = None) -> ResolvedTower:
    """Test-only incremental resolver (TowerUpgrade Weapons/Replace, WeaponUpgrade Adjust/Replace/TaskUpgrade)."""
    traw = load_json(root / "TowerDefinitions" / f"{tower}.tower")
    ups = load_json(root / "UpgradeDefinitions" / f"{tower}.upgrades")["Upgrades"] if seq else []
    fields = dict(traw)
    weapons: list[dict | None] = [
        (load_json(root / "WeaponDefinitions" / tower / w) if w else None) for w in traw.get("DefaultWeapons", [])]
    files = list(traw.get("DefaultWeapons", []))
    active = list(traw.get("ActiveWeaponSlots", []))
    tiers = [0, 0]
    swapped: tuple[int, ...] = ()
    for path in seq:
        tiers[path] += 1
        up = ups[path * 4 + tiers[path] - 1]
        swapped = ()
        if up.get("IsAircraftUpgrade"):
            continue
        tus = up.get("TowerUpgrades") or ([up["TowerUpgrade"]] if "TowerUpgrade" in up else [])
        for tu in tus:
            for s, f in (tu.get("Weapons") or {}).items():
                s = int(s)
                while len(weapons) <= s:
                    weapons.append(None)
                    files.append("")
                weapons[s] = load_json(root / "WeaponDefinitions" / tower / f) if f else None
                files[s] = f
                swapped += (s,)
            _replace(fields, tu.get("Replace") or {})
            if "EnableSlot" in tu:
                s = int(tu["EnableSlot"])
                while len(active) <= s:
                    active.append(True)
                active[s] = True
        wus = up.get("WeaponUpgrades") or ([up["WeaponUpgrade"]] if "WeaponUpgrade" in up else [])
        for wu in wus:
            slots = wu.get("SlotIndices") or ([wu["SlotIndex"]] if "SlotIndex" in wu else [0])
            for s in slots:
                if s >= len(weapons) or weapons[s] is None:
                    continue
                w = weapons[s]
                _adjust(w, wu.get("Adjust") or {})
                _replace(w, wu.get("Replace") or {})
                sel: list[dict] = []
                for op in wu.get("TaskUpgrade") or []:
                    o = op.get("Operation")
                    req = op.get("RequiresMinUpgradeCounters")
                    if req and (tiers[0] < req[0] or tiers[1] < req[1]):
                        continue
                    body = {k: v for k, v in op.items() if k not in ("Operation",)}
                    if o == "SelectByType":
                        sel = _select_by_type(w, op["Type"])
                    elif o == "SelectByLocation":
                        node: Any = w
                        for i in op["Location"]:
                            node = (node.get("Tasks") or [])[i]
                        sel = [node]
                    elif o == "Adjust":
                        for n in sel:
                            _adjust(n, body)
                    elif o == "Replace":
                        for n in sel:
                            _replace(n, body)
    wspecs = tuple(weapon_from_dict(w, files[i], tower) if w is not None else None for i, w in enumerate(weapons))
    ac = None
    if aircraft:
        ac = mini_resolve(root, aircraft, ())
    return ResolvedTower(key=(tower, tuple(seq)), tiers=(tiers[0], tiers[1]), tower_fields=fields,
                         weapons=wspecs, active_slots=tuple(active[i] if i < len(active) else True
                                                            for i in range(len(wspecs))),
                         swapped_slots_last=swapped, aircraft=ac, combo_cost=0.0)


def resolved(type_name: str, seq: tuple[int, ...], weapons: list[WeaponSpec | None], *,
             tower_fields: dict | None = None, active: tuple[bool, ...] | None = None,
             swapped: tuple[int, ...] = (), aircraft: ResolvedTower | None = None) -> ResolvedTower:
    return ResolvedTower(key=(type_name, seq), tiers=(seq.count(0), seq.count(1)),
                         tower_fields=dict(tower_fields or {}), weapons=tuple(weapons),
                         active_slots=active if active is not None else tuple(True for _ in weapons),
                         swapped_slots_last=swapped, aircraft=aircraft, combo_cost=0.0)


# ------------------------------------------------------------------------------------------------ fake GameData


class FakeGD:
    _n = 0

    def __init__(self) -> None:
        FakeGD._n += 1
        self.fingerprint = f"fake-{FakeGD._n}"
        self.rules = RulesInfo(sell_price_modifier=0.8)
        self.bloons, self.bloon_order = fake_bloons()
        self.towers: dict[str, TowerDef] = {}
        self.weapons: dict[tuple[str, str], WeaponSpec] = {}
        self.table: dict[tuple[str, tuple[int, ...]], ResolvedTower] = {}
        self.maps: dict[str, Any] = {}

    def add_tower(self, raw: dict, by_seq: dict[tuple[int, ...], ResolvedTower]) -> None:
        raw = dict(raw)
        raw.setdefault("UseRadiusPlacement", True)
        raw.setdefault("PlacementRadius", 8.0)
        raw.setdefault("CanBePlacedOnLand", True)
        self.towers[raw["TypeName"]] = tower_def_from_raw(raw)
        for seq, rt in by_seq.items():
            self.table[(raw["TypeName"], seq)] = rt

    def resolved(self, tower: str, seq: tuple[int, ...] = (), policy: Any = None) -> ResolvedTower:
        return self.table[(tower, tuple(seq))]

    def map(self, name: str) -> Any:
        if name not in self.maps:
            raise NotImplementedError("fake map")
        return self.maps[name]


_ORDER = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic",
          "MOAB", "BFB", "ZOMG")


def real_bloons(root: Path) -> dict[str, BloonDef]:
    out = {}
    for n in _ORDER:
        r = load_json(root / "BloonDefinitions" / f"{n}.bloon")
        out[n] = BloonDef(name=n, initial_health=float(r.get("InitialHealth", 1)), rbe=int(r.get("RBE", 1)),
                          children=tuple(c.replace(".bloon", "") for c in r.get("ChildBloons", ())),
                          base_speed=float(r.get("BaseSpeed", 0)), speed_multiplier=float(r.get("SpeedMultiplier", 1)),
                          radius=float(r.get("Radius", float(r.get("Scale", 1.0)) * 13.0)),
                          hit_addon=float(r.get("HitAddon", 0.0)),
                          damage_immunity=frozenset(r.get("DamageImmunity", ())),
                          status_immunity=frozenset(r.get("StatusImmunity", ())),
                          is_moab_class=n in ("MOAB", "BFB", "ZOMG"), can_go_underground=r.get("CanGoUnderground", True),
                          rotate_to_path_direction=r.get("RotateToPathDirection"), draw_layer=r.get("DrawLayer"),
                          scale=r.get("Scale"), raw=r)
    return out


class _LazyWeapons(dict):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    def __missing__(self, key: tuple[str, str]) -> WeaponSpec:
        w = load_weapon_file(self.root, key[0], key[1])
        self[key] = w
        return w


class _LazyTowers(dict):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    def __missing__(self, key: str) -> TowerDef:
        p = self.root / "TowerDefinitions" / f"{key}.tower"
        if not p.exists():
            raise KeyError(key)
        t = load_tower_def(self.root, key)
        self[key] = t
        return t

    def get(self, key, default=None):  # noqa: ANN001
        try:
            return self[key]
        except KeyError:
            return default


def fake_track_map(track_x: int = 120, half_width: int = 8) -> Any:
    """A 240x320 mask whose only PATH pixels are a vertical strip around ``track_x`` (the test track)."""
    from bloonsim.constants import MASK_PATH
    from bloonsim.data.mask import Mask

    px = np.zeros((320, 240), dtype=np.uint8)
    px[:, track_x - half_width:track_x + half_width + 1] = MASK_PATH
    side = SimpleNamespace(mask=Mask(width=240, height=320, px=px))
    return SimpleNamespace(sides={"left": side, "right": side})


class RealGD(FakeGD):
    """FakeGD backed by the real game files through the test-only loader and :func:`mini_resolve`."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self.bloons = real_bloons(root)
        self.bloon_order = _ORDER
        self.towers = _LazyTowers(root)
        self.weapons = _LazyWeapons(root)
        self.maps["fake"] = fake_track_map()

    def resolved(self, tower: str, seq: tuple[int, ...] = (), policy: Any = None) -> ResolvedTower:
        key = (tower, tuple(seq))
        rt = self.table.get(key)
        if rt is None:
            ac = self.towers[tower].raw.get("AircraftList") or []
            rt = mini_resolve(self.root, tower, tuple(seq), aircraft=ac[0].replace(".tower", "") if ac else None)
            self.table[key] = rt
        return rt


def simple_tower(gd: FakeGD, name: str, weapon: dict | WeaponSpec, *, camo: bool = False,
                 mode: str = "First", extra_weapons: list | None = None, fields: dict | None = None,
                 active: tuple[bool, ...] | None = None) -> None:
    w = weapon if isinstance(weapon, WeaponSpec) else weapon_from_dict(weapon)
    ws = [w] + [(x if isinstance(x, WeaponSpec) or x is None else weapon_from_dict(x)) for x in (extra_weapons or [])]
    tf = {"TypeName": name, "CanTargetCamo": camo, "TargetingMode": mode}
    tf.update(fields or {})
    gd.add_tower(tf, {(): resolved(name, (), ws, tower_fields=tf, active=active)})


# ------------------------------------------------------------------------------------------------ bloon table


def add_bloon(side: SideState, gd: Any, type_name: str, x: float, y: float, *, distance: float = 0.0,
              route: int = 0, camo: bool = False, health: float | None = None, bid: int | None = None,
              ms: MatchState | None = None) -> int:
    b = side.bloons
    tidx = list(gd.bloon_order).index(type_name)
    if bid is None:
        bid = ms.ids.new() if ms is not None else (int(b.id[b.n - 1]) + 1 if b.n else 1)
    hp = gd.bloons[type_name].initial_health if health is None else health
    cols = dict(id=bid, alive=True, popped=False, type_idx=tidx, spawned_type_idx=tidx, health=hp, max_health=hp,
                route=route, distance=distance, x=x, y=y, camo=camo, regrow=False, regrow_timer=0.0, sent=False,
                natural=True, underground=False, spawn_round=1)
    for k, v in cols.items():
        arr = getattr(b, k)
        setattr(b, k, np.append(arr, np.array([v], dtype=arr.dtype)))
    b.n += 1
    return bid


def fake_mark_damage(side: SideState, row: int, new_health: float) -> None:
    side.bloons.health[row] = np.float32(new_health)
    if new_health <= 0.0:
        side.bloons.popped[row] = True


# ------------------------------------------------------------------------------------------------ match + driver


def make_state(unknowns: UnknownsConfig | None = None, seed: int = 3, hand_aim: str = "auto") -> MatchState:
    lo = Loadout(("DartMonkey",))
    cfg = MatchConfig(map_name="fake", loadouts=(lo, lo), seed=seed, unknowns=unknowns or UnknownsConfig(),
                      hand_aim=hand_aim)
    players = [PlayerState(index=i, loadout=lo, cash=650.0, income=250.0, lives=150) for i in (0, 1)]
    sides = [SideState(index=i, map_name="fake", map_side=s) for i, s in ((0, "left"), (1, "right"))]
    for s in sides:
        s.round.active = True
        s.round.round = 1
    return MatchState(config=cfg, players=players, sides=sides, rng=RngStreams(seed=seed))


class Sim:
    """Tick driver for slot 0: fake BLOONS -> TASKS -> TOWERS -> CLEAN_TARGETS."""

    def __init__(self, gd: Any, ms: MatchState | None = None) -> None:
        self.gd = gd
        self.ms = ms or make_state()
        self.side = self.ms.sides[0]
        self.velocity: dict[int, tuple[float, float]] = {}
        self.popped_at: dict[int, int] = {}
        self.hooks_before_towers: list[Any] = []

    def ctx(self, slot: int | None = 0) -> StepContext:
        return StepContext(ms=self.ms, gd=self.gd, tick=self.ms.tick, slot=slot)

    def step(self, n: int = 1) -> None:
        from bloonsim.engine import targeting, tasks, towers

        for _ in range(n):
            self.ms.tick += 1
            ctx = self.ctx()
            side = self.side
            b = side.bloons
            for r in range(b.n):
                if not b.alive[r]:
                    continue
                if b.popped[r]:  # resolve last tick's pop (after moving once more)
                    self._move(r)
                    b.alive[r] = False
                    self.popped_at[int(b.id[r])] = self.ms.tick
                    continue
                self._move(r)
            targeting.build_grid(side, self.gd, ctx)
            tasks.process_live_tasks(self.ms, self.gd, ctx)
            for h in self.hooks_before_towers:
                h(self, ctx)
            towers.process_towers(self.ms, self.gd, ctx)
            tasks.clean_targets(self.ms, self.gd, ctx)

    def _move(self, r: int) -> None:
        b = self.side.bloons
        v = self.velocity.get(int(b.id[r]))
        if v:
            b.x[r] = f32(b.x[r] + f32(v[0] * DT))
            b.y[r] = f32(b.y[r] + f32(v[1] * DT))
            b.distance[r] = f32(b.distance[r] + f32(float(np.hypot(*v)) * DT))

    def projectiles(self) -> list[Any]:
        return [t for t in self.side.tasks.values() if t.kind == "projectile"]


def fake_routes(length: float = 1000.0) -> dict[int, Any]:
    # [WS9] a real RuntimeRoute: a straight horizontal track at y = 100 (MoveToPath and RandomFire read it)
    from bloonsim.engine.paths import RuntimeRoute

    def one() -> Any:
        return RuntimeRoute(xs=np.array([0.0, length], dtype=np.float32), ys=np.array([100.0, 100.0], dtype=np.float32),
                            cum=np.array([0.0, length], dtype=np.float32), length=float(length))

    return {i: one() for i in (0, 1)}
