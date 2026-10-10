"""Adapter between the bloonsBot bot and bloonsim.  [WS7]

Two directions (docs/strategy/01_architecture.md, 08_self_training.md):
1. **As a Player.** ``BotPlayer`` wraps a ``BotPolicy``, which can be the live bot's World Model + Planner. Inside
   the simulator, Observations replace Perception and Actions replace the Executor. This is the "same code as
   live" training environment, with a gym-style ``reset/step`` facade (``BotEnv``).
2. **As a backend for analyzers.** ``SimBackend`` turns a World Model snapshot (own exact state, opponent
   bounds) into ``Scenario``s and runs batches of what-ifs (``match.parallel``), returning compact verdicts.

The bot repository's own types are not imported here. The adapter defines the minimal protocols it needs, so
bloonsim stays independent of the bot.

World Model contract for :meth:`SimBackend.scenario_from_world_model` (duck-typed: attributes or mapping keys):

* ``config``: the ``MatchConfig`` of the match (map, loadouts, rules, unknowns);
* ``player``: the bot's player index (default 0);
* ``round``, ``time_into_round`` (s);
* ``me`` and ``opponent``: ``cash``, ``income``, ``lives``, ``towers``, and optionally ``power_uses``
  (power -> uses spent), ``power_elapsed`` (power -> seconds since last use), ``income_timer``. The opponent's
  ``cash`` is replaced by the chosen bound. A missing opponent income or lives falls back to the bot's own;
* each tower: ``type_name``, ``x``, ``y``, and ``upgrade_seq`` (purchase order of paths). Without it, ``p1``/``p2``
  are expanded as all path-1 tiers first, then path-2 (a guess: the bot should track purchase order); optional
  ``targeting``;
* optional ``incoming_sends``: ``(sends queued on side 0, sends queued on side 1)`` as bloonset names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping, Protocol, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.observation import Observation
    from bloonsim.match.parallel import WhatIfJob, WhatIfResult
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec
    from bloonsim.players.base import MatchInfo, Player


class BotPolicy(Protocol):
    def on_match_start(self, info: "MatchInfo") -> None: ...

    def decide(self, obs: "Observation") -> Sequence["Action"]: ...


class BotPlayer:
    """Player protocol wrapper around a BotPolicy. ``policy=None`` is a passive player (no actions)."""

    name = "bot"

    def __init__(self, policy: BotPolicy | None) -> None:
        self.policy = policy
        self.info: "MatchInfo | None" = None

    def reset(self, info: "MatchInfo") -> None:
        self.info = info
        start = getattr(self.policy, "on_match_start", None)
        if callable(start):
            start(info)

    def act(self, obs: "Observation") -> Sequence["Action"]:
        if self.policy is None or obs.match_over:
            return ()
        return tuple(self.policy.decide(obs))


class PlayerPolicy:
    """Any ``Player`` as a ``BotPolicy`` (e.g. a ScriptedPlayer as the baseline inside ``BotEnv``)."""

    def __init__(self, player: "Player") -> None:
        self.player = player

    def on_match_start(self, info: "MatchInfo") -> None:
        self.player.reset(info)

    def decide(self, obs: "Observation") -> Sequence["Action"]:
        return tuple(self.player.act(obs))


def match_info_for(config: "MatchConfig", gd: "GameData", player: int) -> "MatchInfo":
    """The ``MatchInfo`` the runner gives ``player`` (visibility-filtered loadout of the opponent).

    WS5's runner owns the canonical construction; this mirrors it for ``BotEnv`` (see the WS7 report)."""
    from bloonsim.constants import DT
    from bloonsim.match.config import Visibility
    from bloonsim.players.base import MatchInfo

    opp = 1 - player
    forced = tuple(gd.rules.forced_powers)

    def powers(i: int) -> tuple[str, ...]:
        return tuple(config.loadouts[i].powers) or forced

    show_opp = config.visibility[player].opponent_loadout is not Visibility.HIDDEN
    return MatchInfo(
        player=player,
        map_name=config.map_name,
        my_map_side=config.map_sides[player],
        opponent_map_side=config.map_sides[opp],
        my_towers=tuple(config.loadouts[player].towers),
        my_powers=powers(player),
        opponent_towers=tuple(config.loadouts[opp].towers) if show_opp else None,
        opponent_powers=powers(opp) if show_opp else None,
        mode=config.mode,
        ruleset=config.ruleset,
        dt=DT,
        is_host=player == config.unknowns.host_slot,
        data_fingerprint=gd.fingerprint,
    )


class _Passive:
    """Placeholder in the bot's runner slot: ``BotEnv`` submits the bot's actions itself."""

    name = "bot-env"

    def reset(self, info: "MatchInfo") -> None:  # noqa: D401 - protocol
        pass

    def act(self, obs: "Observation") -> Sequence["Action"]:
        return ()


#: ``PlayerSlot.next_decision_tick`` for the bot's slot: never due, so ``runner.drive`` only drives the opponent.
_NEVER = 1 << 62


@dataclass(slots=True)
class StepResult:
    obs: "Observation"
    done: bool
    info: dict[str, Any]


class BotEnv:
    """Gym-style facade: ``reset(config, opponent) -> Observation``; ``step(actions) -> StepResult`` (advances
    the bot's decision period, letting the opponent act on its own schedule)."""

    def __init__(self, gd: "GameData", decision_period_ticks: int = 6, *, opponent_decision_period_ticks: int = 1,
                 opponent_reaction_delay_ticks: int = 0, max_ticks: int | None = None) -> None:
        self.gd = gd
        self.decision_period_ticks = decision_period_ticks
        self.opponent_decision_period_ticks = opponent_decision_period_ticks
        self.opponent_reaction_delay_ticks = opponent_reaction_delay_ticks
        self.max_ticks = max_ticks
        self.match: "Match | None" = None
        self.bot_index = 0
        self._slots: "tuple[PlayerSlot, PlayerSlot] | None" = None
        self._last_obs_tick = 0

    def reset(self, config: "MatchConfig", opponent: "Player", bot_index: int = 0) -> "Observation":
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot

        if bot_index not in (0, 1):
            raise ValueError("bot_index must be 0 or 1")
        self.bot_index = bot_index
        self.match = Match.new(config, self.gd)
        opponent.reset(match_info_for(config, self.gd, 1 - bot_index))
        bot_slot = PlayerSlot(player=_Passive(), decision_period_ticks=1, next_decision_tick=_NEVER)
        opp_slot = PlayerSlot(player=opponent, decision_period_ticks=self.opponent_decision_period_ticks,
                              reaction_delay_ticks=self.opponent_reaction_delay_ticks)
        self._slots = (bot_slot, opp_slot) if bot_index == 0 else (opp_slot, bot_slot)
        self._last_obs_tick = self.match.tick
        return self._observe()

    def info(self) -> "MatchInfo":
        """The bot's MatchInfo (for ``BotPolicy.on_match_start``)."""
        if self.match is None:
            raise RuntimeError("BotEnv.reset first")
        return match_info_for(self.match.state.config, self.gd, self.bot_index)

    def _observe(self) -> "Observation":
        m = self.match
        obs = m.observe(self.bot_index, since_tick=self._last_obs_tick)
        self._last_obs_tick = m.tick
        return obs

    def _done(self) -> bool:
        m = self.match
        return m.result is not None or (self.max_ticks is not None and m.tick >= self.max_ticks)

    def step(self, actions: Sequence["Action"]) -> StepResult:
        from bloonsim.match.runner import drive

        m = self.match
        if m is None or self._slots is None:
            raise RuntimeError("BotEnv.reset first")
        if self._done():
            return StepResult(obs=self._observe(), done=True, info=self._info_dict())
        if actions:
            m.submit(self.bot_index, tuple(actions))
        n = self.decision_period_ticks
        if self.max_ticks is not None:
            n = max(0, min(n, self.max_ticks - m.tick))
        drive(m, self._slots, n)
        obs = self._observe()
        return StepResult(obs=obs, done=self._done(), info=self._info_dict())

    def _info_dict(self) -> dict[str, Any]:
        m = self.match
        return {"tick": m.tick, "time": m.time, "result": m.result}


@dataclass(frozen=True, slots=True)
class WhatIfVerdict:
    """Compact per-job summary for analyzers (from ``WhatIfResult``)."""

    tag: str
    my_lives_lost: int
    opponent_lives_lost: int
    my_first_leak_tick: int | None
    opponent_first_leak_tick: int | None
    winner: int | None
    extra: dict[str, Any] = field(default_factory=dict)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


class SimBackend:
    """What-if service for the bot's analyzers."""

    def __init__(self, gd: "GameData", workers: int | None = None) -> None:
        self.gd = gd
        self.workers = workers

    # ---- World Model -> Scenario ----
    @staticmethod
    def _tower_spec(t: Any) -> "TowerSpec":
        from bloonsim.match.scenario import TowerSpec

        seq = _get(t, "upgrade_seq")
        if seq is None:
            seq = (0,) * int(_get(t, "p1", 0) or 0) + (1,) * int(_get(t, "p2", 0) or 0)
        return TowerSpec(type_name=_get(t, "type_name"), x=float(_get(t, "x")), y=float(_get(t, "y")),
                         upgrade_seq=tuple(int(p) for p in seq), targeting=_get(t, "targeting"),
                         total_spent=_get(t, "total_spent"), rng_state=_get(t, "rng_state"))

    def _player_spec(self, pm: Any, cash: float, income_fallback: float, lives_fallback: int) -> "PlayerSpec":
        from bloonsim.match.scenario import PlayerSpec

        income = _get(pm, "income")
        lives = _get(pm, "lives")
        return PlayerSpec(
            cash=float(cash),
            income=float(income_fallback if income is None else income),
            lives=int(lives_fallback if lives is None else lives),
            towers=tuple(self._tower_spec(t) for t in (_get(pm, "towers") or ())),
            power_uses=dict(_get(pm, "power_uses") or {}),
            power_elapsed=dict(_get(pm, "power_elapsed") or {}),
            income_timer=float(_get(pm, "income_timer", 0.0) or 0.0),
        )

    def scenario_from_world_model(self, world_model: Any, opponent_cash: float) -> "Scenario":
        """Map the bot's World Model (duck-typed) to a Scenario; the opponent's cash is a chosen bound."""
        from bloonsim.match.scenario import Scenario

        config = _get(world_model, "config")
        if config is None:
            raise ValueError("world model has no 'config' (MatchConfig)")
        me_idx = int(_get(world_model, "player", 0) or 0)
        me = _get(world_model, "me")
        opp = _get(world_model, "opponent")
        if me is None:
            raise ValueError("world model has no 'me'")
        mine = self._player_spec(me, float(_get(me, "cash", 0.0)), float(self.gd.rules.give_cash_amount),
                                 int(self.gd.rules.start_lives))
        theirs = self._player_spec(opp, opponent_cash, mine.income, mine.lives)
        players = (mine, theirs) if me_idx == 0 else (theirs, mine)
        sends = _get(world_model, "incoming_sends") or ((), ())
        return Scenario(config=config, round=int(_get(world_model, "round", 0)),
                        time_into_round=float(_get(world_model, "time_into_round", 0.0) or 0.0),
                        players=players, incoming_sends=(tuple(sends[0]), tuple(sends[1])))

    # ---- running ----
    def run(self, jobs: Sequence["WhatIfJob"]) -> list["WhatIfResult"]:
        """Run jobs through ``match.parallel.run_what_ifs`` (results in job order; ``workers=0`` runs inline)."""
        from bloonsim.match.parallel import run_what_ifs

        if not jobs:
            return []
        root = getattr(self.gd, "root", None)
        rules = getattr(self.gd, "rules", None)
        return run_what_ifs(list(jobs), workers=self.workers, root=str(root) if root is not None else None,
                            mode=getattr(rules, "mode", None) or None, ruleset=getattr(rules, "ruleset", None) or None)

    @staticmethod
    def verdict(result: "WhatIfResult", me: int) -> WhatIfVerdict:
        opp = 1 - me
        return WhatIfVerdict(tag=result.tag, my_lives_lost=result.lives_lost[me],
                             opponent_lives_lost=result.lives_lost[opp],
                             my_first_leak_tick=result.first_leak_tick[me],
                             opponent_first_leak_tick=result.first_leak_tick[opp],
                             winner=result.result_winner, extra=dict(result.extra))

    def run_verdicts(self, jobs: Sequence["WhatIfJob"], me: int) -> list[WhatIfVerdict]:
        return [self.verdict(r, me) for r in self.run(jobs)]
