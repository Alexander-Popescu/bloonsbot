"""Training process pool on the full-tick C++ engine, with hard failure.  [C5]

``run_matches(jobs, workers)`` plays whole matches in worker processes on the C++ engine (``bloonsim.fast.Rollout``
with ``require_native=True``) and returns one :class:`MatchOutcome` per job, in job order::

    from bloonsim.match.pool import meta_jobs, run_matches
    jobs = meta_jobs(64, maps=("park", "mine"), max_round=12, seed=1)
    out = run_matches(jobs, workers=16)                  # list[MatchOutcome], out[i] belongs to jobs[i]
    out = run_matches(jobs, workers=16, check_every=16)  # also re-run every 16th match on Python, compare digests

Failure is loud and total: :class:`PoolError` (``kind``, ``index`` / ``tag`` of the job, ``tick``, ``reason``) is
raised in the caller and no partial result list is returned when

* the extension is missing or stale (``kind="extension"``), or :func:`bloonsim.fast.training_check` refuses a job's
  configuration (``"config"``: a loadout tower outside ``bridge.NATIVE_TOWER_TYPES``, a config the C++ engine never
  runs); both are checked in the parent before any worker starts;
* a tick would run on the Python engine (``"native"``: ``NativeRequired`` with its reason and tick);
* a checked job's final ``state_digest`` differs from the Python reference run (``"digest"``);
* a job raises (``"error"``, with the worker traceback), a worker fails to start (``"init"``), a worker process dies
  (``"crash"``) or the run exceeds ``timeout`` (``"timeout"``). The remaining jobs are cancelled and the workers
  terminated.

Determinism: a job is self-contained (config with its own seed, player specs or a replayed action list), so the
outcome of job ``i`` does not depend on the number of workers, the start method or which worker ran it. The default
start method is ``spawn`` (macOS-safe; ``fork`` is accepted and inherits the GameData). Each worker loads the
GameData once (from ``root`` / ``mode`` / ``ruleset`` with a fingerprint check, or unpickled once from the caller's
``gd``) and compiles the C++ static tables once. Configurations are compared by equality, never by ``hash()``.

Per match, a worker never exports the state: [D] the players' observations are built natively
(``Rollout.observe`` -> ``Sim.observation``, fs_obs.cpp; ``MatchJob.native_obs=False`` restores the C5 path, an export
plus the Python builder per decision) and the outcome is read from the Sim (``Rollout.outcome``); a checked job
exports once at the end for its digest. No digest is computed unless the job is checked. The cheap native
``Sim.state_hash`` of the final state is always returned (``MatchOutcome.state_hash``; ``hash_every`` samples it).
"""

from __future__ import annotations

import dataclasses
import os
import pickle
import time
import traceback
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig


@dataclass(frozen=True, slots=True)
class PlayerSpec:
    """How a worker builds one player: ``ScriptedPlayer(load_strategy(strategy), gd=gd)``, or
    ``factory(spec, gd) -> Player`` (a ``"module:function"`` string). Decisions every ``decision_period_ticks``
    ticks, actions stamped ``reaction_delay_ticks`` later (``runner.PlayerSlot``). ``tower_powers=False`` switches
    off the strategy's Tower Boost and Red Hot Spikes policies (``ScriptConfig.tower_boost`` / ``red_hot_spikes``),
    which run natively since package 8 (``fs_powers.cpp``). ``decision_offset_ticks``: the first decision is at
    this tick (decision-phase jitter, ``bloonsim.eval``). ``params``: ``(key, value)`` pairs a factory reads
    (picklable, compared by equality). A player with ``bind_match(match, index)`` is bound to the match's
    ``Rollout`` (its ``.state`` is the exported ``MatchState``) before ``reset``; a player with ``eval_report()``
    returns it in :attr:`MatchOutcome.reports`."""

    strategy: str = "meta"
    decision_period_ticks: int = 6
    reaction_delay_ticks: int = 0
    factory: str | None = None
    tower_powers: bool = True
    decision_offset_ticks: int = 0
    params: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class MatchJob:
    """One match. ``config.seed`` seeds it; ``config.max_round`` / ``max_ticks`` bound it (without them the match
    runs until a player has no lives). ``actions`` (``(tick, player, Action)`` in submit order) replays a recorded
    action stream instead of running players (pure engine throughput). ``check``: also run the job on the Python
    engine in the worker and compare the final ``state_digest``. ``record_actions``: return the action stream
    (replayable as ``actions``). ``hash_every``: sample ``state_hash`` every N ticks. ``native_obs``: [D] build the
    players' observations natively (``Rollout.observe``, fs_obs.cpp; no export per decision); False uses the Python
    builder on the exported state (the C5 path). Both give the same observations. ``score_round``: also return
    :attr:`MatchOutcome.scorecard`, both players' state at the first tick of that round (:func:`scorecard_of`; the
    final state when the match ends before it); stepping stops there once (``StopWhen.round_reached``), the match is
    the same tick for tick."""

    config: "MatchConfig"
    players: tuple[PlayerSpec, PlayerSpec] = (PlayerSpec(), PlayerSpec())
    actions: tuple[tuple[int, int, Any], ...] | None = None
    tag: str = ""
    check: bool = False
    record_actions: bool = False
    hash_every: int = 0
    native_obs: bool = True
    score_round: int | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class MatchOutcome:
    index: int
    tag: str
    seed: int
    map_name: str
    winner: int | None
    reason: str | None
    end_tick: int
    end_round: int
    lives: tuple[int, int]
    actions: int  # actions submitted
    rejected: int  # action results not accepted
    state_hash: int  # native Sim.state_hash of the final state (not the Python state_digest)
    hashes: tuple[tuple[int, int], ...] = ()  # (tick, state_hash) every hash_every ticks
    digest: str | None = None  # final state_digest (checked jobs only)
    checked: bool = False  # the Python reference run agreed
    action_log: tuple[tuple[int, int, Any], ...] | None = None
    wall_s: float = 0.0
    pid: int = 0
    cash: tuple[float, float] = (0.0, 0.0)  # [D] final cash / income per player (Rollout.outcome, no export)
    income: tuple[float, float] = (0.0, 0.0)
    reports: tuple[Any, Any] = (None, None)  # each player's eval_report() (None when it has none)
    #: ``MatchJob.score_round`` set: :func:`scorecard_of` at the first tick of that round (or at the end)
    scorecard: dict[str, Any] | None = field(default=None, repr=False)


def scorecard_of(r: Any, score_round: int, *, ended_before: bool) -> dict[str, Any]:
    """Both players' state now (``r`` a ``Rollout``): ``{"score_round", "round", "tick", "ended_before",
    "players": [per player {"alive", "lives", "cash", "income", "tower_value", "towers", "tiers"}]}``. ``income`` is
    the engine's per-round income (``Rollout.income``, the eco); ``tower_value`` the sum of ``TowerState.total_spent``
    (cash actually paid for the placement and every upgrade, the sell basis) over the player's placed towers
    (``kind == "tower"``: aircraft, sub-towers and placed powers left out), ``towers`` their count and ``tiers`` their
    upgrades bought. The towers need one state export (``Rollout.state``)."""
    ms = r.state
    players = []
    for p in (0, 1):
        ts = [t for t in ms.sides[p].towers.values() if t.kind == "tower"]
        lives = int(r.lives(p))
        players.append({"alive": bool(lives > 0 and not r.game_over(p)), "lives": lives, "cash": float(r.cash(p)),
                        "income": float(r.income(p)), "tower_value": float(sum(t.total_spent for t in ts)),
                        "towers": len(ts), "tiers": sum(len(t.upgrade_seq) for t in ts)})
    return {"score_round": int(score_round), "round": int(r.round), "tick": int(r.tick),
            "ended_before": bool(ended_before), "players": players}


#: PoolError kinds
ERROR_KINDS = ("extension", "config", "native", "digest", "error", "init", "crash", "timeout", "lost")


class PoolError(RuntimeError):
    """A pool run failed; nothing is returned. ``kind`` (one of :data:`ERROR_KINDS`), ``index`` / ``tag`` of the
    failing job (None / "" when not job-specific), ``tick`` (the state tick, for ``native`` / ``digest``),
    ``reason`` (the :class:`bloonsim.fast.FallbackReason` for ``extension`` / ``config`` / ``native``), ``detail``
    (worker traceback or the digests)."""

    def __init__(self, kind: str, message: str, *, index: int | None = None, tag: str = "", tick: int | None = None,
                 reason: Any = None, detail: str = "") -> None:
        self.kind = kind
        self.index = index
        self.tag = tag
        self.tick = tick
        self.reason = reason
        self.detail = detail
        self.message = message
        where = f" (job {index}{' ' + repr(tag) if tag else ''}" + (f", tick {tick}" if tick is not None else "") + ")" \
            if index is not None else (f" (tick {tick})" if tick is not None else "")
        super().__init__(f"pool {kind}{where}: {message}" + (f"\n{detail}" if detail else ""))

    def __reduce__(self) -> tuple[Any, ...]:
        return (_rebuild_error, (self.kind, self.message, self.index, self.tag, self.tick, self.reason, self.detail))


def _rebuild_error(kind: str, message: str, index: int | None, tag: str, tick: int | None, reason: Any,
                   detail: str) -> PoolError:
    return PoolError(kind, message, index=index, tag=tag, tick=tick, reason=reason, detail=detail)


# ------------------------------------------------------------------------------------------------------------------
# jobs
# ------------------------------------------------------------------------------------------------------------------

def meta_jobs(n: int, *, maps: Sequence[str] = ("park",), max_round: int | None = 12, seed: int = 1,
              strategy: str = "meta", decision_period_ticks: int = 6, tower_powers: bool = True,
              **job_options: Any) -> list[MatchJob]:
    """``n`` scripted ``strategy``-vs-``strategy`` matches, job ``i`` on ``maps[i % len(maps)]`` with seed
    ``seed + i``, bounded by ``max_round``. The loadout is the strategy's tower list. ``tower_powers``: see
    :class:`PlayerSpec`."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.players.scripted import load_strategy

    strat = load_strategy(strategy)
    lo = Loadout(tuple(strat.towers))
    ps = PlayerSpec(strategy=strategy, decision_period_ticks=decision_period_ticks, tower_powers=tower_powers)
    return [MatchJob(config=MatchConfig(map_name=maps[i % len(maps)], loadouts=(lo, lo), seed=seed + i,
                                        max_round=max_round, core="cpp_full"),
                     players=(ps, ps), tag=f"{strategy}:{maps[i % len(maps)]}:{seed + i}", **job_options)
            for i in range(n)]


def replay_job(job: MatchJob, outcome: MatchOutcome, **changes: Any) -> MatchJob:
    """The job that replays ``outcome.action_log`` (recorded with ``record_actions=True``) on ``job.config``."""
    if outcome.action_log is None:
        raise ValueError("the outcome has no action log (run the job with record_actions=True)")
    return dataclasses.replace(job, actions=outcome.action_log, record_actions=False, **changes)


def _native_config(cfg: "MatchConfig") -> "MatchConfig":
    return cfg if getattr(cfg, "core", None) == "cpp_full" else dataclasses.replace(cfg, core="cpp_full")


def _make_player(spec: PlayerSpec, gd: "GameData") -> Any:
    if spec.factory:
        from bloonsim.engine.phases import resolve

        return resolve(spec.factory)(spec, gd)
    from bloonsim.players.scripted import PowerPolicy, ScriptedPlayer, load_strategy

    strat = load_strategy(spec.strategy)
    if not spec.tower_powers:
        strat = dataclasses.replace(strat, tower_boost=PowerPolicy(enabled=False),
                                    red_hot_spikes=PowerPolicy(enabled=False))
    return ScriptedPlayer(strat, gd=gd)


def _slots(job: MatchJob, gd: "GameData") -> list[Any]:
    from bloonsim.match.runner import PlayerSlot

    return [PlayerSlot(_make_player(s, gd), decision_period_ticks=s.decision_period_ticks,
                       reaction_delay_ticks=s.reaction_delay_ticks,
                       next_decision_tick=max(0, s.decision_offset_ticks)) for s in job.players]


def _bind(slots: Sequence[Any], match: Any) -> None:
    for i, s in enumerate(slots):
        bind = getattr(s.player, "bind_match", None)
        if bind is not None:
            bind(match, i)


def _reports(slots: Sequence[Any]) -> tuple[Any, Any]:
    out = []
    for s in slots:
        rep = getattr(s.player, "eval_report", None)
        out.append(rep() if rep is not None else None)
    return (out[0], out[1])


# ------------------------------------------------------------------------------------------------------------------
# one match (in this process)
# ------------------------------------------------------------------------------------------------------------------

def play_match(job: MatchJob, gd: "GameData", *, index: int = 0) -> MatchOutcome:
    """Play ``job`` on the C++ engine in this process (strict: ``NativeRequired`` on the first Python tick).

    With players it runs the same loop as ``runner.drive`` on a ``Match`` (before each due tick every player whose
    decision is due observes, acts, and its actions are stamped ``reaction_delay_ticks`` later; ``start_players``
    first), so a ``core="py"`` ``run_headless_match`` of the same config and players reaches the same state. With
    ``job.actions`` the stream is submitted up front and the match stepped to its end."""
    return _play(job, gd, index)[0]


def _play(job: MatchJob, gd: "GameData", index: int) -> tuple[MatchOutcome, Any]:
    """:func:`play_match` and the finished ``Rollout`` (``.state`` exports it)."""
    from bloonsim.fast import Rollout
    from bloonsim.match.match import match_info, new_state

    t0 = time.perf_counter()
    r = Rollout(new_state(_native_config(job.config), gd), gd, copy=False, require_native=True)
    every = max(0, int(job.hash_every))
    hashes: list[tuple[int, int]] = []
    log: list[tuple[int, int, Any]] | None = [] if job.record_actions else None
    n_act = 0
    slots: list[Any] = []
    card: list[dict[str, Any]] = []  # the scorecard (job.score_round), taken once
    stop = None
    if job.score_round is not None:
        from bloonsim.fast.rollout import StopWhen

        stop = StopWhen(round_reached=int(job.score_round))

    def step(n: int) -> None:
        if stop is None or card:
            r.step(n)
            return
        r.step(n, stop=stop)  # stops before the first tick of round score_round (0 ticks when already there)
        if r.stopped == "round":
            card.append(scorecard_of(r, int(job.score_round), ended_before=False))

    if job.actions is not None:
        for tick, player, action in job.actions:
            r.submit(player, action, at_tick=tick)
            n_act += 1
        while not r.over:
            t = r.tick
            if every and t % every == 0:
                hashes.append((t, r.state_hash()))
            step(every - t % every if every else 1 << 40)
    else:
        slots = _slots(job, gd)
        _bind(slots, r)  # bound players export r.state themselves when they need it
        st = r.state  # the start state (nothing to export yet)
        vis = st.config.visibility
        native_obs = bool(job.native_obs)
        for i, s in enumerate(slots):  # runner.start_players
            s.player.reset(match_info(st, gd, i))
            s.next_decision_tick = max(s.next_decision_tick, st.tick)
            s.last_observed_tick = st.tick
        while not r.over:
            t = r.tick
            if every and t % every == 0:
                hashes.append((t, r.state_hash()))
            if any(t >= s.next_decision_tick for s in slots):
                for i, s in enumerate(slots):  # runner.drive
                    if t < s.next_decision_tick:
                        continue
                    # [D] natively (no export); native_obs=False: the Python builder on the exported state
                    obs = r.observe(i, vis[i], s.last_observed_tick, native=native_obs)
                    s.last_observed_tick = t
                    acts = s.player.act(obs)
                    if acts:
                        at = t + max(0, s.reaction_delay_ticks)
                        for a in acts:
                            r.submit(i, a, at_tick=at)
                            n_act += 1
                            if log is not None:
                                log.append((at, i, a))
                    s.next_decision_tick = t + max(1, s.decision_period_ticks)
            nxt = min(s.next_decision_tick for s in slots)
            if every:
                nxt = min(nxt, (t // every + 1) * every)
            step(max(1, nxt - t))
    if stop is not None and not card:  # the match ended before score_round: its final state
        card.append(scorecard_of(r, int(job.score_round), ended_before=True))
    oc = r.outcome()  # [D] read from the Sim: no export at the end either
    cfg = r.config
    out = MatchOutcome(
        index=index, tag=job.tag, seed=cfg.seed, map_name=cfg.map_name, winner=oc.winner, reason=oc.reason,
        end_tick=oc.tick, end_round=oc.round, lives=oc.lives, actions=n_act, rejected=oc.rejected,
        state_hash=r.state_hash(), hashes=tuple(hashes), action_log=tuple(log) if log is not None else None,
        wall_s=time.perf_counter() - t0, pid=os.getpid(), cash=oc.cash, income=oc.income,
        reports=_reports(slots) if slots else (None, None), scorecard=card[0] if card else None)
    return out, r


def reference_match(job: MatchJob, gd: "GameData") -> Any:
    """``job`` on the Python reference engine (``core="py"``): the finished ``Match``."""
    from bloonsim.match.match import Match
    from bloonsim.match.runner import run_headless_match

    cfg = dataclasses.replace(job.config, core="py")
    if job.actions is not None:
        m = Match.new(cfg, gd)
        for tick, player, action in job.actions:
            m.submit(player, [action], at_tick=tick)
        while m.result is None:
            m.step(600)
        return m
    slots = tuple(_slots(job, gd))
    if any(getattr(s.player, "bind_match", None) is not None for s in slots):
        from bloonsim.match.runner import drive, start_players

        m = Match.new(cfg, gd)
        _bind(slots, m)
        start_players(m, slots)  # type: ignore[arg-type]
        while m.result is None:
            drive(m, slots, 600)  # type: ignore[arg-type]
        return m
    return run_headless_match(cfg, slots, gd)  # type: ignore[arg-type]


def check_match(job: MatchJob, gd: "GameData", outcome: MatchOutcome, native_digest: str) -> None:
    """Compare ``outcome`` (its final ``state_digest`` ``native_digest``) with the Python reference run; raises
    :class:`PoolError` (``digest``) on any difference."""
    from bloonsim.match.snapshot import state_digest

    ref = reference_match(job, gd)
    d = state_digest(ref.state)
    if d != native_digest or ref.state.tick != outcome.end_tick:
        raise PoolError("digest", "final state differs from the Python reference run", index=outcome.index,
                        tag=job.tag, tick=outcome.end_tick,
                        detail=f"  C++ engine: tick {outcome.end_tick} digest {native_digest}\n"
                               f"  Python:     tick {ref.state.tick} digest {d}\n"
                               f"  first divergence: tools/diff_engines.py (--match / --replay of the action log)")


def run_job(job: MatchJob, gd: "GameData", index: int = 0) -> MatchOutcome:
    """:func:`play_match`, plus the Python check when ``job.check``; raises ``NativeRequired`` / :class:`PoolError`."""
    out, r = _play(job, gd, index)
    if not job.check:
        return out
    from bloonsim.match.snapshot import state_digest

    d = state_digest(r.state)  # the only export of a checked match
    check_match(job, gd, out, d)
    return dataclasses.replace(out, digest=d, checked=True)


def sample_indices(n: int, fraction: float) -> list[int]:
    """The job indices a ``check_fraction`` run checks: an even, deterministic spread (index 0 first) of
    ``ceil(n * fraction)`` jobs; independent of the worker count."""
    if fraction <= 0 or n <= 0:
        return []
    if fraction >= 1:
        return list(range(n))
    import math

    k = min(n, max(1, math.ceil(n * fraction - 1e-9)))
    return sorted({(j * n) // k for j in range(k)})


# ------------------------------------------------------------------------------------------------------------------
# workers
# ------------------------------------------------------------------------------------------------------------------

_W: dict[str, Any] = {}


def _init_worker(root: str | None, mode: str | None, ruleset: str | None, fingerprint: str | None,
                 gd_bytes: bytes | None, setup: str | None) -> None:
    try:
        if gd_bytes is not None:
            gd = pickle.loads(gd_bytes)
        elif "gd" in _W:  # fork: inherited
            gd = _W["gd"]
        else:
            from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
            from bloonsim.data.gamedata import load_game_data

            gd = load_game_data(root, mode or DEFAULT_MODE, ruleset or DEFAULT_RULESET)
        if fingerprint and gd.fingerprint != fingerprint:
            raise RuntimeError(f"worker GameData fingerprint {gd.fingerprint[:12]} differs from the caller's "
                               f"{fingerprint[:12]}")
        from bloonsim import fast

        fast.require_extension()
        _W["gd"] = gd
        if setup:
            from bloonsim.engine.phases import resolve

            resolve(setup)()
    except BaseException as e:  # reported with the first job (an initializer exception breaks the pool silently)
        _W["init_error"] = (type(e).__name__, str(e), traceback.format_exc(), getattr(e, "reason", None))


def _failure(index: int, job: MatchJob, e: BaseException) -> tuple[Any, ...]:
    from bloonsim.fast import NativeRequired

    if isinstance(e, PoolError):
        return ("fail", e.kind, e.message, e.tick, e.reason, e.detail)
    if isinstance(e, NativeRequired):
        return ("fail", "native", str(e), e.tick, e.reason, "")
    return ("fail", "error", f"{type(e).__name__}: {e}", None, None, traceback.format_exc())


def _run_in_worker(index: int, job: MatchJob) -> tuple[Any, ...]:
    """Never raises: ("ok", outcome) or ("fail", kind, message, tick, reason, detail)."""
    err = _W.get("init_error")
    if err is not None:
        return ("fail", "init", f"worker start failed: {err[0]}: {err[1]}", None, err[3], err[2])
    try:
        return ("ok", run_job(job, _W["gd"], index))
    except BaseException as e:  # noqa: BLE001 - every failure goes back to the caller
        return _failure(index, job, e)


def _raise_failure(index: int, job: MatchJob, rec: tuple[Any, ...]) -> None:
    _, kind, message, tick, reason, detail = rec
    raise PoolError(kind, message, index=index, tag=job.tag, tick=tick, reason=reason, detail=detail)


def _distinct(configs: Iterable["MatchConfig"]) -> list[tuple[int, "MatchConfig"]]:
    """(first job index, config) per distinct configuration up to seed / core (equality, never hash())."""
    seen: list[tuple[int, "MatchConfig"]] = []
    for i, cfg in enumerate(configs):
        key = dataclasses.replace(cfg, seed=0, core=None)
        if not any(k == key for _, k in seen):
            seen.append((i, key))
    return seen


def preflight(jobs: Sequence[MatchJob], gd: "GameData", *, upgrades: bool = False) -> None:
    """The parent-side checks of :func:`run_matches` (extension, then ``training_check`` per distinct config)."""
    from bloonsim import fast

    why = fast.extension_problem()
    if why is not None:
        raise PoolError("extension", why.label, reason=why)
    for i, cfg in _distinct(j.config for j in jobs):
        try:
            fast.training_check(_native_config(cfg), gd, upgrades=upgrades)
        except fast.NativeRequired as e:
            raise PoolError("config", str(e), index=i, tag=jobs[i].tag, reason=e.reason,
                            detail="\n".join(f"  {r.label}" for r in e.reasons)) from e


def _notify(fn: Any, i: int, outcome: Any) -> None:
    if fn is None:
        return
    try:
        fn(int(i), outcome)
    except Exception:  # noqa: BLE001 - a reporting callback never fails the run
        pass


def _terminate(ex: Any) -> None:
    for p in list(getattr(ex, "_processes", {}).values() or ()):
        try:
            p.terminate()
        except Exception:  # noqa: BLE001 - best effort
            pass


def run_matches(jobs: Sequence[MatchJob], workers: int | None = None, *, gd: "GameData | None" = None,
                root: str | None = None, mode: str | None = None, ruleset: str | None = None,
                start_method: str = "spawn", check_every: int = 0, check_fraction: float = 0.0,
                upgrades: bool = False, setup: str | None = None, timeout: float | None = None,
                pickle_gd: bool | None = None,
                on_result: "Callable[[int, MatchOutcome], None] | None" = None) -> list[MatchOutcome]:
    """Run ``jobs`` on ``workers`` processes (default ``os.cpu_count()``; ``0`` = inline in this process) and return
    their outcomes in job order. See the module docstring for the failure semantics.

    ``gd``: the GameData (loaded here from ``root`` / ``mode`` / ``ruleset`` when None); workers load the same data
    themselves and check its fingerprint, or receive ``gd`` pickled once when ``pickle_gd`` (default: True when the
    caller passed ``gd``). ``check_every=k`` marks every k-th job (index 0, k, 2k, ...) for the Python check;
    ``check_fraction=f`` (C6 sampling, e.g. 0.01) marks ``ceil(len(jobs) * f)`` jobs spread evenly
    (:func:`sample_indices`); a checked job whose final ``state_digest`` differs fails the run (``digest``).
    ``upgrades``: ``training_check`` at every legal upgrade order (slower; catches an uncompilable tier up front).
    ``setup``: ``"module:function"`` run once per worker after loading. ``timeout``: seconds for the whole run.
    ``on_result(i, outcome)``: called in this process as each job finishes (completion order; a failing callback
    is ignored), e.g. to write a run's table incrementally so a stopped run keeps its finished games."""
    jobs = list(jobs)
    if not jobs:
        return []
    passed_gd = gd is not None
    if gd is None:
        from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data(root, mode or DEFAULT_MODE, ruleset or DEFAULT_RULESET)
    preflight(jobs, gd, upgrades=upgrades)
    marked = set(sample_indices(len(jobs), check_fraction))
    if check_every > 0:
        marked.update(range(0, len(jobs), check_every))
    if marked:
        jobs = [dataclasses.replace(j, check=True) if i in marked and not j.check else j for i, j in enumerate(jobs)]
    if workers == 0:
        out = []
        for i, job in enumerate(jobs):
            try:
                out.append(run_job(job, gd, i))
            except BaseException as e:  # noqa: BLE001
                _raise_failure(i, job, _failure(i, job, e))
            _notify(on_result, i, out[-1])
        return out
    import multiprocessing as mp
    from concurrent.futures import FIRST_EXCEPTION, ProcessPoolExecutor, wait
    from concurrent.futures.process import BrokenProcessPool

    n = max(1, min(workers if workers is not None else (os.cpu_count() or 1), len(jobs)))
    ctx = mp.get_context(start_method)
    use_pickle = passed_gd if pickle_gd is None else bool(pickle_gd)
    saved = dict(_W)
    if start_method == "fork":
        _W["gd"] = gd  # inherited by the forked workers
        gd_bytes = None
    else:
        gd_bytes = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL) if use_pickle else None
    results: list[MatchOutcome | None] = [None] * len(jobs)
    ex = ProcessPoolExecutor(max_workers=n, mp_context=ctx, initializer=_init_worker,
                             initargs=(root, mode, ruleset, gd.fingerprint, gd_bytes, setup))
    ok = False
    try:
        futs = {ex.submit(_run_in_worker, i, job): i for i, job in enumerate(jobs)}
        deadline = None if timeout is None else time.monotonic() + timeout
        pending = set(futs)
        while pending:
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            done, pending = wait(pending, timeout=left, return_when=FIRST_EXCEPTION)
            if not done:
                raise PoolError("timeout", f"{len(pending)} of {len(jobs)} jobs unfinished after {timeout} s")
            for f in done:
                i = futs[f]
                try:
                    rec = f.result()
                except BrokenProcessPool as e:
                    unfinished = sorted(futs[g] for g in futs if not g.done() or g is f)
                    raise PoolError("crash", f"a worker process died ({e}); unfinished jobs {unfinished[:20]}",
                                    index=i, tag=jobs[i].tag) from e
                if rec[0] != "ok":
                    _raise_failure(i, jobs[i], rec)
                results[i] = rec[1]
                _notify(on_result, i, rec[1])
        missing = [i for i, r in enumerate(results) if r is None]
        if missing:
            raise PoolError("lost", f"no result for jobs {missing[:20]}", index=missing[0], tag=jobs[missing[0]].tag)
        ok = True
        return results  # type: ignore[return-value]
    finally:
        if not ok:
            _terminate(ex)
        ex.shutdown(wait=True, cancel_futures=True)
        _W.clear()
        _W.update(saved)


def summary(outcomes: Sequence[MatchOutcome], wall_s: float) -> dict[str, Any]:
    """matches/s, aggregate ticks/s and per-match means for a finished run that took ``wall_s`` seconds."""
    ticks = sum(o.end_tick for o in outcomes)
    n = len(outcomes)
    return {"matches": n, "wall_s": wall_s, "matches_per_s": n / wall_s if wall_s > 0 else 0.0,
            "ticks": ticks, "ticks_per_s": ticks / wall_s if wall_s > 0 else 0.0,
            "mean_ticks": ticks / n if n else 0.0,
            "mean_match_s": sum(o.wall_s for o in outcomes) / n if n else 0.0,
            "checked": sum(1 for o in outcomes if o.checked)}
