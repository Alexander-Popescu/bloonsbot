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

from bloonsim.constants import MIN_WAVE_DURATION_S
from bloonsim.data.rules import RulesInfo
from bloonsim.f32 import add, div, f32, mul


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
        """``StartTime * BloonSpawnTimeMul`` in float32 (returned as a Python float holding a float32 value)."""
        return mul(f32(self.start_time_raw), f32(rules.bloon_spawn_time_mul))

    def eff_duration(self, rules: RulesInfo) -> float:
        """``max'(Duration) * BloonSpawnTimeMul * BloonSpawnGapMul`` in float32; ``max'(d) = d if d > 0.1 else 0.1``."""
        d = f32(self.duration_raw)
        floor = f32(MIN_WAVE_DURATION_S)
        d = d if d > floor else floor
        return mul(mul(d, f32(rules.bloon_spawn_time_mul)), f32(rules.bloon_spawn_gap_mul))

    def spawn_times(self, rules: RulesInfo) -> tuple[float, ...]:
        """Nominal spawn instants ``eff_start + i * eff_duration / Count`` (i = 1..Count), float32. The engine's
        per-tick timer decides the actual tick (``engine.spawning``); this is for reports and tests."""
        start, dur = self.eff_start(rules), self.eff_duration(rules)
        if self.count <= 0:
            return ()
        step = div(dur, f32(self.count))
        return tuple(add(start, mul(f32(i), step)) for i in range(1, self.count + 1))


@dataclass(frozen=True, slots=True)
class RoundDef:
    index: int  # round counter value (HUD round == index; rounds.md §2)
    hint: str  # BTD5 label, informational only
    waves: tuple[WaveDef, ...]  # file order (NOT spawn order)
    generated: bool = False  # True for freeplay rounds built by engine/freeplay.py

    def spawn_window(self, rules: RulesInfo) -> float:
        """``max(eff_start + eff_duration)`` over waves (CRound::GetDuration); 0 for an empty round."""
        best = 0.0
        for w in self.waves:
            best = max(best, add(w.eff_start(rules), w.eff_duration(rules)))
        return best

    def base_rbe(self, bloon_rbe: Mapping[str, int]) -> int:
        """Sum of ``RBE(type) * Count`` (CRound::AddWave); ignores MOAB-class health scaling."""
        return sum(int(bloon_rbe[w.bloon]) * w.count for w in self.waves)


ROUNDS_KEY = "Rounds"  # the parser reads only this key; "_Rounds" in Difficulty files is ignored (rounds.md §1)


def _strip_bloon(name: str) -> str:
    return name[:-len(".bloon")] if name.endswith(".bloon") else name


def parse_round(entry: Mapping[str, Any], index: int) -> RoundDef:
    waves = tuple(
        WaveDef(
            bloon=_strip_bloon(str(w["Bloon"])),
            count=int(w.get("Count", 0)),
            start_time_raw=float(w.get("StartTime", 0.0)),
            duration_raw=float(w.get("Duration", 0.0)),
            is_camo=bool(w.get("IsCamo", False)),
            is_regen=bool(w.get("IsRegen", False)),
            raw=w,
        )
        for w in entry.get("Waves", ())
    )
    return RoundDef(index=int(entry.get("Round", index)), hint=str(entry.get("Hint", "")), waves=waves)


def load_rounds(root: Path, rules: RulesInfo) -> tuple[RoundDef, ...]:
    """Rounds from the first file in ``rules.round_files`` that defines them (index order)."""
    from bloonsim.data import jsonc

    d = Path(root) / "GameModeDefinitions"
    for f in rules.round_files:
        data = jsonc.load(d / f)
        if ROUNDS_KEY not in data:
            continue
        rounds = sorted((parse_round(e, i) for i, e in enumerate(data[ROUNDS_KEY])), key=lambda r: r.index)
        if [r.index for r in rounds] != list(range(len(rounds))):
            raise ValueError(f"{f}: round indices are not 0..{len(rounds) - 1}")
        return tuple(rounds)
    raise ValueError(f"no file in {rules.round_files} defines {ROUNDS_KEY!r}")
