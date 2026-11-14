"""Fakes and fixtures for the WS4 tests.  [WS4]

WS1 (data), WS2 (bloons), WS3 (towers/weapons) and WS5 (economy/network) are developed in parallel, so these
tests build what they need here:
* :class:`FakeGD` reads the real game files (read-only) with a small lenient JSON loader and exposes the parts of
  the ``GameData`` interface WS4 uses (``rules``, ``powers``, ``weapons``, ``towers``, ``bloons``, ``bloon_order``,
  ``resolved``, ``map``). Upgrade resolution is hand-built per test where needed.
* Bloon rows are written straight into ``BloonTable`` arrays.
* :func:`weapon_step` is a minimal reference of the ES §6.1 weapon state machine, used to check the modifier
  stack's effect on tick intervals (WS3 owns the real one).
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from bloonsim.constants import BLOON_TYPE_FLAGS, DT, MOAB_CLASS_MIN_FLAG
from bloonsim.data.powers import PowerDef
from bloonsim.data.rules import RulesInfo
from bloonsim.data.towers import TaskSpec, WeaponSpec
from bloonsim.engine.phases import StepContext
from bloonsim.engine.state import SideState
from bloonsim.engine.towers import TowerState, WeaponPhase, WeaponState
from bloonsim.f32 import f32
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.state import MatchState, NetMessage, PlayerState
from bloonsim.rng import RngStreams
from bloonsim.unknowns import UnknownsConfig

REPO = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------------------------------------------------------
# Lenient JSON
# ------------------------------------------------------------------------------------------------------------------

def _strip(text: str) -> str:
    out: list[str] = []
    i, n, ins = 0, len(text), False
    while i < n:
        c = text[i]
        if ins:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                ins = False
            i += 1
            continue
        if c == '"':
            ins = True
            out.append(c)
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i)
            i = n if j < 0 else j + 2
            continue
        out.append(c)
        i += 1
    return re.sub(r",\s*([}\]])", r"\1", "".join(out))


def jload(path: Path) -> Any:
    return json.loads(_strip(path.read_text(encoding="utf-8-sig")))


def task_from(node: dict) -> TaskSpec:
    return TaskSpec(type=node.get("Type", ""), params={k: v for k, v in node.items() if k not in ("Type", "Tasks")},
                    children=tuple(task_from(c) for c in node.get("Tasks", []) if isinstance(c, dict)))


# ------------------------------------------------------------------------------------------------------------------
# Fake GameData
# ------------------------------------------------------------------------------------------------------------------

_RULE_STACK = ("Default/Default.mode", "Difficulty/Medium.mode", "Modes/Assault.mode", "Modes/FreePowerups.mode",
               "Modes/BoostsOnly.mode")


def compose_rules(root: Path, **override: Any) -> RulesInfo:
    merged: dict[str, dict[str, Any]] = {"Setup": {}, "Rules": {}, "LobbyRules": {}}
    for rel in _RULE_STACK:
        d = jload(root / "GameModeDefinitions" / rel)
        for sec in merged:
            merged[sec].update(d.get(sec, {}) or {})
    kw: dict[str, Any] = {}
    for f in dataclasses.fields(RulesInfo):
        md = f.metadata
        if "section" not in md:
            continue
        v = merged[md["section"]].get(md["key"])
        if v is None:
            continue
        if isinstance(v, list):
            v = tuple(v)
        kw[f.name] = v
    kw.update(override)
    return RulesInfo(**kw)


class _LazyWeapons(dict):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    def get(self, key, default=None):  # noqa: ANN001
        if key not in self:
            folder, file = key
            p = self.root / "WeaponDefinitions" / folder / file
            if not p.is_file():
                return default
            d = jload(p)
            self[key] = WeaponSpec(file=file, folder=folder,
                                   params={k: v for k, v in d.items() if k != "Tasks"},
                                   tasks=tuple(task_from(t) for t in d.get("Tasks", [])))
        return dict.get(self, key, default)

    def __getitem__(self, key):  # noqa: ANN001
        w = self.get(key)
        if w is None:
            raise KeyError(key)
        return w


class _LazyTowers(dict):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    def get(self, key, default=None):  # noqa: ANN001
        if key not in self:
            p = self.root / "TowerDefinitions" / f"{key}.tower"
            if not p.is_file():
                return default
            d = jload(p)
            self[key] = SimpleNamespace(
                type_name=key, base_cost=float(d.get("BaseCost", 0)), raw=d,
                can_be_placed_in_water=bool(d.get("CanBePlacedInWater", False)),
                can_be_placed_on_land=bool(d.get("CanBePlacedOnLand", False)),
                can_be_placed_on_path=bool(d.get("CanBePlacedOnPath", False)),
                can_be_placed_anywhere=bool(d.get("CanBePlacedAnywhere", False)),
                can_be_overlapped=bool(d.get("CanBeOverlapped", False)),
                use_radius_placement=bool(d.get("UseRadiusPlacement", False)),
                placement_radius=float(d.get("PlacementRadius", 0) or 0),
                placement_w=float(d.get("PlacementW", 0) or 0), placement_h=float(d.get("PlacementH", 0) or 0),
                default_weapons=tuple(d.get("DefaultWeapons", [])), duration=d.get("Duration"),
            )
        return dict.get(self, key, default)

    def __getitem__(self, key):  # noqa: ANN001
        t = self.get(key)
        if t is None:
            raise KeyError(key)
        return t


def _power_from(root: Path, name: str) -> PowerDef:
    d = jload(root / "PowerDefinitions" / f"{name}.power")
    pp = d.get("PlacementPosition")
    return PowerDef(type_name=d["TypeName"], category=d.get("Category", ""), count=int(d.get("Count", 0)),
                    max_cooldown=float(d.get("MaxCooldown", 0)), min_cooldown=float(d.get("MinCooldown", 0)),
                    placement_mode=d.get("PlacementMode", "InstantUse"),
                    targeting_side=d.get("TargetingSide", "Self"), tower_type=d.get("TowerType"),
                    weapon=d.get("Weapon"), has_initial_cooldown=bool(d.get("HasInitialCooldown", True)),
                    placement_position=tuple(pp) if pp else None, requires_unlocked=d.get("RequiresUnlocked"),
                    raw=d)


_BLOON_ORDER = tuple(n for n in BLOON_TYPE_FLAGS if n != "TestBloon")


def _bloon_from(root: Path, name: str) -> SimpleNamespace:
    d = jload(root / "BloonDefinitions" / f"{name}.bloon")
    return SimpleNamespace(name=name, initial_health=float(d.get("InitialHealth", 1)), rbe=int(d.get("RBE", 1)),
                           children=tuple(c.removesuffix(".bloon") for c in d.get("ChildBloons", [])),
                           status_immunity=frozenset(d.get("StatusImmunity", [])),
                           damage_immunity=frozenset(d.get("DamageImmunity", [])),
                           is_moab_class=BLOON_TYPE_FLAGS[name] >= MOAB_CLASS_MIN_FLAG, raw=d)


def load_decode_mask_tool():
    spec = importlib.util.spec_from_file_location("decode_mask_tool", REPO / "tools" / "decode_mask.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class FakeGD:
    """The subset of ``GameData`` that WS4 reads, built from the real files."""

    def __init__(self, root: Path, **rules_override: Any) -> None:
        self.root = root
        self.rules = compose_rules(root, **rules_override)
        names = [p.stem for p in sorted((root / "PowerDefinitions").glob("*.power"))]
        self.powers = {n: _power_from(root, n) for n in names}
        self.weapons = _LazyWeapons(root)
        self.towers = _LazyTowers(root)
        self.bloon_order = _BLOON_ORDER
        self.bloons = {n: _bloon_from(root, n) for n in _BLOON_ORDER}
        self.resolved_table: dict[tuple[str, tuple[int, ...]], Any] = {}
        self._maps: dict[str, Any] = {}

    def weapon(self, folder: str, file: str) -> WeaponSpec:
        return self.weapons[(folder, file)]

    def resolved(self, tower: str, seq: tuple[int, ...] = (), policy: Any = None) -> Any:
        key = (tower, tuple(seq))
        if key in self.resolved_table:
            return self.resolved_table[key]
        if seq:
            raise KeyError(f"no fake resolution for {key}")
        td = self.towers[tower]
        ws = tuple(self.weapons.get((tower, f)) if f else None for f in td.default_weapons)
        return SimpleNamespace(key=key, weapons=ws, aircraft=None, tower_fields=td.raw)

    def map(self, name: str) -> Any:
        if name not in self._maps:
            tool = load_decode_mask_tool()
            sides = {}
            for side in ("left", "right"):
                m = tool.decode(str(self.root / "LevelDefinitions" / name / f"{name}_{side}.mask"))
                sides[side] = SimpleNamespace(mask=m)
            self._maps[name] = SimpleNamespace(name=name, sides=sides)
        return self._maps[name]


def patch_mask_allows(monkeypatch) -> None:  # noqa: ANN001
    """``bloonsim.data.mask.mask_allows`` (WS1) -> the verified reference in tools/decode_mask.py."""
    import bloonsim.data.mask as mask_mod

    tool = load_decode_mask_tool()

    def mask_allows(mask, fp, x, y, bounds=(0.0, 240.0, 0.0, 320.0)):  # noqa: ANN001
        t = {"in_water": fp.in_water, "on_land": fp.on_land, "on_path": fp.on_path, "anywhere": fp.anywhere,
             "can_be_overlapped": fp.can_be_overlapped, "use_radius": fp.use_radius, "radius": fp.radius,
             "w": fp.w, "h": fp.h}
        return tool.mask_allows(mask, t, x, y, bounds)

    monkeypatch.setattr(mask_mod, "mask_allows", mask_allows)


# ------------------------------------------------------------------------------------------------------------------
# Match state, contexts, economy / network fakes
# ------------------------------------------------------------------------------------------------------------------

def make_state(gd: FakeGD | None = None, *, unknowns: UnknownsConfig | None = None, map_name: str = "park",
               powers: tuple[str, ...] = ()) -> MatchState:
    from bloonsim.match import powers as mp

    lo = Loadout(("DartMonkey", "BananaFarm", "MonkeyVillage"))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=1, unknowns=unknowns or UnknownsConfig())
    players = []
    for i in (0, 1):
        trackers = mp.init_trackers(gd, mp.effective_powers(gd, lo)) if gd is not None and not powers else []
        if powers and gd is not None:
            trackers = mp.init_trackers(gd, powers)
        players.append(PlayerState(index=i, loadout=lo, cash=650.0, income=250.0, lives=150, powers=trackers))
    sides = [SideState(index=i, map_name=map_name, map_side=s) for i, s in ((0, "left"), (1, "right"))]
    return MatchState(config=cfg, players=players, sides=sides, rng=RngStreams(seed=1))


def ctx_for(ms: MatchState, gd: Any, tick: int | None = None, slot: int | None = 0) -> StepContext:
    return StepContext(ms=ms, gd=gd, tick=ms.tick if tick is None else tick, slot=slot)


def patch_economy(monkeypatch) -> None:  # noqa: ANN001
    """Minimal WS5 economy: float64 cash/income."""
    import bloonsim.match.economy as eco

    def add_cash(ms, ctx, player, amount, source):  # noqa: ANN001
        ms.players[player].cash += float(amount)
        ms.players[player].stats.setdefault("cash_sources", []).append((source.value, float(amount)))
        return float(amount)

    def spend(ms, ctx, player, amount):  # noqa: ANN001
        if amount > ms.players[player].cash:
            return False
        ms.players[player].cash -= float(amount)
        return True

    def update_income(ms, gd, ctx, player, delta):  # noqa: ANN001
        ms.players[player].income += float(delta)

    monkeypatch.setattr(eco, "add_cash", add_cash)
    monkeypatch.setattr(eco, "spend", spend)
    monkeypatch.setattr(eco, "update_income", update_income)


def patch_network(monkeypatch) -> None:  # noqa: ANN001
    """Minimal WS5 network: ``post`` queues a NetMessage ``network_latency_s`` later (ARCHITECTURE §5)."""
    import bloonsim.match.network as net

    def post(ms, ctx, sender, kind, payload):  # noqa: ANN001
        lat = ms.config.unknowns.network_latency_s
        ms.network.append(NetMessage(deliver_at=ms.time + lat, seq=ms.net_seq, sender=sender, kind=kind,
                                     payload=dict(payload)))
        ms.net_seq += 1

    monkeypatch.setattr(net, "post", post)


def advance_clock(ms: MatchState, ticks: int = 1) -> None:
    for p in ms.players:
        for _ in range(ticks):
            p.game_time += DT
    ms.tick += ticks


# ------------------------------------------------------------------------------------------------------------------
# Towers and bloons
# ------------------------------------------------------------------------------------------------------------------

def add_tower(side: SideState, tid: int, type_name: str, x: float, y: float, *, owner: int | None = None,
              seq: tuple[int, ...] = (), slots: int = 1, kind: str = "tower") -> TowerState:
    t = TowerState(id=tid, type_name=type_name, x=f32(x), y=f32(y), upgrade_seq=seq, kind=kind,
                   owner=side.index if owner is None else owner,
                   weapons=[WeaponState(slot=i) for i in range(slots)])
    side.towers[tid] = t
    return t


def put_bloons(side: SideState, gd: FakeGD, rows: list[tuple[int, str]], *, sent: bool = False,
               health: list[float] | None = None) -> None:
    """Write bloon rows (id, type) straight into the BloonTable arrays (WS2's ``append`` is not available)."""
    b = side.bloons
    n = len(rows)
    b.n = n
    b.id = np.array([r[0] for r in rows], dtype=np.int64)
    b.alive = np.ones(n, dtype=np.bool_)
    b.popped = np.zeros(n, dtype=np.bool_)
    idx = [gd.bloon_order.index(r[1]) for r in rows]
    b.type_idx = np.array(idx, dtype=np.int64)
    b.spawned_type_idx = np.array(idx, dtype=np.int64)
    hp = health if health is not None else [gd.bloons[r[1]].initial_health for r in rows]
    b.health = np.array(hp, dtype=np.float32)
    b.max_health = np.array(hp, dtype=np.float32)
    b.route = np.zeros(n, dtype=np.int64)
    b.distance = np.zeros(n, dtype=np.float32)
    b.x = np.zeros(n, dtype=np.float32)
    b.y = np.zeros(n, dtype=np.float32)
    b.camo = np.zeros(n, dtype=np.bool_)
    b.regrow = np.zeros(n, dtype=np.bool_)
    b.regrow_timer = np.zeros(n, dtype=np.float32)
    b.sent = np.full(n, sent, dtype=np.bool_)
    b.natural = np.full(n, not sent, dtype=np.bool_)
    b.underground = np.zeros(n, dtype=np.bool_)
    b.spawn_round = np.zeros(n, dtype=np.int64)


def patch_row_of(monkeypatch) -> None:  # noqa: ANN001
    from bloonsim.engine.bloons import BloonTable

    def row_of(self, bloon_id):  # noqa: ANN001
        r = int(np.searchsorted(self.id[: self.n], bloon_id))
        assert r < self.n and int(self.id[r]) == bloon_id
        return r

    monkeypatch.setattr(BloonTable, "row_of", row_of)


def patch_damage(monkeypatch) -> list[tuple[int, int, str]]:  # noqa: ANN001
    """Fake ``engine.damage.apply_damage``: subtract and mark popped; returns the call log."""
    import bloonsim.engine.damage as dmg

    log: list[tuple[int, int, str]] = []

    def apply_damage(side, gd, ctx, row, amount, damage_type, *, can_pop_all=False, source_tower=None):  # noqa: ANN001
        log.append((int(side.bloons.id[row]), int(amount), damage_type))
        side.bloons.health[row] = np.float32(side.bloons.health[row] - np.float32(amount))
        if side.bloons.health[row] <= 0:
            side.bloons.popped[row] = True
        return None

    monkeypatch.setattr(dmg, "apply_damage", apply_damage)
    return log


# ------------------------------------------------------------------------------------------------------------------
# Reference weapon state machine (ES §6.1), only to check modifier effects on tick intervals
# ------------------------------------------------------------------------------------------------------------------

def weapon_step(tower: TowerState, ws: WeaponState, cd_base: float, fd_base: float) -> bool:
    """One tick of the ES §6.1 machine with a permanent target. Returns True when the weapon fires."""
    from bloonsim.engine.modifiers import effective_value

    if ws.phase == WeaponPhase.WINDUP:
        ws.timer = f32(ws.timer + DT)
        if ws.timer >= effective_value(tower, "FireDelay", f32(fd_base)):
            ws.phase, ws.timer = WeaponPhase.COOLDOWN, 0.0
            return True
        return False
    if ws.phase == WeaponPhase.COOLDOWN:
        ws.timer = f32(ws.timer + DT)
        if f32(effective_value(tower, "Cooldown", f32(cd_base)) - ws.timer) <= 0.0:
            ws.phase, ws.timer = WeaponPhase.WINDUP, 0.0
        return False
    ws.phase, ws.timer = WeaponPhase.WINDUP, 0.0  # IDLE: BeginFiring
    return False


def fire_ticks(tower: TowerState, ws: WeaponState, cd: float, fd: float, n_ticks: int,
               on_tick: Any = None) -> list[int]:
    out = []
    for k in range(n_ticks):
        if on_tick is not None:
            on_tick(k)
        if weapon_step(tower, ws, cd, fd):
            out.append(k)
    return out


def ticks_until(threshold: float, start: float = 0.0) -> int:
    t, n = f32(start), 0
    while not t >= f32(threshold):
        t, n = f32(t + DT), n + 1
    return n


def game_data_root_or_none() -> Path | None:
    from bloonsim.data.locate import try_find_game_data_root

    env = os.environ.get("BLOONSIM_GAME_DATA")
    return Path(env) if env else try_find_game_data_root()
