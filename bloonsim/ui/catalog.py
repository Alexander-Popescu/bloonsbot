"""Static display data for the UI: tower shop, upgrade panel, powers, send menu rows, map paths.  [WS6]

Everything the HUD shows that is not in the Observation (prices, names, icons, ranges) is static game data. It
comes from ``GameData`` (WS1) when that is available. Until WS1 lands, or when a ``GameData`` method is still a
stub, the catalog reads the same files directly with a lenient JSON reader. That fallback is display-only: the
match validates every action, so a display value can never change a result.

UI layout files that WS1 does not load are read here directly:
* ``ScreenDefinitions/TowerSelectionScreen/TowerIcons.json``: tower shop icon per tower / track power;
* ``ScreenDefinitions/BloonSpawningScreen/BloonSets.json``: the send menu's two rows ("Top", "Bottom").

pygame is never imported here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

#: Target modes the targeting box cycles through when a tower lists no ``AvailableTargetModes`` of its own.
#: UI convenience only (the match validates SetTargeting). Order = engine flag order (constants.TARGET_MODE_FLAGS).
DEFAULT_CYCLE_MODES: tuple[str, ...] = ("First", "Last", "Close", "Strong")


# --------------------------------------------------------------------------------------------------
# Lenient JSON (fallback until bloonsim.data.jsonc is implemented)
# --------------------------------------------------------------------------------------------------

_TRAILING_COMMA = re.compile(r",(\s*[\]}])")


def _strip_comments(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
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
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def loads_lenient(text: str) -> Any:
    try:
        from bloonsim.data import jsonc

        return jsonc.loads(text)
    except NotImplementedError:
        pass
    text = text.lstrip("﻿")
    try:
        return json.loads(text)
    except ValueError:
        pass
    cleaned = _TRAILING_COMMA.sub(r"\1", _strip_comments(text))
    return json.loads(cleaned)


def load_lenient(path: Path) -> Any:
    return loads_lenient(path.read_text(encoding="utf-8", errors="replace"))


# --------------------------------------------------------------------------------------------------
# Display records
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TowerInfo:
    type_name: str
    cost: float
    shop_icon: str | None  # hud frame (TowerIcons.json), "<icon>_greyed" when unaffordable
    avatar: str | None  # .tower "Icon"
    upgrade_names: tuple[tuple[str, ...], tuple[str, ...]]
    upgrade_prices: tuple[tuple[float, ...], tuple[float, ...]]
    upgrade_icons: tuple[tuple[str, ...], tuple[str, ...]]
    legal_combos: frozenset[tuple[int, int]]
    target_modes: tuple[str, ...]
    placement_radius: float
    use_radius: bool
    placement_w: float
    placement_h: float
    base_range: float | None


@dataclass(frozen=True, slots=True)
class PowerInfo:
    type_name: str
    hud_icon: str | None
    placement_mode: str  # InstantUse / Tower / TargetTower
    description: str
    placement_radius: float
    max_cooldown: float  # for the HUD cooldown fill only


@dataclass(frozen=True, slots=True)
class SendInfo:
    name: str
    bloon: str
    quantity: int


@dataclass(frozen=True, slots=True)
class PathData:
    nodes: tuple[tuple[tuple[float, float], ...], ...]
    node_flags: tuple[int, ...]
    links: tuple[tuple[int, int, int], ...]  # (start, end, flags)
    bloon_send_path: int


def _tuple2(v: Any, conv=lambda x: x) -> tuple[tuple, tuple]:
    rows = list(v or [])[:2]
    while len(rows) < 2:
        rows.append([])
    return tuple(tuple(conv(x) for x in (r or [])) for r in rows)  # type: ignore[return-value]


class UiCatalog:
    """Read-only display data; ``gd`` first, raw files second."""

    def __init__(self, json_root: Path | None, gd: "GameData | None" = None) -> None:
        self.json_root = Path(json_root) if json_root is not None else (Path(gd.root) if gd is not None else None)
        self.gd = gd
        self._towers: dict[str, TowerInfo | None] = {}
        self._powers: dict[str, PowerInfo | None] = {}
        self._sends: dict[str, SendInfo | None] = {}
        self._paths: dict[tuple[str, str], PathData | None] = {}
        self._raw: dict[str, Any] = {}
        self._ranges: dict[tuple[str, tuple[int, ...]], float | None] = {}

    # ---- raw files ----
    def raw(self, rel: str) -> Any:
        if rel in self._raw:
            return self._raw[rel]
        val = None
        if self.json_root is not None:
            p = self.json_root / rel
            if p.is_file():
                try:
                    val = load_lenient(p)
                except (ValueError, OSError):
                    val = None
        self._raw[rel] = val
        return val

    @property
    def available(self) -> bool:
        return self.json_root is not None and self.json_root.is_dir()

    # ---- towers ----
    def shop_icon(self, type_name: str) -> str | None:
        items = (self.raw("ScreenDefinitions/TowerSelectionScreen/TowerIcons.json") or {}).get("Items") or {}
        return items.get(type_name)

    def tower(self, type_name: str) -> TowerInfo | None:
        if type_name in self._towers:
            return self._towers[type_name]
        info = self._tower_from_gd(type_name) or self._tower_from_raw(type_name)
        self._towers[type_name] = info
        return info

    def _tower_from_gd(self, type_name: str) -> TowerInfo | None:
        gd = self.gd
        if gd is None:
            return None
        try:
            td = gd.towers[type_name]
        except (AttributeError, KeyError, TypeError, NotImplementedError):
            return None
        raw = dict(td.raw or {})
        return TowerInfo(
            type_name=type_name,
            cost=float(td.base_cost),
            shop_icon=self.shop_icon(type_name),
            avatar=raw.get("Icon"),
            upgrade_names=_tuple2(td.upgrade_names, str),
            upgrade_prices=_tuple2(td.upgrade_prices, float),
            upgrade_icons=_tuple2(raw.get("UpgradeIcons"), str),
            legal_combos=frozenset(td.legal_combos),
            target_modes=self._cycle_modes(td.available_target_modes),
            placement_radius=float(td.placement_radius),
            use_radius=bool(td.use_radius_placement),
            placement_w=float(td.placement_w),
            placement_h=float(td.placement_h),
            base_range=self._base_range_raw(type_name, list(td.default_weapons)),
        )

    def _tower_from_raw(self, type_name: str) -> TowerInfo | None:
        raw = self.raw(f"TowerDefinitions/{type_name}.tower")
        if not isinstance(raw, dict):
            return None
        combos: set[tuple[int, int]] = set()
        sud = raw.get("SpriteUpgradeDefinition")
        if sud:
            levels = (self.raw(f"TowerSpriteUpgradeDefinitions/{sud}") or {}).get("UpgradeLevels") or {}
            for k in levels:
                if len(k) == 2 and k.isdigit():
                    combos.add((int(k[0]), int(k[1])))
        if not combos:
            combos.add((0, 0))
        return TowerInfo(
            type_name=type_name,
            cost=float(raw.get("BaseCost", 0.0)),
            shop_icon=self.shop_icon(type_name),
            avatar=raw.get("Icon"),
            upgrade_names=_tuple2(raw.get("Upgrades"), str),
            upgrade_prices=_tuple2(raw.get("UpgradePrices"), float),
            upgrade_icons=_tuple2(raw.get("UpgradeIcons"), str),
            legal_combos=frozenset(combos),
            target_modes=self._cycle_modes(raw.get("AvailableTargetModes") or ()),
            placement_radius=float(raw.get("PlacementRadius", 0.0) or 0.0),
            use_radius=bool(raw.get("UseRadiusPlacement", True)),
            placement_w=float(raw.get("PlacementW", 0.0) or 0.0),
            placement_h=float(raw.get("PlacementH", 0.0) or 0.0),
            base_range=self._base_range_raw(type_name, list(raw.get("DefaultWeapons") or [])),
        )

    @staticmethod
    def _cycle_modes(extra: Any) -> tuple[str, ...]:
        modes = list(DEFAULT_CYCLE_MODES)
        for m in extra or ():
            if m not in modes:
                modes.append(str(m))
        return tuple(modes)

    def _base_range_raw(self, type_name: str, weapons: list[str]) -> float | None:
        for w in weapons:
            if not w:
                continue
            wr = self.raw(f"WeaponDefinitions/{type_name}/{w}")
            if isinstance(wr, dict) and "TargetRange" in wr:
                try:
                    from bloonsim.data.units import scaled

                    return float(scaled(float(wr["TargetRange"])))  # world units (ES §1.5)
                except (TypeError, ValueError):
                    return None
            return None
        return None

    def tower_range(self, type_name: str, p1: int, p2: int, seq: tuple[int, ...] | None = None) -> float | None:
        """Slot-0 TargetRange after upgrades (``gd.resolved``), else the base range."""
        if seq is None:
            seq = (0,) * p1 + (1,) * p2
        key = (type_name, tuple(seq))
        if key in self._ranges:
            return self._ranges[key]
        rng: float | None = None
        if self.gd is not None:
            try:
                rt = self.gd.resolved(type_name, tuple(seq))
                for w in rt.weapons:
                    if w is not None:
                        v = w.params.get("TargetRange")
                        rng = float(v) if v is not None else None
                        break
            except Exception:  # noqa: BLE001 - WS1 stub or unknown tower: fall back to the base range
                rng = None
        if rng is None:
            ti = self.tower(type_name)
            rng = ti.base_range if ti else None
        self._ranges[key] = rng
        return rng

    def next_upgrade(self, type_name: str, p1: int, p2: int, path: int) -> tuple[int, str, float, str | None] | None:
        """(tier, name, price, icon) of the next tier on ``path``, or None when maxed / illegal."""
        ti = self.tower(type_name)
        if ti is None:
            return None
        tier = (p1, p2)[path] + 1
        combo = (p1 + 1, p2) if path == 0 else (p1, p2 + 1)
        if tier > len(ti.upgrade_prices[path]) or combo not in ti.legal_combos:
            return None
        names, icons = ti.upgrade_names[path], ti.upgrade_icons[path]
        return (tier, names[tier - 1] if tier <= len(names) else f"Tier {tier}", ti.upgrade_prices[path][tier - 1],
                icons[tier - 1] if tier <= len(icons) else None)

    # ---- powers ----
    def power(self, type_name: str) -> PowerInfo | None:
        if type_name in self._powers:
            return self._powers[type_name]
        raw = self.raw(f"PowerDefinitions/{type_name}.power")
        info = None
        if isinstance(raw, dict):
            info = PowerInfo(type_name=type_name, hud_icon=raw.get("HudIcon"),
                             placement_mode=str(raw.get("PlacementMode", "InstantUse")),
                             description=str(raw.get("Description", "")),
                             placement_radius=float(raw.get("PlacementRadius", 0.0) or 0.0),
                             max_cooldown=float(raw.get("MaxCooldown", 0.0) or 0.0))
        self._powers[type_name] = info
        return info

    # ---- sends ----
    def send(self, name: str) -> SendInfo | None:
        if name in self._sends:
            return self._sends[name]
        info = None
        if self.gd is not None:
            try:
                bs = self.gd.send(name)
                info = SendInfo(name=name, bloon=bs.bloon, quantity=int(bs.quantity))
            except Exception:  # noqa: BLE001 - WS1 stub
                info = None
        if info is None:
            raw = self.raw(f"BloonSetDefinitions/{name}.bloonset")
            if isinstance(raw, dict):
                info = SendInfo(name=name, bloon=str(raw.get("BloonType", "")), quantity=int(raw.get("Quantity", 0)))
        self._sends[name] = info
        return info

    def send_rows(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        raw = self.raw("ScreenDefinitions/BloonSpawningScreen/BloonSets.json") or {}
        return tuple(raw.get("Top") or ()), tuple(raw.get("Bottom") or ())

    # ---- maps ----
    def map_names(self) -> tuple[str, ...]:
        if self.gd is not None:
            try:
                rows = self.gd.map_list
                if rows:
                    return tuple(r[0] for r in rows)
            except Exception:  # noqa: BLE001
                pass
        raw = self.raw("tracklist.json") or {}
        out: list[str] = []
        for row in raw.get("Tracks") or ():
            if isinstance(row, list) and len(row) > 1 and row[1] not in out:
                out.append(str(row[1]))
        return tuple(out)

    def map_display_name(self, name: str) -> str:
        raw = self.raw("tracklist.json") or {}
        for row in raw.get("Tracks") or ():
            if isinstance(row, list) and len(row) > 2 and row[1] == name:
                return str(row[2])
        return name

    def path(self, map_name: str, side: str) -> PathData | None:
        key = (map_name, side)
        if key in self._paths:
            return self._paths[key]
        raw = self.raw(f"LevelDefinitions/{map_name}/{map_name}_{side}.path")
        mraw = self.raw(f"LevelDefinitions/{map_name}/{map_name}_{side}.map") or {}
        pd = None
        if isinstance(raw, dict):
            nodes = tuple(tuple((float(p[0]), float(p[1])) for p in (n.get("Points") or ())) for n in raw.get("Nodes") or ())
            flags = tuple(int(n.get("Flags", 0)) for n in raw.get("Nodes") or ())
            links = tuple((int(l.get("Start", 0)), int(l.get("End", 0)), int(l.get("Flags", 0)))
                          for l in raw.get("Links") or () if isinstance(l, Mapping))
            pd = PathData(nodes=nodes, node_flags=flags, links=links,
                          bloon_send_path=int(mraw.get("BloonSendPath", 0) or 0))
        self._paths[key] = pd
        return pd

    def route_points(self, map_name: str, side: str, start_node: int) -> list[tuple[float, float]]:
        """Concatenated polyline from ``start_node`` following links (display / dev preview only)."""
        pd = self.path(map_name, side)
        if pd is None or not pd.nodes:
            return []
        start_node = max(0, min(start_node, len(pd.nodes) - 1))
        nxt = {}
        for s, e, _f in pd.links:
            nxt.setdefault(s, e)
        pts: list[tuple[float, float]] = []
        seen: list[int] = []
        node: int | None = start_node
        while node is not None and node not in seen and 0 <= node < len(pd.nodes):
            seen.append(node)
            pts.extend(pd.nodes[node])
            node = nxt.get(node)
        return pts

    def spawn_nodes(self, map_name: str, side: str) -> tuple[int, ...]:
        pd = self.path(map_name, side)
        if pd is None:
            return ()
        return tuple(i for i, f in enumerate(pd.node_flags) if f & 1) or (0,)

    # ---- placement preview ----
    def placement_ok(self, map_name: str, side: str, type_name: str, x: float, y: float,
                     towers: tuple[tuple[str, float, float], ...] = ()) -> bool | None:
        """Mask + overlap check for the placement preview, or None when the data layer cannot answer yet."""
        gd = self.gd
        if gd is None:
            return None
        try:
            from bloonsim.data.mask import Footprint, footprints_overlap, mask_allows

            def fp(td: Any) -> Footprint:
                return Footprint(in_water=td.can_be_placed_in_water, on_land=td.can_be_placed_on_land,
                                 on_path=td.can_be_placed_on_path, anywhere=td.can_be_placed_anywhere,
                                 can_be_overlapped=td.can_be_overlapped, use_radius=td.use_radius_placement,
                                 radius=td.placement_radius, w=td.placement_w, h=td.placement_h)

            side_def = gd.map(map_name).sides[side]
            new_fp = fp(gd.towers[type_name])
            if not mask_allows(side_def.mask, new_fp, x, y):
                return False
            for t, tx, ty in towers:
                if t in gd.towers and footprints_overlap(new_fp, (x, y), fp(gd.towers[t]), (tx, ty)):
                    return False
            return True
        except Exception:  # noqa: BLE001 - WS1 stub: unknown
            return None


def make_catalog(gd: "GameData | None" = None, json_root: Path | None = None) -> UiCatalog:
    """``gd.root`` when it is a real data directory, else the located ``game_data/Assets/JSON`` (a hand-built
    GameData, as in tests, has no files behind it)."""
    if json_root is None and gd is not None and (Path(gd.root) / "TowerDefinitions").is_dir():
        json_root = Path(gd.root)
    if json_root is None:
        from bloonsim.data.locate import try_find_game_data_root

        json_root = try_find_game_data_root()
    return UiCatalog(json_root, gd)
