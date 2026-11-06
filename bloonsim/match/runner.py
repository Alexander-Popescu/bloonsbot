"""Run loops: headless (as fast as possible) and real-time pacing for the UI.  [WS5]

The sim never reads a wall clock. ``RealtimePacer`` is the only place where wall time turns into a number of
ticks; it is used by ``ui.app``. Speed changes how many ticks run per wall second, never the result.

``drive`` is the one loop shared by headless runs and the UI: before each tick, every player whose decision is due
gets an Observation (events/results since its previous one) and its actions are stamped for
``tick + reaction_delay_ticks``. ``start_players`` calls ``Player.reset`` with the visibility-filtered MatchInfo.
[D] ``drive_rollout`` is the same loop on a ``bloonsim.fast.Rollout`` (C++ engine) with native observations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.fast import Rollout
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.state import MatchResult
    from bloonsim.players.base import Player


@dataclass(slots=True)
class PlayerSlot:
    player: "Player"
    decision_period_ticks: int = 1  # act() is called every N ticks
    reaction_delay_ticks: int = 0  # actions apply at obs.tick + delay
    next_decision_tick: int = 0
    last_observed_tick: int = 0


@dataclass(slots=True)
class RealtimePacer:
    """Turns wall-clock frame time into a number of sim ticks at ``speed`` x real time.

    At speed 1 it mirrors the game's frame loop (ES §1.1): ``acc += frameDt``, ``acc = min(acc, 6*dt)``, run whole
    ticks, and zero a remainder < 0.001. Faster speeds (a sim-only feature; the live game has no fast-forward)
    scale both the accumulation and the cap.
    """

    dt: float
    speed: float = 1.0
    max_ticks_per_frame: int = 6  # constants.MAX_TICKS_PER_FRAME at speed 1
    paused: bool = False
    _carry: float = field(default=0.0)

    def ticks_due(self, wall_dt: float) -> int:
        """Float32 accumulator, as ``CGameScreen::Process``: ``acc += frameDt*speed``; ``acc = min(acc, cap)`` with
        ``cap = max_ticks_per_frame*speed*dt``; ``while acc >= dt: tick; acc -= dt``; ``acc < 0.001 -> 0``.
        Paused (or speed <= 0): no ticks, and no time accumulates."""
        from bloonsim.constants import FRAME_REMAINDER_EPSILON

        if self.paused or self.speed <= 0 or wall_dt <= 0:
            return 0
        step = f32(self.dt)
        acc = f32(self._carry + f32(f32(wall_dt) * f32(self.speed)))
        cap = f32(f32(self.max_ticks_per_frame * self.speed) * step)
        acc = min(acc, cap)
        n = 0
        while acc >= step:
            n += 1
            acc = f32(acc - step)
        if acc < FRAME_REMAINDER_EPSILON:
            acc = 0.0
        self._carry = acc
        return n

    def reset(self) -> None:
        self._carry = 0.0


def start_players(match: "Match | Rollout", slots: tuple[PlayerSlot, PlayerSlot]) -> None:
    """``Player.reset(MatchInfo)`` for both players (call once before the first ``drive`` / ``drive_rollout``)."""
    for i, s in enumerate(slots):
        if hasattr(match, "info"):
            info = match.info(i)
        else:  # a Rollout
            from bloonsim.match.match import match_info

            info = match_info(match.state, match.gd, i)
        s.player.reset(info)
        s.next_decision_tick = max(s.next_decision_tick, match.tick)
        s.last_observed_tick = match.tick


def drive(match: "Match", slots: tuple[PlayerSlot, PlayerSlot], n_ticks: int) -> None:
    """Advance ``n_ticks``: before each tick, call every player whose decision is due and submit its actions.
    Shared by headless and UI loops, so both behave identically."""
    for _ in range(n_ticks):
        if match.result is not None:
            return
        t = match.tick
        for i, s in enumerate(slots):
            if t < s.next_decision_tick:
                continue
            obs = match.observe(i, since_tick=s.last_observed_tick)
            s.last_observed_tick = t
            acts = s.player.act(obs)
            if acts:
                match.submit(i, list(acts), at_tick=t + max(0, s.reaction_delay_ticks))
            s.next_decision_tick = t + max(1, s.decision_period_ticks)
        match.step()


def drive_rollout(r: "Rollout", slots: tuple[PlayerSlot, PlayerSlot], n_ticks: int, *,
                  native_obs: bool | None = None) -> int:
    """[D] :func:`drive` on a :class:`bloonsim.fast.Rollout` (the C++ engine, ``core="cpp_full"``): before each due
    tick every player whose decision is due gets ``Rollout.observe`` (built natively by ``Sim.observation`` while the
    Rollout is native: no state export per decision; ``native_obs=False`` or a field the native builder does not make
    uses the Python builder, see ``Rollout.observe``), and its actions are stamped ``reaction_delay_ticks`` later;
    between decisions the engine runs in one call. Returns the ticks run. The observations, actions and states are
    those of :func:`drive` on a ``Match`` of the same state (``bloonsim.match.pool`` plays matches with this loop).

    ``Match.observe`` (and so :func:`drive`) always uses the Python builder: a ``Match`` keeps its state in Python
    between steps (``core="cpp_full"`` imports and writes it back around every ``step``), so there is no live C++ state
    to observe."""
    vis = r.config.visibility
    t0 = r.tick
    end = t0 + max(0, int(n_ticks))
    while r.tick < end and not r.over:
        t = r.tick
        for i, s in enumerate(slots):
            if t < s.next_decision_tick:
                continue
            obs = r.observe(i, vis[i], s.last_observed_tick, native=native_obs)
            s.last_observed_tick = t
            acts = s.player.act(obs)
            if acts:
                at = t + max(0, s.reaction_delay_ticks)
                for a in acts:
                    r.submit(i, a, at_tick=at)
            s.next_decision_tick = t + max(1, s.decision_period_ticks)
        nxt = min(min(s.next_decision_tick for s in slots), end)
        r.step(max(1, nxt - t))
    return r.tick - t0


def run_headless(config: "MatchConfig", slots: tuple[PlayerSlot, PlayerSlot], gd: "GameData",
                 max_ticks: int | None = None, **match_options: Any) -> "MatchResult":
    """Play a whole match without rendering. Stops at the match result, or after ``max_ticks`` ticks (then the
    result is ``limit``). ``match_options`` go to ``Match`` (phase overrides, digest recording, ...)."""
    match = run_headless_match(config, slots, gd, max_ticks=max_ticks, **match_options)
    assert match.result is not None
    return match.result


def run_headless_match(config: "MatchConfig", slots: tuple[PlayerSlot, PlayerSlot], gd: "GameData",
                       max_ticks: int | None = None, chunk: int = 600, **match_options: Any) -> "Match":
    """Like :func:`run_headless` but returns the finished ``Match`` (state, action log, digests)."""
    from bloonsim.match.match import Match
    from bloonsim.match.state import MatchResult

    match = Match.new(config, gd, **match_options)
    for i, s in enumerate(slots):  # a player that forks the match (search.player.RootPlayer) binds to its Rollout
        bind = getattr(s.player, "bind_match", None)
        if bind is not None:
            bind(match, i)
    start_players(match, slots)
    while match.result is None:
        n = chunk if max_ticks is None else min(chunk, max_ticks - match.tick)
        if n <= 0:
            ms = match.state
            ms.result = MatchResult(winner=None, reason="limit", tick=ms.tick, round=ms.round.current)
            break
        drive(match, slots, n)
    return match
