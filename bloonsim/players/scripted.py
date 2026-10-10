"""Baseline scripted AI adversary.  [WS7]

A simple, deterministic, data-driven opponent:
* plays a build order (towers, positions, upgrades) per map. Positions are found with
  ``engine.placement.can_place`` near the path, or loaded from a playbook file;
* uses eco sends while it can afford them and keeps a reserve;
* sends a fixed rush schedule (e.g. the documented round-13 all-out, research/strategy/rushes.md);
* uses Tower Boost when bloons are close to leaking, Bloon Boost together with its rushes, and Red Hot Spikes
  near the exit;
* collects its own bananas with ``CollectAt``.
Everything comes from its Observation (it is a fair player). Randomness, if any, uses its own seeded
``rng.Stream``. It is a sparring partner and a regression opponent, not a strong bot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo


@dataclass(frozen=True, slots=True)
class BuildStep:
    """One build-order step: place or upgrade, gated by round/cash conditions."""

    kind: str  # "place" | "upgrade" | "sell" | "target"
    tower: str = ""  # tower type for "place"
    ref: str = ""  # symbolic name of a placed tower (for later upgrades)
    path: int = 0
    position: tuple[float, float] | None = None  # None = choose automatically
    min_round: int = 0


@dataclass(frozen=True, slots=True)
class ScriptConfig:
    towers: tuple[str, ...] = ()
    build: tuple[BuildStep, ...] = ()
    eco_reserve: float = 0.0
    rush_schedule: tuple[tuple[int, tuple[str, ...]], ...] = ()  # (round, bloonsets)
    collect_bananas: bool = True
    seed: int = 0
    extra: dict[str, object] = field(default_factory=dict)


class ScriptedPlayer:
    name = "scripted"

    def __init__(self, cfg: ScriptConfig | None = None) -> None:
        self.cfg = cfg or ScriptConfig()

    def reset(self, info: "MatchInfo") -> None:
        raise NotImplementedError("WS7")

    def act(self, obs: "Observation") -> Sequence["Action"]:
        raise NotImplementedError("WS7")
