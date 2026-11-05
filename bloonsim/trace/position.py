"""A real match position rebuilt from a recorded trace: the live bot's own state at an engine tick.  [T0]

The state source is the live one (``docs/decision/OVERHAUL_PLAN_2026-11-05.md`` T0): the trace's frames go through
:class:`bloonsim.live.importer.Importer` with the match's own :class:`LiveContext` (our slot from
``match.local_slot``), up to the last snapshot whose engine tick is ``<= tick``. The decision layer's two inputs are
then exactly what the live loop built (``live.state.state_from_importer``):

* ``obs(player)``: ``match.observation.build_observation`` on the imported state, ``VisibilityConfig.memory()``;
* ``fork()``: the fork base, ``Importer.fork()`` with the client-only config fields cleared (``local_slot``,
  ``spectator``, ``sandbox``: ``live.state.fork_base``), so the native engine runs the forks.

``state_at(trace, tick)`` returns that fork base; ``position_at(trace, tick)`` the whole :class:`Position` (importer,
gd, our slot, the fork base, the build time); ``positions_at(trace, ticks)`` several positions of one trace in one
pass over its frames.
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.live.importer import Importer
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState


@dataclass
class Position:
    """One rebuilt position. ``tick``: the requested engine tick; ``state.tick`` / ``imported_tick``: the engine tick
    of the last imported snapshot (``<= tick``). ``player``: our slot (the trace's ``match.local_slot``; 0 for a
    spectator trace). ``state``: the fork base taken at build time (callers fork it or call :meth:`fork` for a fresh
    one). ``build_s``: wall seconds from opening the trace to the fork base (shared by the positions of one pass)."""

    trace: str
    tick: int
    player: int
    importer: "Importer"
    state: "MatchState"
    imported_tick: int
    build_s: float
    obs_cache: dict[int, "Observation"] = field(default_factory=dict, repr=False)

    @property
    def gd(self) -> "GameData":
        return self.importer.gd

    @property
    def opponent(self) -> int:
        return 1 - self.player

    def obs(self, player: int | None = None) -> "Observation":
        """The Observation the live loop built for ``player`` (default ours) at this position (memory visibility)."""
        p = self.player if player is None else int(player)
        if p not in self.obs_cache:
            raise KeyError(f"no observation of player {p} at {self.trace}:{self.tick} (built for {sorted(self.obs_cache)})")
        return self.obs_cache[p]

    def fork(self) -> "MatchState":
        """A fresh clone of the fork base (``snapshot.clone_state``): the base itself stays untouched."""
        from bloonsim.match.snapshot import clone_state

        return clone_state(self.state, drop_events=True)

    def boards(self) -> dict[str, list[list[Any]]]:
        """Both boards in the decision log's form (``declog._board``: type, p1, p2, x, y rounded to 0.1, targeting),
        ``me`` from our Observation's ``my_board`` and ``them`` from its ``opponent_board``."""
        from bloonsim.decision.declog import _board

        o = self.obs()
        return {"me": _board(o.my_board) or [], "them": _board(o.opponent_board) or []}

    def summary(self) -> dict[str, Any]:
        """Tick, round, both cash values (ours exact, his as our Observation holds it: the net-synced value), lives,
        board sizes, build seconds."""
        o = self.obs()
        b = self.boards()
        return {"tick": self.tick, "imported_tick": self.imported_tick, "round": int(o.round),
                "phase": o.round_phase, "our_cash": float(o.me.cash),
                "his_cash": None if o.opponent.cash is None else float(o.opponent.cash),
                "our_lives": o.me.lives, "his_lives": o.opponent.lives, "our_towers": len(b["me"]),
                "his_towers": len(b["them"]), "build_s": round(self.build_s, 2)}


def _open(trace: str | Path) -> tuple[Any, "Importer", int, Any]:
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace.dataset import open_context

    tc = open_context(str(trace))
    ctx = LiveContext.from_trace_context(tc)  # the live context: our slot from match.local_slot
    imp = Importer(ctx)
    player = ctx.local_slot if ctx.local_slot in (0, 1) else 0
    return tc, imp, player, snapshots_of(tc.trace.frames())


def _make(trace: str, tick: int, imp: "Importer", player: int, t0: float) -> Position:
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.live.state import fork_base
    from bloonsim.match.observation import build_observation

    if imp.tick is None:
        raise ValueError(f"{trace}: no snapshot at or before engine tick {tick}")
    obs = {p: build_observation(imp.ms, imp.gd, p, memory_visibility(), int(imp.tick)) for p in (0, 1)}
    base = fork_base(imp)
    # [kill-truth-gid] the positions of one pass share the importer, which goes on to the last tick: each position
    # keeps its own view of the importer's per-tick bookkeeping (game -> engine tower ids, the last frame per slot,
    # removed ids, sub-tower lifetimes, tick) frozen at its tick. Before, tools/kill_truth read ``importer.prev`` /
    # ``tower_ids`` of the LAST requested tick for every position (e10_match9b t38485: his towers diffed against
    # a later frame, his Sniper 0-0 sell "tower not in the fork", both Sniper placements invalid_placement).
    view = copy.copy(imp)
    view.tower_ids = [dict(d) for d in imp.tower_ids]
    view.removed_ids = [dict(d) for d in imp.removed_ids]
    view.sub_life = [dict(d) for d in imp.sub_life]
    view.prev = dict(imp.prev)
    return Position(trace=str(trace), tick=int(tick), player=player, importer=view, state=base,
                    imported_tick=int(imp.tick), build_s=time.perf_counter() - t0, obs_cache=obs)


def positions_at(trace: str | Path, ticks: Iterable[int]) -> dict[int, Position]:
    """The positions of ``trace`` at each engine tick of ``ticks``, in one pass over its frames. The positions share
    the importer (it ends at the last tick): their ``state`` / Observations are the snapshots taken at each tick."""
    want = sorted({int(t) for t in ticks})
    t0 = time.perf_counter()
    _tc, imp, player, snaps = _open(trace)
    out: dict[int, Position] = {}
    i = 0
    for snap in snaps:
        if i >= len(want):
            break
        et = imp.engine_tick(snap.tick)
        while i < len(want) and et > want[i]:
            out[want[i]] = _make(str(trace), want[i], imp, player, t0)
            i += 1
        if i >= len(want):
            break
        imp.update(snap)
    while i < len(want):  # past the trace's end: the last imported snapshot
        out[want[i]] = _make(str(trace), want[i], imp, player, t0)
        i += 1
    return out


def position_at(trace: str | Path, tick: int) -> Position:
    """The live bot's position at engine ``tick`` of ``trace`` (module docstring)."""
    return positions_at(trace, (tick,))[int(tick)]


def state_at(trace: str | Path, tick: int) -> "MatchState":
    """The fork base at engine ``tick`` of ``trace``: the imported state with the plain-match config (native)."""
    return position_at(trace, tick).state
