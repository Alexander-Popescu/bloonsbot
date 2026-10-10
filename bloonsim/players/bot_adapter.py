"""Adapter between the bloonsBot bot and bloonsim.  [WS7]

Two directions (docs/strategy/01_architecture.md, 08_self_training.md):
1. **As a Player.** ``BotPlayer`` wraps a ``BotPolicy``, which can be the live bot's World Model + Planner. Inside
   the simulator, Observations replace Perception and Actions replace the Executor. This is the "same code as
   live" training environment, with a gym-style ``reset/step`` facade (``BotEnv``).
2. **As a backend for analyzers.** ``SimBackend`` turns a World Model snapshot (own exact state, opponent
   bounds) into ``Scenario``s and runs batches of what-ifs (``match.parallel``), returning compact verdicts.

The bot repository's own types are not imported here. The adapter defines the minimal protocols it needs, so
bloonsim stays independent of the bot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.observation import Observation
    from bloonsim.match.parallel import WhatIfJob, WhatIfResult
    from bloonsim.match.scenario import Scenario
    from bloonsim.players.base import MatchInfo, Player


class BotPolicy(Protocol):
    def on_match_start(self, info: "MatchInfo") -> None: ...

    def decide(self, obs: "Observation") -> Sequence["Action"]: ...


class BotPlayer:
    """Player protocol wrapper around a BotPolicy."""

    name = "bot"

    def __init__(self, policy: BotPolicy) -> None:
        self.policy = policy

    def reset(self, info: "MatchInfo") -> None:
        raise NotImplementedError("WS7")

    def act(self, obs: "Observation") -> Sequence["Action"]:
        raise NotImplementedError("WS7")


@dataclass(slots=True)
class StepResult:
    obs: "Observation"
    done: bool
    info: dict[str, Any]


class BotEnv:
    """Gym-style facade: ``reset(config, opponent) -> Observation``; ``step(actions) -> StepResult`` (advances
    the bot's decision period, letting the opponent act on its own schedule)."""

    def __init__(self, gd: "GameData", decision_period_ticks: int = 6) -> None:
        self.gd = gd
        self.decision_period_ticks = decision_period_ticks

    def reset(self, config: "MatchConfig", opponent: "Player", bot_index: int = 0) -> "Observation":
        raise NotImplementedError("WS7")

    def step(self, actions: Sequence["Action"]) -> StepResult:
        raise NotImplementedError("WS7")


class SimBackend:
    """What-if service for the bot's analyzers."""

    def __init__(self, gd: "GameData", workers: int | None = None) -> None:
        self.gd = gd
        self.workers = workers

    def scenario_from_world_model(self, world_model: Any, opponent_cash: float) -> "Scenario":
        """Map the bot's World Model (duck-typed) to a Scenario; the opponent's cash is a chosen bound."""
        raise NotImplementedError("WS7")

    def run(self, jobs: Sequence["WhatIfJob"]) -> list["WhatIfResult"]:
        raise NotImplementedError("WS7")
