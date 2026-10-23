"""Watch a bot play: a match stepped on a background thread, drawn by the UI at its own frame rate.

``python -m bloonsim.ui --bot search [--bot-side 0|1] --opponent scripted|br [--workers 4]`` builds the decision
player (``bloonsim.decision`` ``SearchPlayer`` through its one factory, ``Decider.from_preset("default")``, forks on
the shared pool of ``--workers`` processes) on one side and a scripted (``meta``) or best-response
(``br:killfinder``) opponent on the other, both through the harness factory (``bloonsim.eval.players.build_inner``),
with the harness's decision cadence (``PlayerSpec``: a decision every 6 ticks, no reaction delay). The window is a
spectator: it draws the bot's side as its own field, clicks only select (no action reaches the match), the speed
keys work.

The render loop never waits for a think. :class:`ThreadedDriver` owns the match on one sim thread: the UI's
``RealtimePacer`` turns frame time into a tick budget (``advance``), the sim thread spends it (a player's ``act``,
thinks and forks included, runs on that thread) and publishes, once per frame at most, the viewed player's
``Observation`` and the actions submitted since the last one. The render thread reads only what was published, so it
never touches the match state while a tick runs. A think that takes longer than its share of real time slows the sim
(the budget is capped at ``max_backlog_ticks``), never the window.

The loop is :func:`bloonsim.match.runner.drive` / the pool's ``_play`` with ticks stepped in chunks up to the next
due decision: before each due tick every player whose decision is due observes and acts, its actions are stamped
``reaction_delay_ticks`` later. Speed never changes results.

``threaded=False`` runs the same steps inline in ``advance`` (tests: deterministic, no thread).
"""

from __future__ import annotations

import threading
import time
import traceback
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo
    from bloonsim.players.replay import ReplayLog

#: the harness's decision cadence (``bloonsim.match.pool.PlayerSpec`` defaults)
DECISION_PERIOD_TICKS = 6
REACTION_DELAY_TICKS = 0
#: the sim's tick budget cap: a think longer than this much sim time slows the sim instead of being caught up
MAX_BACKLOG_TICKS = 240
BOT_KINDS = ("search",)
OPPONENT_KINDS = ("scripted", "br")


def native_core(config: "MatchConfig") -> "MatchConfig":
    """``config`` on the full-tick C++ engine when the extension is built (the harness's engine; results are the
    Python engine's either way), else unchanged."""
    try:
        from bloonsim.fast import available

        if available():
            return replace(config, core="cpp_full")
    except Exception:  # noqa: BLE001 - the Python engine is always there
        pass
    return config


class ThreadedDriver:
    """The UI driver contract (``tick``, ``over``, ``observation``, ``advance``, ``info``, ``human_index``) on a
    sim thread. Subclasses implement :meth:`_setup` (sim thread, once, before the first step), :meth:`_run`
    (step at most ``n`` ticks, return how many ran), :meth:`_over` and optionally :meth:`_command` (a request queued
    by :meth:`request`, run on the sim thread between steps) and :meth:`_new_actions`.

    Published (read by the render thread): :meth:`observation` (the viewed player's latest), :attr:`actions`
    (``(apply tick, player, Action)`` in publish order; replaced by a new list when :attr:`generation` changes, e.g.
    after a seek), :attr:`busy` (``(player, wall seconds in its act)`` while a player acts, else None), :attr:`error`
    (the sim thread's traceback when it died)."""

    dev_preview = False
    spectator = True

    def __init__(self, view_index: int, infos: tuple["MatchInfo", "MatchInfo"], first_obs: "Observation", *,
                 threaded: bool = True, max_backlog_ticks: int = MAX_BACKLOG_TICKS) -> None:
        self.human_index = int(view_index)
        self._infos = infos
        self._obs = first_obs
        self._pub_tick = int(first_obs.tick)
        self._pub_over = False
        self.threaded = bool(threaded)
        self.max_backlog_ticks = int(max_backlog_ticks)
        self.actions: list[tuple[int, int, Any]] = []
        self.generation = 0
        self.error: str | None = None
        self.ticks_run = 0
        self._busy: tuple[int, float] | None = None
        self._budget = 0
        self._commands: list[Any] = []
        self._stop = False
        self._ready = False
        self._cond = threading.Condition()
        self._want = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- subclass hooks (sim thread) ----
    def _setup(self) -> None:
        pass

    def _run(self, n: int) -> int:
        raise NotImplementedError

    def _over(self) -> bool:
        raise NotImplementedError

    def _current_obs(self) -> "Observation":
        raise NotImplementedError

    def _new_actions(self) -> list[tuple[int, int, Any]]:
        return []

    def _command(self, cmd: Any) -> None:
        pass

    # ---- the render thread's view ----
    def info(self, player: int) -> "MatchInfo":
        return self._infos[player]

    def map_side(self, player: int) -> str:
        return self._infos[player].my_map_side

    @property
    def tick(self) -> int:
        return self._pub_tick

    @property
    def over(self) -> bool:
        return self._pub_over

    @property
    def ready(self) -> bool:
        """The players were reset (the fork pool is up) and the sim is stepping."""
        return self._ready

    @property
    def busy(self) -> tuple[int, float] | None:
        b = self._busy
        return None if b is None else (b[0], time.perf_counter() - b[1])

    def observation(self) -> "Observation":
        self._want.set()
        return self._obs

    def start(self) -> None:
        if not self.threaded:
            self._safe_setup()
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="bloonsim-ui-sim", daemon=True)
            self._thread.start()

    def advance(self, n_ticks: int) -> None:
        if n_ticks <= 0:
            return
        if not self.threaded:
            if not self._ready:
                self._safe_setup()
            self._spend(int(n_ticks))
            return
        if self._thread is None:
            self.start()
        with self._cond:
            self._budget = min(self._budget + int(n_ticks), self.max_backlog_ticks)
            self._cond.notify()

    def request(self, cmd: Any) -> None:
        """Queue a command for the sim thread (inline: run it now)."""
        if not self.threaded:
            if not self._ready:
                self._safe_setup()
            self._guarded(lambda: self._command(cmd))
            self._publish()
            return
        with self._cond:
            self._commands.append(cmd)
            self._cond.notify()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """Tests: wait until the budget is spent and no command is queued (True) or ``timeout`` passed."""
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            with self._cond:
                idle = self._budget <= 0 and not self._commands and not self._running
            if idle and (self._ready or self.error is not None):
                return True
            time.sleep(0.005)
        return False

    def close(self, timeout: float = 5.0) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None

    # ---- the sim thread ----
    _running = False

    def _guarded(self, fn: Callable[[], Any]) -> bool:
        try:
            fn()
            return True
        except Exception:  # noqa: BLE001 - shown in the window and printed by the CLI
            self.error = traceback.format_exc()
            self._pub_over = True
            return False

    def _safe_setup(self) -> None:
        if self._ready or self.error is not None:
            return
        if self._guarded(self._setup):
            self._ready = True
            self._publish()

    def _spend(self, n: int) -> None:
        ran = 0
        while ran < n and self.error is None and not self._over():
            k = 0

            def one() -> None:
                nonlocal k
                k = self._run(n - ran)

            if not self._guarded(one):
                break
            ran += max(1, k)
            self.ticks_run += max(0, k)
            if self._want.is_set():
                self._publish()
            if self.threaded:
                with self._cond:
                    if self._stop or self._commands:
                        break
        self._publish()

    def _loop(self) -> None:
        self._safe_setup()
        while self.error is None:
            with self._cond:
                while self._budget <= 0 and not self._commands and not self._stop:
                    self._cond.wait(0.1)
                if self._stop:
                    return
                cmds, self._commands = self._commands, []
                n, self._budget = self._budget, 0
                self._running = True
            try:
                for c in cmds:
                    self._guarded(lambda c=c: self._command(c))
                    self._publish()
                if n > 0:
                    self._spend(n)
            finally:
                with self._cond:
                    self._running = False

    def _publish(self) -> None:
        if self.error is not None and not self._ready:
            return
        try:
            obs = self._current_obs()
            new = self._new_actions()
        except Exception:  # noqa: BLE001
            self.error = traceback.format_exc()
            self._pub_over = True
            return
        if new:
            self.actions.extend(new)
        self._obs = obs
        self._pub_tick = int(obs.tick)
        self._pub_over = self._over() or self.error is not None
        self._want.clear()

    def _act(self, player: int, fn: Callable[[], Any]) -> Any:
        self._busy = (player, time.perf_counter())
        try:
            return fn()
        finally:
            self._busy = None


class BotMatchDriver(ThreadedDriver):
    """A match between two programme players (``players[i]`` plays index ``i``) viewed from ``view_index``.

    The match is a ``Match`` on the C++ full-tick engine when built (:func:`native_core`); players with
    ``bind_match`` (the decision player, the best-response opponent) are bound to it as the harness binds them.
    ``record``: the match records state digests every 60 ticks so ``--record`` replays are checked."""

    def __init__(self, config: "MatchConfig", gd: "GameData", players: tuple[Any, Any], view_index: int = 0, *,
                 record: bool = False, threaded: bool = True, names: tuple[str, str] | None = None,
                 decision_period_ticks: int = DECISION_PERIOD_TICKS,
                 reaction_delay_ticks: int = REACTION_DELAY_TICKS, max_backlog_ticks: int = MAX_BACKLOG_TICKS,
                 on_close: Callable[[], None] | None = None) -> None:
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot

        opts: dict[str, Any] = {"digest_every": 60} if record else {}
        self.match = Match.new(config, gd, **opts)
        self.players = players
        self.names = names or tuple(str(getattr(p, "name", type(p).__name__)) for p in players)  # type: ignore
        self.slots = tuple(PlayerSlot(p, decision_period_ticks=decision_period_ticks,
                                      reaction_delay_ticks=reaction_delay_ticks) for p in players)
        self._log_n = 0
        self._last_view_tick = self.match.tick
        self._on_close = on_close
        infos = (self.match.info(0), self.match.info(1))
        first = self.match.observe(view_index, since_tick=self.match.tick)
        super().__init__(view_index, infos, first, threaded=threaded, max_backlog_ticks=max_backlog_ticks)

    def _setup(self) -> None:
        from bloonsim.match.runner import start_players

        for i, s in enumerate(self.slots):
            bind = getattr(s.player, "bind_match", None)
            if bind is not None:
                bind(self.match, i)
        start_players(self.match, self.slots)  # Player.reset: the decision player's fork pool starts here

    def _over(self) -> bool:
        return self.match.result is not None

    def _run(self, n: int) -> int:
        """At most ``n`` ticks: the due players act before the tick (``runner.drive``), then the ticks up to the
        next due decision run in one ``Match.step``."""
        m = self.match
        t = m.tick
        for i, s in enumerate(self.slots):
            if t < s.next_decision_tick:
                continue
            obs = m.observe(i, since_tick=s.last_observed_tick)
            s.last_observed_tick = t
            acts = self._act(i, lambda p=s.player, o=obs: p.act(o))
            if acts:
                m.submit(i, list(acts), at_tick=t + max(0, s.reaction_delay_ticks))
            s.next_decision_tick = t + max(1, s.decision_period_ticks)
        nxt = min(s.next_decision_tick for s in self.slots)
        k = max(1, min(int(n), nxt - t))
        m.step(k)
        return m.tick - t

    def _current_obs(self) -> "Observation":
        obs = self.match.observe(self.human_index, since_tick=self._last_view_tick)
        self._last_view_tick = self.match.tick
        return obs

    def _new_actions(self) -> list[tuple[int, int, Any]]:
        log = self.match.action_log
        new = [(int(sa.tick), int(sa.player), sa.action) for _t, sa in log[self._log_n:]]
        self._log_n = len(log)
        return new

    def replay_log(self) -> "ReplayLog":
        """The session's ``ReplayLog`` (call after :meth:`close`: the sim thread is stopped)."""
        from bloonsim.players.replay import ReplayLog

        return ReplayLog.from_match(self.match)

    def close(self, timeout: float = 5.0) -> None:
        super().close(timeout)
        cb, self._on_close = self._on_close, None
        if cb is not None:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------------------------------
# the players
# --------------------------------------------------------------------------------------------------

def make_bot(kind: str, gd: "GameData", *, workers: int = 4, log_sink: Any = None, preset: str = "default") -> Any:
    """The decision player of ``kind`` (``search``): ``Decider.from_preset(preset, workers=workers).build(gd)``, the
    one construction path of the harness and the live loop; ``log_sink`` receives its decision log."""
    if kind != "search":
        raise ValueError(f"unknown bot {kind!r} (one of {BOT_KINDS})")
    from bloonsim.decision.decider import Decider

    return Decider.from_preset(preset, workers=int(workers)).build(gd, log_sink=log_sink)


def make_opponent(kind: str, gd: "GameData", *, workers: int = 4, strategy: str = "meta") -> Any:
    """The harness's players (``bloonsim.eval.players.build_inner``): ``scripted`` = ``ScriptedPlayer(meta)``,
    ``br`` = ``BestResponsePlayer("killfinder")`` with its forks on the same shared pool of ``workers``."""
    from bloonsim.eval.players import build_inner
    from bloonsim.match.pool import PlayerSpec

    if kind == "scripted":
        return build_inner(PlayerSpec(params=(("kind", "scripted"), ("strategy", strategy))), gd)
    if kind == "br":
        return build_inner(PlayerSpec(params=(("fork_workers", int(workers)), ("kind", "br"))), gd)
    raise ValueError(f"unknown opponent {kind!r} (one of {OPPONENT_KINDS})")


def loadout_of(player: Any) -> tuple[str, ...]:
    towers = tuple(getattr(getattr(player, "cfg", None), "towers", ()) or ())
    if not towers:
        raise ValueError(f"player {getattr(player, 'name', player)!r} has no tower list")
    return towers


def bot_match(gd: "GameData", *, map_name: str = "park", seed: int = 0, bot: str = "search", bot_side: int = 0,
              opponent: str = "scripted", workers: int = 4, record: bool = False, threaded: bool = True,
              log_sink: Any = None, max_backlog_ticks: int = MAX_BACKLOG_TICKS) -> BotMatchDriver:
    """The driver of ``--bot``: the bot on ``bot_side``, the opponent on the other, the loadouts from their
    strategies, viewed from the bot's side."""
    from bloonsim.match.config import Loadout, MatchConfig

    b = make_bot(bot, gd, workers=workers, log_sink=log_sink)
    o = make_opponent(opponent, gd, workers=workers)
    players = (b, o) if bot_side == 0 else (o, b)
    config = native_core(MatchConfig(map_name=map_name, loadouts=(Loadout(loadout_of(players[0])),
                                                                  Loadout(loadout_of(players[1]))), seed=seed))
    names = tuple(str(getattr(p, "name", "?")) for p in players)
    close = getattr(log_sink, "close", None)
    return BotMatchDriver(config, gd, players, view_index=bot_side, record=record, threaded=threaded,
                          names=names, max_backlog_ticks=max_backlog_ticks,  # type: ignore[arg-type]
                          on_close=_closer(b, close))


def _closer(bot: Any, sink_close: Callable[[], None] | None) -> Callable[[], None]:
    """At the end of the session: the bot's decision log gets its summary record (``DecisionLogger.close``)."""

    def fn() -> None:
        log = getattr(bot, "log", None)
        if log is not None:
            log.close()
        elif sink_close is not None:
            sink_close()

    return fn
