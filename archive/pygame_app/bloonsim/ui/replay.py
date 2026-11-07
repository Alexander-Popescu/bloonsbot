"""The replay viewer: ``python -m bloonsim.ui --replay FILE [--stream K] [--side 0|1] [--decisions LOG]``.

Plays back, in the window, either a saved ``ReplayLog`` (``bloonsim/players/replay.py``: the ``--record`` output of a
human or a ``--bot`` game; JSON) or a recorded action stream (``bloonsim/decision/positions.py`` ``Stream``: config +
``(tick, player, Action)`` in submit order; the ``.streams.pkl`` pickles of ``record_streams`` / ``write_streams``,
read with ``read_streams``; ``--stream K`` picks one). The match is re-simulated from its configuration (the engine is
deterministic): each action is submitted at its recorded submit tick in the recorded order, as ``play_back`` does,
and stamped for its recorded apply tick. Keys: Space pause, ``[`` / ``]`` speed (the HUD's), ``right`` / ``n`` next
round, ``left`` / ``b`` previous round (the start of the current one when more than 2 s into it), ``home`` / ``r``
restart. A seek re-runs the match on the sim thread (backwards from tick 0) and the window keeps drawing meanwhile.

The cursors and clicks of both players are drawn (``overlay.CursorOverlay``): a replay knows its actions ahead, so the
cursor leaves in time to click at each action's tick. With ``--decisions LOG`` (default: ``<name>.decisions.jsonl``
beside the replay when it exists, which ``--bot --record`` writes) the analysis table follows the replay's clock.
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bloonsim.ui.botgame import MAX_BACKLOG_TICKS, ThreadedDriver, native_core

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.observation import Observation

#: actions are published this many ticks ahead of the clock (the cursor leaves in time to click at their tick)
LOOKAHEAD_TICKS = 90
#: a seek runs the match in chunks of at most this many ticks (the round starts are found to this precision)
SEEK_CHUNK = 30
#: "previous round" goes to the start of the current round when the clock is more than this far into it
BACK_GRACE_TICKS = 120


@dataclass(frozen=True)
class ReplaySource:
    """A recorded game: its configuration and its actions ``(submit tick, player, apply tick, Action)`` in submit
    order."""

    config: "MatchConfig"
    entries: tuple[tuple[int, int, int, Any], ...]
    end_tick: int | None = None
    fingerprint: str | None = None
    name: str = "replay"
    kind: str = "replaylog"  # "replaylog" | "stream"
    digests: dict[int, str] = field(default_factory=dict)


def load_replay(path: str | Path, *, stream: int = 0) -> ReplaySource:
    """A ``ReplayLog`` JSON file or a pickle of ``Stream`` objects (a list, ``stream`` picks one, or one Stream)."""
    p = Path(path)
    head = p.read_bytes()[:1]
    if head in (b"{", b"[", b" ", b"\n"):
        from bloonsim.players.replay import ReplayLog

        log = ReplayLog.load(p)
        submit = log.submit_ticks or [sa.tick for sa in log.actions]
        if len(submit) != len(log.actions):
            raise ValueError("submit_ticks and actions differ in length")
        pairs = sorted(zip(submit, log.actions), key=lambda e: e[1].seq)
        entries = tuple((int(t), int(sa.player), int(sa.tick), sa.action) for t, sa in pairs)
        return ReplaySource(config=log.config, entries=entries, end_tick=log.end_tick,
                            fingerprint=log.data_fingerprint or None, name=p.name, kind="replaylog",
                            digests=dict(log.digests))
    from bloonsim.decision.positions import Stream

    with open(p, "rb") as fh:
        obj = pickle.load(fh)
    streams = list(obj) if isinstance(obj, (list, tuple)) else [obj]
    if not streams:
        raise ValueError(f"{p}: no stream in the file")
    if not 0 <= int(stream) < len(streams):
        raise ValueError(f"{p}: stream {stream} out of range (0..{len(streams) - 1})")
    s = streams[int(stream)]
    if not isinstance(s, Stream):
        raise ValueError(f"{p}: not a ReplayLog or a positions.Stream pickle ({type(s).__name__})")
    entries = tuple((int(t), int(pl), int(t), a) for t, pl, a in s.actions)
    return ReplaySource(config=s.config, entries=entries, end_tick=int(s.end_tick), name=f"{p.name}#{stream} {s.tag}",
                        kind="stream")


class ReplayDriver(ThreadedDriver):
    """Re-simulates a :class:`ReplaySource` on the sim thread (``threaded=False``: inline, tests). Commands
    (:meth:`request`): ``("round", r)`` seek to round ``r``'s start, ``("next",)``, ``("prev",)``, ``("restart",)``,
    ``("tick", t)``. :attr:`round_starts`: the first tick seen in each round (a chunk's precision during a seek)."""

    def __init__(self, source: ReplaySource, gd: "GameData", view_index: int = 0, *, threaded: bool = True,
                 max_backlog_ticks: int = MAX_BACKLOG_TICKS) -> None:
        self.source = source
        self.gd = gd
        self.names = ("p0", "p1")
        self.round_starts: dict[int, int] = {}
        self.seeking = False
        self._view = int(view_index)
        self._new_match()
        infos = (self.match.info(0), self.match.info(1))
        first = self.match.observe(self._view, since_tick=self.match.tick)
        super().__init__(view_index, infos, first, threaded=threaded, max_backlog_ticks=max_backlog_ticks)

    # ---- the match ----
    def _new_match(self) -> None:
        from bloonsim.match.match import Match

        self.match = Match.new(native_core(self.source.config), self.gd)
        self._i = 0  # next entry to submit
        self._pub_i = 0  # next entry to publish to the cursors
        self._last_view_tick = self.match.tick
        self._note_round()

    def _note_round(self) -> None:
        r = int(self.match.state.round.current)
        self.round_starts.setdefault(r, int(self.match.tick))

    @property
    def end_tick(self) -> int | None:
        return self.source.end_tick

    def _ended(self) -> bool:
        end = self.source.end_tick
        return self.match.result is not None or (end is not None and self.match.tick >= int(end))

    def _over(self) -> bool:
        return self._ended()

    def _run(self, n: int) -> int:
        m = self.match
        if self._ended():
            return 0
        t = m.tick
        ent = self.source.entries
        while self._i < len(ent) and ent[self._i][0] <= t:
            _s, player, at, action = ent[self._i]
            m.submit(player, [action], at_tick=max(int(at), t))
            self._i += 1
        k = int(n)
        if self._i < len(ent):
            k = min(k, ent[self._i][0] - t)
        if self.source.end_tick is not None:
            k = min(k, int(self.source.end_tick) - t)
        m.step(max(1, k))
        self._note_round()
        return m.tick - t

    def _current_obs(self) -> "Observation":
        obs = self.match.observe(self.human_index, since_tick=self._last_view_tick)
        self._last_view_tick = self.match.tick
        return obs

    def _new_actions(self) -> list[tuple[int, int, Any]]:
        ent = self.source.entries
        horizon = self.match.tick + LOOKAHEAD_TICKS
        out = []
        while self._pub_i < len(ent) and ent[self._pub_i][2] <= horizon:
            _s, player, at, action = ent[self._pub_i]
            out.append((int(at), int(player), action))
            self._pub_i += 1
        return out

    # ---- seeking ----
    def _run_to(self, tick: int | None = None, round_: int | None = None) -> None:
        if tick is not None and tick < self.match.tick:
            self._new_match()
        while not self._ended():
            if tick is not None and self.match.tick >= tick:
                break
            if round_ is not None and int(self.match.state.round.current) >= round_:
                break
            left = SEEK_CHUNK if tick is None else min(SEEK_CHUNK, int(tick) - self.match.tick)
            self._run(max(1, left))

    def _command(self, cmd: Any) -> None:
        kind = cmd[0]
        cur = int(self.match.state.round.current)
        self.seeking = True
        try:
            if kind == "restart":
                self._run_to(tick=0)
            elif kind == "tick":
                self._run_to(tick=int(cmd[1]))
            elif kind in ("round", "next", "prev"):
                if kind == "next":
                    r = cur + 1
                elif kind == "prev":
                    start = self.round_starts.get(cur, 0)
                    r = cur if self.match.tick - start > BACK_GRACE_TICKS else cur - 1
                else:
                    r = int(cmd[1])
                r = max(min(self.round_starts), r)
                if r in self.round_starts:
                    self._run_to(tick=self.round_starts[r])
                else:
                    self._run_to(round_=r)
            else:
                raise ValueError(f"unknown replay command {cmd!r}")
        finally:
            self.seeking = False
        # the cursors restart from here: the actions ahead of the new clock are published again
        ent = self.source.entries
        t = self.match.tick
        self._pub_i = next((i for i, e in enumerate(ent) if e[2] >= t), len(ent))
        self._last_view_tick = t
        self.actions = []
        self.generation += 1


class ReplayControls:
    """The replay's keys (module docstring) and a progress bar under the status line (round starts marked)."""

    KEYS = {"right": ("next",), "n": ("next",), "left": ("prev",), "b": ("prev",), "home": ("restart",),
            "r": ("restart",)}

    def key(self, name: str, app: Any) -> bool:
        cmd = self.KEYS.get(name)
        if cmd is None:
            return False
        app.driver.request(cmd)
        return True

    def draw(self, surface: Any, app: Any) -> None:
        import pygame

        from bloonsim.ui.overlay import box, small_text

        d = app.driver
        end = d.end_tick or max(1, d.tick)
        g = app.hud.geo
        x = g.left_field[0] + 4
        w = g.right_field[0] + g.right_field[2] - x - 4
        y = 56
        box(surface, (x, y, w, 8), (0, 0, 0, 150), radius=3)
        frac = max(0.0, min(1.0, d.tick / float(end)))
        pygame.draw.rect(surface, (90, 200, 255), (x, y + 1, int(w * frac), 6))
        for r, t in d.round_starts.items():
            px = x + int(w * min(1.0, t / float(end)))
            pygame.draw.line(surface, (255, 255, 255), (px, y), (px, y + 7), 1)
        if d.seeking:
            small_text(surface, "seeking ...", (x + w // 2, y + 12), (255, 190, 60), anchor="midtop")
