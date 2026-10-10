"""The :class:`GameData` aggregate and :func:`load_game_data`.  [WS1]

One ``GameData`` per process per (root, mode, ruleset). It is read-only by convention: the engine never
mutates it, and WS8 checks that a match leaves its digest unchanged. It is never stored inside a
``MatchState``; states refer to definitions by name or key. Maps load lazily, because decoding 132 masks
costs time. Resolved towers are memoized.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
from bloonsim.data.bloons import BloonDef, load_bloons
from bloonsim.data.locate import find_game_data_root
from bloonsim.data.maps import LEVEL_DIR, MapDef, list_maps, load_map
from bloonsim.data.powers import PowerDef, load_powers
from bloonsim.data.rounds import RoundDef, load_rounds
from bloonsim.data.rules import RulesInfo, compose_rules
from bloonsim.data.sends import BloonSetDef, load_sends
from bloonsim.data.towers import (TowerDef, UpgradeDef, WeaponSpec, load_towers, load_upgrades, load_weapons,
                                  player_towers)
from bloonsim.data.upgrades import ResolutionPolicy, ResolvedKey, ResolvedTower, resolve_tower


@dataclass(eq=False)
class GameData:
    root: Path
    fingerprint: str  # sha256 over (relative path, bytes) of every file read; identifies the data version
    rules: RulesInfo
    bloons: dict[str, BloonDef]
    bloon_order: tuple[str, ...]  # rank order Red..ZOMG
    sends: tuple[BloonSetDef, ...]  # menu order
    rounds: tuple[RoundDef, ...]  # file rounds (0..43 in 6.24)
    towers: dict[str, TowerDef]
    upgrades: dict[tuple[str, int, int], UpgradeDef]  # (tower, path, tier)
    weapons: dict[tuple[str, str], WeaponSpec]  # (folder, file) -> base weapon
    powers: dict[str, PowerDef]
    map_list: tuple[tuple[str, str, bool], ...]  # tracklist rows
    _maps: dict[str, MapDef] = field(default_factory=dict, repr=False)
    _resolved: dict[tuple[ResolvedKey, ResolutionPolicy], ResolvedTower] = field(default_factory=dict, repr=False)
    #: [WS1] towers a loadout can hold (22 in 6.24), TowerDefinitions/CacheList order
    player_towers: tuple[str, ...] = ()
    #: [WS1] incremental-resolution working states, keyed (tower, seq, policy) (see data/upgrades.py)
    _states: dict = field(default_factory=dict, repr=False)
    #: [WS1] sends by name
    _send_index: dict[str, BloonSetDef] = field(default_factory=dict, repr=False)

    def send(self, name: str) -> BloonSetDef:
        if not self._send_index:
            self._send_index.update((s.name, s) for s in self.sends)
        return self._send_index[name]

    def map(self, name: str) -> MapDef:
        """Load (once) and return a map."""
        m = self._maps.get(name)
        if m is None:
            m = load_map(self.root, name)
            self._maps[name] = m
        return m

    def resolved(self, tower: str, seq: tuple[int, ...] = (),
                 policy: ResolutionPolicy = ResolutionPolicy()) -> ResolvedTower:
        """Memoized :func:`bloonsim.data.upgrades.resolve_tower` for a purchase sequence (incremental model)."""
        seq = tuple(seq)
        key = ((tower, seq), policy)
        r = self._resolved.get(key)
        if r is None:
            r = resolve_tower(self, tower, seq, policy)
            self._resolved[key] = r
        return r

    def digest(self) -> str:
        """Hash of the loaded content (not the files) for the read-only check."""
        h = hashlib.sha256()

        def put(tag: str, obj: Any) -> None:
            h.update(tag.encode())
            h.update(json.dumps(obj, sort_keys=True, default=_jsonable, separators=(",", ":")).encode())

        put("rules", {"files": self.rules.files, "raw": self.rules.raw, "sources": self.rules.sources})
        for n, b in self.bloons.items():
            put(f"bloon:{n}", b.raw)
        put("bloon_order", self.bloon_order)
        for s in self.sends:
            put(f"send:{s.name}", s.raw)
        for r in self.rounds:
            put(f"round:{r.index}", [r.hint] + [w.raw for w in r.waves])
        for n, t in self.towers.items():
            put(f"tower:{n}", t.raw)
            put(f"combos:{n}", sorted(t.legal_combos))
        for k, u in self.upgrades.items():
            put(f"upgrade:{k}", u.raw)
        for k, w in self.weapons.items():
            put(f"weapon:{k}", w.to_raw())
        for n, p in self.powers.items():
            put(f"power:{n}", p.raw)
        put("maps", self.map_list)
        return h.hexdigest()

    def summary(self, known_task_types: Iterable[str] | None = None) -> dict[str, Any]:
        """Counts for logs/conformance: towers, sends, rounds, powers, maps, unknown task types seen.

        ``known_task_types``: the engine's registered task types (``engine.tasks.HANDLERS``); the data layer does
        not import the engine, so the caller passes them to get ``unknown_task_types``.
        """
        types: dict[str, int] = {}
        for w in self.weapons.values():
            for t in w.walk():
                types[t.type] = types.get(t.type, 0) + 1
        out: dict[str, Any] = {
            "fingerprint": self.fingerprint,
            "mode": self.rules.mode,
            "ruleset": self.rules.ruleset,
            "bloons": len(self.bloons),
            "sends": len(self.sends),
            "rounds": len(self.rounds),
            "towers": len(self.towers),
            "player_towers": len(self.player_towers),
            "upgrades": len(self.upgrades),
            "weapons": len(self.weapons),
            "powers": len(self.powers),
            "maps": len(self.map_list),
            "maps_loaded": len(self._maps),
            "resolved_cached": len(self._resolved),
            "task_types": dict(sorted(types.items())),
        }
        if known_task_types is not None:
            known = set(known_task_types)
            out["unknown_task_types"] = sorted(t for t in types if t not in known)
        return out


def _jsonable(o: Any) -> Any:
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if isinstance(o, tuple):
        return list(o)
    if isinstance(o, Path):
        return str(o)
    return repr(o)


#: Directories (relative to the JSON root) whose files the data layer may read; all of them enter the fingerprint.
_FINGERPRINT_DIRS: tuple[str, ...] = (
    "GameModeDefinitions", "BloonDefinitions", "BloonSetDefinitions", "TowerDefinitions", "UpgradeDefinitions",
    "WeaponDefinitions", "TowerSpriteUpgradeDefinitions", "PowerDefinitions",
)
_LEVEL_SUFFIXES = (".map", ".path", ".mask")


def compute_fingerprint(root: Path) -> str:
    """sha256 over (relative path, bytes) of every file the data layer reads (maps included, though lazy)."""
    root = Path(root)
    files: list[Path] = [root / "tracklist.json"]
    for d in _FINGERPRINT_DIRS:
        files.extend(p for p in (root / d).rglob("*") if p.is_file())
    lvl = root / LEVEL_DIR
    if lvl.is_dir():
        files.extend(p for p in lvl.rglob("*") if p.is_file() and p.suffix in _LEVEL_SUFFIXES)
    h = hashlib.sha256()
    for p in sorted(files, key=lambda q: q.relative_to(root).as_posix()):
        rel = p.relative_to(root).as_posix().encode()
        data = p.read_bytes()
        h.update(len(rel).to_bytes(4, "little"))
        h.update(rel)
        h.update(len(data).to_bytes(8, "little"))
        h.update(data)
    return h.hexdigest()


_CACHE: dict[tuple[str, str, str], GameData] = {}


def build_game_data(root: Path, mode: str = DEFAULT_MODE, ruleset: str = DEFAULT_RULESET) -> GameData:
    """Parse everything (no memoization; prefer :func:`load_game_data`)."""
    root = Path(root)
    rules = compose_rules(root, mode, ruleset)
    bloons, order = load_bloons(root)
    towers = load_towers(root)
    upgrades = load_upgrades(root, towers)
    return GameData(
        root=root,
        fingerprint=compute_fingerprint(root),
        rules=rules,
        bloons=bloons,
        bloon_order=order,
        sends=load_sends(root),
        rounds=load_rounds(root, rules),
        towers=towers,
        upgrades=upgrades,
        weapons=load_weapons(root),
        powers=load_powers(root),
        map_list=list_maps(root),
        player_towers=player_towers(towers, upgrades),
    )


def load_game_data(root: str | Path | None = None, mode: str = DEFAULT_MODE,
                   ruleset: str = DEFAULT_RULESET) -> GameData:
    """Locate (``bloonsim.data.locate``), parse and memoize the game data for (root, mode, ruleset)."""
    r = find_game_data_root(root)
    key = (str(r), mode, ruleset)
    gd = _CACHE.get(key)
    if gd is None:
        gd = build_game_data(r, mode, ruleset)
        _CACHE[key] = gd
    return gd
