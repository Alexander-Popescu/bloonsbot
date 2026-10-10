"""Natural round definitions (``GameModeDefinitions/<RoundFiles>``, i.e. ``Default/Default.rounds``).  [WS1]

Research: research/rounds.md. The parser reads only the key ``Rounds`` (``_Rounds`` in Difficulty files is
ignored). Round files form a hierarchy (CRoundManager::AddRoundHierarchy); for Assault the effective file is
Default.rounds with indices 0..43. Index 0 is a placeholder with no waves.

Effective timing (applied at parse time in the game, CRoundFactory::Create):
``eff_start = StartTime * BloonSpawnTimeMul``;
``eff_duration = max(Duration, MIN_WAVE_DURATION_S) * BloonSpawnTimeMul * BloonSpawnGapMul``  (clamp: d > 0.1 ? d : 0.1);
bloon i (1..Count) spawns at ``eff_start + i * eff_duration / Count``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from bloonsim.data.rules import RulesInfo


@dataclass(frozen=True, slots=True)
class WaveDef:
    bloon: str  # "Bloon"
    count: int  # "Count"
    start_time_raw: float  # "StartTime" (s, before multipliers)
    duration_raw: float  # "Duration" (s, before clamp/multipliers)
    is_camo: bool  # "IsCamo"
    is_regen: bool  # "IsRegen"
    raw: Mapping[str, Any] = field(default_factory=dict)

    def eff_start(self, rules: RulesInfo) -> float:
        raise NotImplementedError("WS1")

    def eff_duration(self, rules: RulesInfo) -> float:
        raise NotImplementedError("WS1")


@dataclass(frozen=True, slots=True)
class RoundDef:
    index: int  # round counter value (HUD round == index; rounds.md §2)
    hint: str  # BTD5 label, informational only
    waves: tuple[WaveDef, ...]  # file order (NOT spawn order)
    generated: bool = False  # True for freeplay rounds built by engine/freeplay.py

    def spawn_window(self, rules: RulesInfo) -> float:
        """``max(eff_start + eff_duration)`` over waves (CRound::GetDuration); 0 for an empty round."""
        raise NotImplementedError("WS1")

    def base_rbe(self, bloon_rbe: Mapping[str, int]) -> int:
        """Sum of ``RBE(type) * Count`` (CRound::AddWave); ignores MOAB-class health scaling."""
        raise NotImplementedError("WS1")


def load_rounds(root: Path, rules: RulesInfo) -> tuple[RoundDef, ...]:
    """Rounds from the first file in ``rules.round_files`` that defines them (index order)."""
    raise NotImplementedError("WS1")
