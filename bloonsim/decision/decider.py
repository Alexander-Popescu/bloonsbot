"""One Decider for the evaluation harness and the live loop (branch ``act-live``; docs/ACTION_SPACE_SCOPING_2026-10-19.md
§4 row ``act-live`` and §5 "Harness and live loop drive one Decider with one log"; docs/decision/DESIGN.md "One Decider
for harness and live").

:class:`Decider` ``(behaviour, compute, opponent_model, executor, log_sink)`` is the one description of a decision
player, immutable for a match:

* ``behaviour``: what decides given the verdicts: the :class:`~bloonsim.decision.behaviour.Behaviour` of branch
  ``act-behaviour`` (DESIGN "Behaviour"). ``None`` resolves to ``behaviour_for(compute)`` (the file named by
  ``SearchConfig.behaviour`` with the config's alias / ``b:`` overrides), a name or path to that file (``compute``
  then names it too), a ``Behaviour`` is used as is; any other object with a ``hash`` is kept opaque (tests). The
  player is built with it and its ``hash`` is the records' ``behaviour_hash``;
* ``compute``: the budgets, periods and caps, i.e. the :class:`~bloonsim.decision.config.SearchConfig`
  (``preset("default,kill_finder_forks=8")``);
* ``opponent_model`` (:class:`OpponentModel`): the cash-bound preset of ``decision/bounds.json``
  (``SearchConfig.cash_bound``) and the replay dataset's ``OpponentPriors``;
* ``executor`` (:class:`Executor`): the finders' fork executor: the player's default (``SearchConfig.fork_workers``
  resolved at ``reset``: in process or the process-wide shared pool, the harness), an owned ``ForkPool`` of N workers
  (the live loop, which wraps it in ``DeadlineForks`` and closes it), or an executor object given as is;
* ``log_sink``: where the decision / fork log goes (:mod:`bloonsim.decision.declog`; None = no log).

Both entry points build their ``SearchPlayer`` through :meth:`Decider.build` and nothing else:
``eval.players.build_inner`` (``kind="search"``) and ``live.loop.make_search_player``. :meth:`Decider.hashes` is
stamped into the ``versions`` group of every record either writes (``behaviour_hash``, ``compute_hash``,
``opponent_model_hash`` as ``declog.versions`` computes them, plus ``decider_hash`` over the three), so a log says
which Decider produced it whatever path ran it. ``tests/live/test_decider.py`` replays one recorded feed through the
loop and through the harness-built player and requires equal ``DecisionRecord``s per frame.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Any

from bloonsim.decision.config import SearchConfig, preset

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.player import SearchPlayer

__all__ = ["Decider", "Executor", "OpponentModel"]


@dataclass(frozen=True, slots=True)
class OpponentModel:
    """The opponent side of a Decider: ``cash_bound`` = a preset name of ``decision/bounds.json`` (``worst_case`` /
    ``lenient`` / ``exact_now``; None = the compute config's ``SearchConfig.cash_bound``) and ``priors`` = the replay
    dataset's ``OpponentPriors`` (``SearchPlayer.priors``; None = none)."""

    cash_bound: str | None = None
    priors: Any = None


@dataclass(frozen=True, slots=True)
class Executor:
    """The finders' fork executor.

    * ``pool``: an executor object used as is (``ForkPool``, ``InProcessExecutor``, a test double);
    * else ``workers``: None = the player's default (``SearchConfig.fork_workers`` resolved at ``reset`` through
      ``forkpool.executor_for``: in process, or the process-wide shared pool; what the harness does, so a player built
      in a match worker creates no pool before it plays); 0 = in process; N = a pool of N spawn workers, the shared
      one when ``shared`` (reused by every player of the process), else an owned ``ForkPool`` its owner closes (the
      live loop: ``run_trace`` closes it with the ``DeadlineForks`` wrapper);
    * ``lookahead``: speculative jobs in flight per session (None = ``SearchConfig.fork_lookahead`` for the shared
      pool, the pool's default for an owned one)."""

    workers: int | None = None
    pool: Any = None
    shared: bool = True
    lookahead: int | None = None

    def resolve(self, gd: "GameData", compute: SearchConfig, *, lazy: bool = True) -> Any:
        """The executor object, or None when the player resolves it itself at ``reset`` (``workers`` None and
        ``lazy``; ``lazy=False`` resolves ``SearchConfig.fork_workers`` now: the loop needs the object to wrap)."""
        if self.pool is not None:
            return self.pool
        if self.workers is None:
            if lazy:
                return None
            from bloonsim.decision.forkpool import executor_for

            return executor_for(int(compute.fork_workers), gd, lookahead=compute.fork_lookahead or None)
        n = int(self.workers)
        from bloonsim.decision.forkpool import ForkPool, InProcessExecutor, executor_for

        if n <= 0:
            return InProcessExecutor()
        if self.shared:
            la = self.lookahead if self.lookahead is not None else (compute.fork_lookahead or None)
            return executor_for(n, gd, lookahead=la)
        return ForkPool(gd, n, lookahead=self.lookahead)

    def describe(self) -> dict[str, Any]:
        if self.pool is not None:
            return {"kind": type(self.pool).__name__, "workers": int(getattr(self.pool, "workers", 0) or 0)}
        if self.workers is None:
            return {"kind": "default", "workers": None}
        return {"kind": "inproc" if int(self.workers) <= 0 else ("shared_pool" if self.shared else "pool"),
                "workers": int(self.workers)}


@dataclass(frozen=True)
class Decider:
    """See the module docstring. ``name``: the player's name (None = ``search:<preset name>``)."""

    behaviour: Any = None
    compute: SearchConfig = field(default_factory=SearchConfig)
    opponent_model: OpponentModel = field(default_factory=OpponentModel)
    executor: Executor = field(default_factory=Executor)
    log_sink: Any = None
    name: str | None = None

    def __post_init__(self) -> None:
        from bloonsim.decision.behaviour import Behaviour, behaviour_for

        cb = self.opponent_model.cash_bound
        if cb and cb != self.compute.cash_bound:  # the opponent model names the cash preset the finders plan with
            object.__setattr__(self, "compute", replace(self.compute, cash_bound=str(cb)))
        b = self.behaviour
        if b is None or isinstance(b, str):  # resolve: the compute names the file, the aliases overlay it
            if isinstance(b, str) and b != self.compute.behaviour:
                object.__setattr__(self, "compute", replace(self.compute, behaviour=b))
            object.__setattr__(self, "behaviour", behaviour_for(self.compute))
        elif isinstance(b, Behaviour) and self.compute.behaviour == "default" and b.name != "default" \
                and "+" not in b.name:  # a loaded file given as the object: the compute names it too
            object.__setattr__(self, "compute", replace(self.compute, behaviour=b.name))

    # ---- the one factory ----
    @classmethod
    def from_preset(cls, name: str = "default", *, overrides: dict[str, Any] | None = None, behaviour: Any = None,
                    cash_bound: str | None = None, priors: Any = None, workers: int | None = None, pool: Any = None,
                    shared: bool = True, lookahead: int | None = None, log_sink: Any = None,
                    player_name: str | None = None) -> "Decider":
        """``preset`` string (``"default,kill_save_payouts=3"``) + ``SearchConfig`` field ``overrides`` ->
        a Decider (the keyword arguments fill :class:`OpponentModel` and :class:`Executor`)."""
        scfg = preset(name)
        if overrides:
            scfg = replace(scfg, **overrides)
        return cls(behaviour=behaviour, compute=scfg, opponent_model=OpponentModel(cash_bound=cash_bound,
                                                                                    priors=priors),
                   executor=Executor(workers=workers, pool=pool, shared=shared, lookahead=lookahead),
                   log_sink=log_sink, name=player_name)

    def with_(self, **kw: Any) -> "Decider":
        return replace(self, **kw)

    # ---- hashes ----
    @cached_property
    def hashes(self) -> dict[str, str]:
        """The version stamps of every record this Decider's player writes: ``behaviour_hash`` (the behaviour's
        own ``hash``; ``declog.behaviour_hash(compute)`` only for an opaque object without one), ``compute_hash``,
        ``opponent_model_hash`` (as ``declog.versions`` computes them) and ``decider_hash`` (sha over the three)."""
        from bloonsim.decision.champions import champion_of
        from bloonsim.decision.declog import behaviour_hash, compute_hash, opponent_model_hash, sha

        bh = getattr(self.behaviour, "hash", None)
        h = {"behaviour_hash": str(bh) if bh is not None else behaviour_hash(self.compute),
             "compute_hash": compute_hash(self.compute),
             "opponent_model_hash": opponent_model_hash(self.opponent_model.priors)}
        h["decider_hash"] = sha([h["behaviour_hash"], h["compute_hash"], h["opponent_model_hash"]])
        # the registered champion this behaviour is (decision/champions.json; None = overlaid or unregistered)
        h["champion_id"] = champion_of(self.behaviour if bh is not None else h["behaviour_hash"])
        return h

    def describe(self) -> dict[str, Any]:
        """For reports and summaries: the preset, the cash preset, the executor, the hashes."""
        return {"preset": self.compute.name, "cash_bound": self.compute.cash_bound,
                "behaviour": getattr(self.behaviour, "name", None) if self.behaviour is not None else None,
                "priors": self.opponent_model.priors is not None, "executor": self.executor.describe(),
                "log": self.log_sink is not None, **self.hashes}

    # ---- the player ----
    def build(self, gd: "GameData | None", *, fork_executor: Any = None, log_sink: Any = None,
              match_id: str | None = None, seed: int | None = None, position: Any = None,
              sample_every: int = 0, think_runner: Any = None) -> "SearchPlayer":
        """The ``SearchPlayer`` of this Decider. ``fork_executor``: the executor object to use instead of
        :meth:`Executor.resolve` (the loop passes its ``DeadlineForks`` wrapper around the resolved one);
        ``log_sink``: this match's sink (None = the Decider's); ``match_id`` / ``seed`` / ``position`` /
        ``sample_every``: the log's ids (``declog.DecisionLogger``). The player carries the Decider as ``decider``
        and its hashes as ``log_versions`` (merged into every record's ``versions`` at ``reset``). ``think_runner``:
        the ``thinks.ThinkRunner`` of ``think_mode="deferred"`` (the live loop's ``ThreadRunner``; None = the
        player's ``InlineRunner`` at ``reset``; branch ``live-async``)."""
        from bloonsim.decision.behaviour import Behaviour
        from bloonsim.decision.player import SearchPlayer

        forks = fork_executor if fork_executor is not None else self.executor.resolve(gd, self.compute)
        sp = SearchPlayer(self.compute, gd=gd, name=self.name, fork_executor=forks,
                          log_sink=log_sink if log_sink is not None else self.log_sink,
                          behaviour=self.behaviour if isinstance(self.behaviour, Behaviour) else None)
        sp.decider = self
        sp.priors = self.opponent_model.priors
        if self.behaviour is not None and not isinstance(self.behaviour, Behaviour):
            sp.behaviour = self.behaviour  # an opaque stand-in (tests): stamped, not consulted
        sp.log_versions = dict(self.hashes)
        sp.log_match_id = match_id
        sp.log_seed = seed
        sp.log_position = position
        sp.log_sample_every = int(sample_every)
        if think_runner is not None:
            sp.think_runner = think_runner
        return sp
