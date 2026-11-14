"""WS2 test fixtures: a minimal stand-in for the WS1 data layer.  [WS2]

WS1 (``bloonsim.data``) is implemented in parallel. These helpers read the game JSON directly and build the real
WS1 dataclasses (``RulesInfo``, ``BloonDef``, ``RoundDef``, ``BloonSetDef``, ``MapSideDef``) so the WS2 engine can be
tested against the public WS1 types. Only what WS2 needs is filled in (no towers, powers or masks).

``MapSideDef.route_from`` is still ``NotImplemented`` in the skeleton; :func:`route_from` is a local version that
the WS2 conftest installs only while the real one raises ``NotImplementedError``.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
from pathlib import Path
from typing import Any

from bloonsim.constants import BLOON_TYPE_FLAGS, MOAB_CLASS_MIN_FLAG
from bloonsim.data.bloons import BloonDef
from bloonsim.data.gamedata import GameData
from bloonsim.data.maps import MapDef, MapSideDef, PathLink, PathNode, RouteDef
from bloonsim.data.rounds import RoundDef, WaveDef
from bloonsim.data.rules import RulesInfo
from bloonsim.data.sends import BloonSetDef

_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def lenient_loads(text: str) -> Any:
    """Strip ``//`` and ``/* */`` comments outside strings and trailing commas, then ``json.loads``."""
    out = []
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
    return json.loads(_TRAILING_COMMA.sub(r"\1", "".join(out)))


def load_json(path: Path) -> Any:
    return lenient_loads(path.read_text(encoding="utf-8-sig"))


def build_rules(root: Path, mode: str = "Assault", ruleset: str = "FreePowerups_BoostsOnly") -> RulesInfo:
    gm = root / "GameModeDefinitions"
    rs = load_json(gm / "RuleSets" / f"{ruleset}.ruleset")
    files = ["Default/Default.mode", "Difficulty/Medium.mode", f"Modes/{mode}.mode"]
    files += [f"Modes/{r}.mode" for r in rs.get("rules", [])]
    merged: dict[str, dict[str, Any]] = {"Setup": {}, "Rules": {}, "LobbyRules": {}}
    round_files: list[str] = []
    for f in files:
        data = load_json(gm / f)
        for sec in merged:
            for k, v in (data.get(sec) or {}).items():
                if sec == "Setup" and k == "RoundFiles":
                    round_files.extend(v)
                else:
                    merged[sec][k] = v
    kw: dict[str, Any] = {}
    for f in dataclasses.fields(RulesInfo):
        md = f.metadata
        if "section" not in md:
            continue
        if md["section"] == "Setup" and md["key"] == "RoundFiles":
            kw[f.name] = tuple(round_files)
            continue
        if md["key"] in merged[md["section"]]:
            v = merged[md["section"]][md["key"]]
            if isinstance(v, list):
                v = tuple(v)
            kw[f.name] = v
    return RulesInfo(**kw, mode=mode, ruleset=ruleset, files=tuple(files), raw=merged)


def build_bloons(root: Path) -> tuple[dict[str, BloonDef], tuple[str, ...]]:
    bd = root / "BloonDefinitions"
    defs: dict[str, BloonDef] = {}
    for name in BLOON_TYPE_FLAGS:
        if name == "TestBloon":
            continue
        raw = load_json(bd / f"{name}.bloon")
        scale = raw.get("Scale")
        defs[name] = BloonDef(
            name=name,
            initial_health=float(raw["InitialHealth"]),
            rbe=int(raw["RBE"]),
            children=tuple(c[:-6] if c.endswith(".bloon") else c for c in raw.get("ChildBloons", [])),
            base_speed=float(raw["BaseSpeed"]),
            speed_multiplier=float(raw.get("SpeedMultiplier", 1.0)),
            radius=float(raw.get("Radius", (scale if scale is not None else 1.0) * 13)),
            hit_addon=float(raw.get("HitAddon", 0.0)),
            damage_immunity=frozenset(raw.get("DamageImmunity", [])),
            status_immunity=frozenset(raw.get("StatusImmunity", [])),
            is_moab_class=BLOON_TYPE_FLAGS[name] >= MOAB_CLASS_MIN_FLAG,
            can_go_underground=bool(raw.get("CanGoUnderground", True)),
            rotate_to_path_direction=raw.get("RotateToPathDirection"),
            draw_layer=raw.get("DrawLayer"),
            scale=scale,
            raw=raw,
        )
    order = tuple(sorted(defs, key=lambda n: BLOON_TYPE_FLAGS[n]))
    return defs, order


def build_rounds(root: Path) -> tuple[RoundDef, ...]:
    raw = load_json(root / "GameModeDefinitions" / "Default" / "Default.rounds")
    out = []
    for i, r in enumerate(raw["Rounds"]):
        waves = tuple(WaveDef(bloon=w["Bloon"], count=int(w["Count"]), start_time_raw=float(w["StartTime"]),
                              duration_raw=float(w["Duration"]), is_camo=bool(w.get("IsCamo", False)),
                              is_regen=bool(w.get("IsRegen", False)), raw=w) for w in r.get("Waves", []))
        out.append(RoundDef(index=i, hint=r.get("Hint", ""), waves=waves))
    return tuple(out)


def build_sends(root: Path) -> tuple[BloonSetDef, ...]:
    sd = root / "BloonSetDefinitions"
    files = load_json(sd / "CacheList.json")["Files"]
    out = []
    for i, f in enumerate(files):
        raw = load_json(sd / f)
        out.append(BloonSetDef(name=raw["Type"], menu_index=i, bloon=raw["BloonType"], quantity=int(raw["Quantity"]),
                               interval=float(raw["Interval"]), cost=float(raw["Cost"]),
                               income_change=float(raw["IncomeChange"]), unlock_round_file=int(raw["UnlockRound"]),
                               raw=raw))
    return tuple(out)


def build_map_side(root: Path, name: str, side: str) -> MapSideDef:
    d = root / "LevelDefinitions" / name
    p = load_json(d / f"{name}_{side}.path")
    m = load_json(d / f"{name}_{side}.map")
    nodes = tuple(PathNode(points=tuple((float(x), float(y)) for x, y in nd["Points"]), flags=int(nd.get("Flags", 0)))
                  for nd in p["Nodes"])
    links = tuple(PathLink(start=int(lk["Start"]), end=int(lk["End"]), flags=int(lk.get("Flags", 0)))
                  for lk in p.get("Links", []))
    spawn_nodes = tuple(i for i, nd in enumerate(nodes) if nd.is_spawn)
    pattern = None
    for mod in m.get("Modifiers", []) or []:
        if mod.get("type") == "pattern" and mod.get("pattern"):
            pattern = tuple(tuple(int(v) for v in inner) for inner in mod["pattern"])
    return MapSideDef(map_name=name, side=side, nodes=nodes, links=links, bloon_send_path=int(m["BloonSendPath"]),
                      spawn_nodes=spawn_nodes, spawn_pattern=pattern, has_water=m.get("HasWater"), mask=None,  # type: ignore[arg-type]
                      raw_map=m)


def route_from(self: MapSideDef, node: int) -> RouteDef:
    """Local stand-in for WS1 ``MapSideDef.route_from``: follow links from ``node``."""
    out_link = {lk.start: lk for lk in self.links}
    route_nodes = [node]
    flags: list[int] = []
    seen = {node}
    while route_nodes[-1] in out_link:
        lk = out_link[route_nodes[-1]]
        if lk.end in seen:
            break
        route_nodes.append(lk.end)
        flags.append(lk.flags)
        seen.add(lk.end)
    pts: list[tuple[float, float]] = []
    for k in route_nodes:
        pts.extend(self.nodes[k].points)
    length = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    return RouteDef(nodes=tuple(route_nodes), link_flags=tuple(flags), points=tuple(pts), length=length)


class FixtureGameData(GameData):
    """``GameData`` with local ``map()`` / ``send()`` (WS1 versions may still be NotImplemented)."""

    def send(self, name: str) -> BloonSetDef:
        for s in self.sends:
            if s.name == name:
                return s
        raise KeyError(name)

    def map(self, name: str) -> MapDef:
        m = self._maps.get(name)
        if m is None:
            m = MapDef(name=name, display_name=name, has_water=False,
                       sides={s: build_map_side(self.root, name, s) for s in ("left", "right")})
            self._maps[name] = m
        return m


def build_game_data(root: Path) -> FixtureGameData:
    rules = build_rules(root)
    bloons, order = build_bloons(root)
    return FixtureGameData(root=root, fingerprint="ws2-fixture", rules=rules, bloons=bloons, bloon_order=order,
                           sends=build_sends(root), rounds=build_rounds(root), towers={}, upgrades={}, weapons={},
                           powers={}, map_list=())
