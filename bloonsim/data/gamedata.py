"""The :class:`GameData` aggregate and :func:`load_game_data`.  [WS1]

One ``GameData`` per process per (root, mode, ruleset). It is read-only by convention: the engine never
mutates it, and WS8 checks that a match leaves its digest unchanged. It is never stored inside a
``MatchState``; states refer to definitions by name or key. Maps load lazily, because decoding 132 masks
costs time. Resolved towers are memoized.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
from bloonsim.data.bloons import BloonDef
from bloonsim.data.maps import MapDef
from bloonsim.data.powers import PowerDef
from bloonsim.data.rounds import RoundDef
from bloonsim.data.rules import RulesInfo
from bloonsim.data.sends import BloonSetDef
from bloonsim.data.towers import TowerDef, UpgradeDef, WeaponSpec
from bloonsim.data.upgrades import ResolutionPolicy, ResolvedKey, ResolvedTower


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

    def send(self, name: str) -> BloonSetDef:
        raise NotImplementedError("WS1")

    def map(self, name: str) -> MapDef:
        """Load (once) and return a map."""
        raise NotImplementedError("WS1")

    def resolved(self, tower: str, seq: tuple[int, ...] = (),
                 policy: ResolutionPolicy = ResolutionPolicy()) -> ResolvedTower:
        """Memoized :func:`bloonsim.data.upgrades.resolve_tower` for a purchase sequence (incremental model)."""
        raise NotImplementedError("WS1")

    def digest(self) -> str:
        """Hash of the loaded content (not the files) for the read-only check."""
        raise NotImplementedError("WS1")

    def summary(self) -> dict[str, Any]:
        """Counts for logs/conformance: towers, sends, rounds, powers, maps, unknown task types seen."""
        raise NotImplementedError("WS1")


def load_game_data(root: str | Path | None = None, mode: str = DEFAULT_MODE,
                   ruleset: str = DEFAULT_RULESET) -> GameData:
    """Locate (``bloonsim.data.locate``), parse and memoize the game data for (root, mode, ruleset)."""
    raise NotImplementedError("WS1")
